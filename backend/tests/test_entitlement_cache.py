"""Exercise the actual HTTP boundary and count upstream calls, without sleeping."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import hashlib
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.routes import payments
from app.services import entitlements
from app.services.payment_config import PaymentSettings
from app.middleware.rate_limit import InMemoryRateLimitMiddleware
from scripts.crypto_soak_auth import fixture_token, USERS


class Clock:
    def __init__(self):
        # ISO timestamps round to microseconds. Start at an exact second so the
        # simulated expiry boundary is identical on Linux and macOS.
        self.now = float(int(time.time()))
        self.elapsed = 1000.0

    def time(self): return self.now
    def monotonic(self): return self.elapsed
    def advance(self, seconds):
        self.now += seconds
        self.elapsed += seconds


@pytest.fixture
def boundary(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(entitlements, 'time', clock)
    state = SimpleNamespace(auth_status=200, profile_status=200, calls=[], clients=[],
        profile={'plan':'basic', 'subscription_status':'active',
                 'subscription_expires_at':datetime.fromtimestamp(clock.now+86400, UTC).isoformat()})
    settings = PaymentSettings(_env_file=None, supabase_url='https://db.example',
        supabase_service_role_key='server-test-key', supabase_anon_key='public-test-key')
    monkeypatch.setattr(payments, 'get_payment_settings', lambda: settings)
    native = httpx.AsyncClient

    async def upstream(request):
        state.calls.append(request)
        await asyncio.sleep(0.005)
        if request.url.path == '/auth/v1/user':
            assert request.headers['apikey'] == 'public-test-key'
            return httpx.Response(state.auth_status, json={'id':USERS['active']})
        assert request.headers['apikey'] == 'server-test-key'
        assert request.headers['authorization'] == 'Bearer server-test-key'
        if request.url.path == '/rest/v1/profiles':
            assert request.url.params['id'] == 'eq.'+USERS['active']
            return httpx.Response(state.profile_status, json=[state.profile])
        if request.url.path.endswith('/consume_payment_rate_limit'):
            return httpx.Response(200, json=True)
        if request.url.path == '/rest/v1/payments':
            return httpx.Response(200, json=[])
        raise AssertionError(request.url.path)

    def client_factory(**kwargs):
        client = native(**kwargs, transport=httpx.MockTransport(upstream))
        state.clients.append(client)
        return client

    monkeypatch.setattr(httpx, 'AsyncClient', client_factory)
    local = FastAPI()
    local.include_router(payments.router, prefix='/api')
    local.add_exception_handler(entitlements.PlanRequired, entitlements.plan_required_response)
    @local.get('/api/data', dependencies=[Depends(entitlements.require_plan('app'))])
    def data(): return {'private':True}
    @local.get('/api/agent', dependencies=[Depends(entitlements.require_plan('agent'))])
    def agent(): return {'private':True}
    token = fixture_token('cache-test', 'active', int(clock.now)+3600)
    state.headers = {'Authorization':'Bearer '+token}
    state.token = token
    with TestClient(local) as client:
        yield client, state, clock, local


def test_hit_has_no_upstream_calls_and_cache_keeps_digest_only(boundary):
    client, state, clock, local = boundary
    assert client.get('/api/data', headers=state.headers).status_code == 200
    assert len(state.calls) == 2
    clock.advance(59)
    assert client.get('/api/data', headers=state.headers).status_code == 200
    assert len(state.calls) == 2
    assert list(local.state.entitlement_cache.entries) == [hashlib.sha256(state.token.encode()).hexdigest()]
    assert state.token not in repr(local.state.entitlement_cache.entries)
    clock.advance(1)
    assert client.get('/api/data', headers=state.headers).status_code == 200
    assert len(state.calls) == 4


def test_concurrent_cache_misses_share_one_refresh(boundary):
    client, state, _, _ = boundary
    with ThreadPoolExecutor(max_workers=20) as pool:
        responses = list(pool.map(lambda _:client.get('/api/data', headers=state.headers), range(20)))
    assert all(r.status_code == 200 for r in responses)
    assert len(state.calls) == 2


@pytest.mark.parametrize('auth_status', [401, 403])
def test_signed_out_or_revoked_session_is_denied_at_60_seconds(boundary, auth_status):
    client, state, clock, _ = boundary
    assert client.get('/api/data', headers=state.headers).status_code == 200
    state.auth_status = auth_status
    assert client.get('/api/data').status_code == 401
    clock.advance(59)
    assert client.get('/api/data', headers=state.headers).status_code == 200
    clock.advance(1)
    assert client.get('/api/data', headers=state.headers).status_code == 401
    calls = len(state.calls)
    assert client.get('/api/data', headers=state.headers).status_code == 401
    assert len(state.calls) == calls  # revoked result is negatively cached


def test_plan_revocation_is_denied_at_60_seconds(boundary):
    client, state, clock, _ = boundary
    assert client.get('/api/data', headers=state.headers).status_code == 200
    state.profile['subscription_status'] = 'expired'
    clock.advance(60)
    assert client.get('/api/data', headers=state.headers).status_code == 402


def test_cache_never_outlives_subscription_expiry(boundary):
    client, state, clock, _ = boundary
    state.profile['subscription_expires_at'] = datetime.fromtimestamp(clock.now+5, UTC).isoformat()
    assert client.get('/api/data', headers=state.headers).status_code == 200
    clock.advance(5)
    assert client.get('/api/data', headers=state.headers).status_code == 402


def test_cache_never_outlives_jwt_expiry(boundary):
    client, state, clock, _ = boundary
    expiry = int(clock.now)+5
    headers = {'Authorization':'Bearer '+fixture_token('short', 'active', expiry)}
    assert client.get('/api/data', headers=headers).status_code == 200
    calls = len(state.calls)
    clock.advance(5)
    assert client.get('/api/data', headers=headers).status_code == 401
    assert len(state.calls) == calls


@pytest.mark.parametrize('kind,status', [('anonymous',401),('free',402),('expired',402)])
def test_original_denials_and_negative_cache_ttl(boundary, kind, status):
    client, state, clock, _ = boundary
    if kind == 'free': state.profile.update(plan=None, subscription_status='free')
    if kind == 'expired': state.profile['subscription_expires_at'] = datetime.fromtimestamp(clock.now-1, UTC).isoformat()
    headers = {} if kind == 'anonymous' else state.headers
    assert client.get('/api/data', headers=headers).status_code == status
    count = len(state.calls)
    if kind == 'anonymous':
        assert count == 0
        return
    state.profile.update(plan='basic', subscription_status='active',
        subscription_expires_at=datetime.fromtimestamp(clock.now+86400, UTC).isoformat())
    clock.advance(9)
    assert client.get('/api/data', headers=headers).status_code == 402
    assert len(state.calls) == count
    clock.advance(1)
    assert client.get('/api/data', headers=headers).status_code == 200


def test_failed_refresh_does_not_serve_stale_grant(boundary):
    client, state, clock, _ = boundary
    assert client.get('/api/data', headers=state.headers).status_code == 200
    clock.advance(60)
    state.profile_status = 503
    assert client.get('/api/data', headers=state.headers).status_code == 503
    state.profile_status = 200
    assert client.get('/api/data', headers=state.headers).status_code == 200


def test_basic_cache_cannot_grant_agent_and_does_not_poison_app(boundary):
    client, state, _, _ = boundary
    assert client.get('/api/agent', headers=state.headers).status_code == 402
    assert client.get('/api/data', headers=state.headers).status_code == 200
    assert len(state.calls) == 2


def test_database_rate_limits_only_run_on_payments_not_data_or_account(boundary):
    client, state, _, _ = boundary
    assert client.get('/api/data', headers=state.headers).status_code == 200
    assert client.get('/api/me/plan', headers=state.headers).status_code == 200
    assert not any(r.url.path.endswith('/consume_payment_rate_limit') for r in state.calls)
    assert client.get('/api/payments/submissions/me', headers=state.headers).status_code == 200
    assert len([r for r in state.calls if r.url.path.endswith('/consume_payment_rate_limit')]) == 2
    assert len(state.clients) == 1
    assert not state.clients[0].headers.get('authorization')
    assert not state.clients[0].headers.get('apikey')


def test_client_and_cache_are_closed_at_shutdown(monkeypatch):
    from app.services.payment_http import payment_lifespan
    local = FastAPI(lifespan=payment_lifespan)
    with TestClient(local):
        pool = local.state.payment_http
        assert not pool.is_closed
    assert pool.is_closed and local.state.payment_http is None
    assert not local.state.entitlement_cache.entries


def test_carrier_ip_does_not_share_authenticated_data_bucket(monkeypatch):
    from app.middleware import rate_limit
    monkeypatch.setattr(rate_limit, 'get_settings', lambda:SimpleNamespace(
        api_rate_limit_per_minute=2, scanner_rate_limit_per_minute=2))
    local = FastAPI(); local.add_middleware(InMemoryRateLimitMiddleware)
    identities = {hashlib.sha256(token.encode()).hexdigest():token for token in ('first','second')}
    local.state.entitlement_cache = SimpleNamespace(rate_limit_user=identities.get)
    @local.get('/api/data')
    def data():return {}
    with TestClient(local) as client:
        for _ in range(2): assert client.get('/api/data',headers={'Authorization':'Bearer first'}).status_code == 200
        assert client.get('/api/data',headers={'Authorization':'Bearer first'}).status_code == 429
        assert client.get('/api/data',headers={'Authorization':'Bearer second'}).status_code == 200
        for token in ('forged-one','forged-two'):
            assert client.get('/api/data',headers={'Authorization':'Bearer '+token}).status_code == 200
        assert client.get('/api/data',headers={'Authorization':'Bearer forged-three'}).status_code == 429


def test_missing_session_id_is_not_a_cacheable_supabase_session(boundary):
    client, state, _, _ = boundary
    parts = state.token.split('.')
    payload = json.loads(base64.urlsafe_b64decode(parts[1]+'='*(-len(parts[1])%4)))
    payload.pop('session_id')
    parts[1] = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip('=')
    assert client.get('/api/data', headers={'Authorization':'Bearer '+'.'.join(parts)}).status_code == 401
    assert not state.calls
