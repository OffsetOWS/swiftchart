from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
import time

from app.routes import payments
from app.services.entitlements import PlanRequired, plan_required_response, require_plan
from app.services.payment_config import PaymentSettings
from scripts.crypto_soak_auth import fixture_token, guard_request, install
from app.services.payment_http import payment_lifespan


@pytest.mark.parametrize('kind,status', [('active', 200), ('free', 402), ('expired', 402), ('invalid', 401), ('anonymous', 401)])
def test_offline_fixture_uses_real_auth_and_live_entitlement(monkeypatch, kind, status):
    fixture = FastAPI()
    expiry = int(time.time()) + 3600
    install(fixture, 'local-fixture-token', 'local-service-key', expiry)
    settings = PaymentSettings(_env_file=None, supabase_url='http://offline.test/offline-supabase',
        supabase_service_role_key='local-service-key', supabase_anon_key='local-service-key')
    monkeypatch.setattr(payments, 'get_payment_settings', lambda: settings)
    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client_class(**kw, transport=httpx.ASGITransport(app=fixture)))
    app = FastAPI(lifespan=payment_lifespan)
    app.add_exception_handler(PlanRequired, plan_required_response)
    @app.get('/data', dependencies=[Depends(require_plan('app'))])
    def data():
        return {'allowed': True}
    token = fixture_token('local-fixture-token', kind, expiry) if kind in {'active', 'free', 'expired'} else 'invalid'
    headers = {} if kind == 'anonymous' else {'Authorization': f'Bearer {token}'}
    with TestClient(app) as client:
        response = client.get('/data', headers=headers)
    assert response.status_code == status


@pytest.mark.parametrize('url', ['profiles?id=eq.owner', 'rpc/consume_payment_rate_limit',
    '/auth/v1/user', 'http://127.0.0.1:8000/api/me/plan', 'http://[::1]:8000/health'])
def test_loopback_network_guard_resolves_relative_httpx_requests(url):
    with httpx.Client(base_url='http://127.0.0.1:8000/offline-supabase/rest/v1/') as client:
        guard_request(client, url)


@pytest.mark.parametrize('url', ['https://external.example/path', '//external.example/path', 'http://192.0.2.1/', 'https://user:pass@external.example/'])
def test_loopback_network_guard_still_rejects_external_destinations(url):
    with httpx.Client(base_url='http://127.0.0.1:8000/') as client:
        with pytest.raises(RuntimeError, match='external'):
            guard_request(client, url)
