import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
import os
import subprocess

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.routes import payments
from app.services.base_payments import TRANSFER_TOPIC
from app.services.payment_config import BASE_USDC, PaymentSettings


ALICE = '00000000-0000-0000-0000-000000000001'
BOB = '00000000-0000-0000-0000-000000000002'
ADMIN = '00000000-0000-0000-0000-000000000003'
INTENT = '00000000-0000-0000-0000-000000000004'
PAYMENT = '00000000-0000-0000-0000-000000000005'
TX = '0x' + 'a' * 64
BLOCK = '0x' + 'b' * 64
WALLET = '0x' + '1' * 40
SENDER = '0x' + '2' * 40
MINED = datetime(2026, 11, 30, 12, tzinfo=UTC)


def transfer(amount=9_990_347, token=BASE_USDC, recipient=WALLET):
    return {'address': token, 'topics': [TRANSFER_TOPIC, '0x' + SENDER[2:].rjust(64, '0'),
            '0x' + recipient[2:].rjust(64, '0')], 'data': '0x' + format(amount, '064x')}


class FakeServices:
    def __init__(self):
        self.service_key = 'private-service-key'
        self.calls = []
        self.link_status = "created"
        self.rows = []
        self.claims = {}
        self.rate_denied = None
        self.auth_status = 200
        self.rpc_error = False
        self.intent = {'id': INTENT, 'user_id': ALICE, 'plan': 'basic_monthly', 'quoted_amount': '9.990347',
            'status': 'open', 'created_at': (MINED - timedelta(minutes=1)).isoformat(),
            'expires_at': (MINED + timedelta(minutes=29)).isoformat()}
        self.profile = {'plan': 'basic', 'subscription_status': 'active',
            'subscription_expires_at': (datetime.now(UTC) + timedelta(days=10)).isoformat(), 'telegram_chat_id': '123'}
        self.receipt = {'transactionHash': TX, 'status': '0x1', 'blockNumber': '0x64', 'blockHash': BLOCK, 'logs': [transfer()]}
        self.head = 102
        self.chain_id = '0x2105'
        self.block = {'hash': BLOCK, 'number': '0x64', 'timestamp': hex(int(MINED.timestamp()))}

    def handler(self, request):
        body = json.loads(request.content) if request.content else None
        self.calls.append((request, body))
        path = request.url.path
        if request.url.host == 'base.example':
            assert 'apikey' not in request.headers
            assert 'authorization' not in request.headers
            if self.rpc_error:
                return httpx.Response(503)
            result = {'eth_chainId': self.chain_id, 'eth_getTransactionReceipt': self.receipt,
                      'eth_getBlockByNumber': self.block, 'eth_blockNumber': hex(self.head)}[body['method']]
            return httpx.Response(200, json={'id': body['id'], 'jsonrpc': '2.0', 'result': result})
        if path == '/auth/v1/user':
            token = request.headers.get('authorization', '').removeprefix('Bearer ')
            user = {'alice': ALICE, 'bob': BOB, 'admin': ADMIN}.get(token)
            return httpx.Response(self.auth_status if user else 401, json={'id': user})
        assert request.headers['apikey'] == self.service_key
        if self.service_key.startswith('sb_secret_'):
            assert 'authorization' not in request.headers
        else:
            assert request.headers['authorization'] == 'Bearer ' + self.service_key
        if path.endswith('/consume_payment_rate_limit'):
            return httpx.Response(200, json=not body['p_key'].startswith(self.rate_denied or 'never:'))
        if path.endswith('/sweep_expired_payment_intents'):
            return httpx.Response(200, json=1)
        if path.endswith('/reserve_payment_intent'):
            return httpx.Response(200, json=[{**self.intent, 'user_id': body['p_user_id'], 'plan': body['p_plan'],
                                            'quoted_amount': body['p_quoted_amount']}])
        if path.endswith('/payment_review_context'):
            return httpx.Response(200, json={row['id']: {
                'claimants': [{'user_id': user, 'claimed_at': MINED.isoformat()} for user in self.claims.get(row['id'], [])],
                'closest_intents': [{'owner': self.intent['user_id'], 'plan': self.intent['plan'],
                    'quoted_amount': self.intent['quoted_amount'], 'created_at': self.intent['created_at'],
                    'expires_at': self.intent['expires_at']}] if self.intent else []}
                for row in self.rows if row['id'] in body['p_payment_ids']})
        if path.endswith('/record_payment_decision'):
            # Route tests assert which atomic RPC is called; the real SQL tests
            # below independently verify locking, activation and rollback.
            row = next((r for r in self.rows if r['transaction_hash'] == body['p_transaction_hash']), None)
            if row is None:
                row = {'id': PAYMENT, 'user_id': body['p_submitter'], 'plan': body['p_plan'],
                    'transaction_hash': body['p_transaction_hash'], 'status': 'pending'}
                self.rows.append(row)
            if not body.get('p_reviewed_by'):
                self.claims.setdefault(row['id'], set()).add(body['p_submitter'])
                if row['status'] in ('verified', 'rejected', 'needs_review'):
                    return httpx.Response(200, json=row)
            if row['status'] != 'verified':
                row.update(status=body['p_status'], rejection_reason=body.get('p_reason'))
                for key in ('sender_wallet', 'received_amount', 'block_timestamp'):
                    if body.get('p_' + key) is not None:
                        row[key] = body['p_' + key]
                if body.get('p_intent_id'):
                    row.update(user_id=self.intent['user_id'], plan=self.intent['plan'], intent_id=self.intent['id'])
                if body.get('p_reviewed_by'):
                    row.update(reviewed_by=body['p_reviewed_by'], review_note=body.get('p_review_note'), intent_id=None)
                    if body['p_status'] == 'verified':
                        row['user_id'] = body['p_beneficiary']
            return httpx.Response(200, json=row)
        if path.endswith('/grant_complimentary_access'):
            return httpx.Response(200,json={'id':PAYMENT,'status':'granted', 'user_id':body['p_user_id'], 'reviewed_by':body['p_reviewed_by'], 'expires_at': self.profile['subscription_expires_at']})
        if path.endswith('/create_telegram_link_code'):
            return httpx.Response(200, json={'status': self.link_status, 'code': 'a'*32, 'expires_at': self.profile['subscription_expires_at']})
        if path.endswith('/unlink_telegram'):
            return httpx.Response(200, json=None)
        if path.endswith('/payment_intents'):
            q = request.url.params
            assert q['created_at'] == 'lte.' + MINED.isoformat()
            assert q['expires_at'] == 'gte.' + MINED.isoformat()
            assert q['status'] == 'in.(open,expired)'
            return httpx.Response(200, json=[self.intent] if q['quoted_amount'] == 'eq.9.990347' and self.intent else [])
        if path.endswith('/profiles'):
            if request.url.params.get('select') == 'id,email,username':
                return httpx.Response(200, json=[{'id': ALICE, 'email': 'alice@example.test', 'username': 'alice'},
                    {'id': BOB, 'email': 'bob@example.test', 'username': 'bob'}])
            return httpx.Response(200, json=[self.profile] if self.profile else [])
        if path.endswith('/payments'):
            q = request.url.params
            rows = self.rows
            for name in ('user_id', 'id'):
                if name in q:
                    rows = [row for row in rows if row[name] == q[name][3:]]
            if 'status' in q:
                assert q['status'] == 'in.(pending,needs_review)'
                rows = [row for row in rows if row['status'] in ('pending', 'needs_review')]
            return httpx.Response(200, json=rows)
        raise AssertionError(f'Unexpected endpoint {path}')


@pytest.fixture
def api(monkeypatch):
    services = FakeServices()
    settings = PaymentSettings(_env_file=None, supabase_url='https://db.example',
        supabase_service_role_key='private-service-key', supabase_anon_key='public-anon-key',
        base_rpc_url='https://base.example/rpc', payment_wallet=WALLET, admin_user_ids=ADMIN)
    monkeypatch.setattr(payments, 'get_payment_settings', lambda: settings)
    real_client = httpx.AsyncClient

    def isolated_client(*args, **kwargs):
        return real_client(*args, **kwargs, transport=httpx.MockTransport(services.handler))

    monkeypatch.setattr(httpx, 'AsyncClient', isolated_client)
    app = FastAPI()
    app.include_router(payments.router, prefix='/api')
    with TestClient(app) as client:
        yield client, services, settings


def post(client, token='alice', **body):
    return client.post('/api/payments/submissions', headers={'Authorization': f'Bearer {token}'},
                       json={'plan': 'basic_monthly', 'transaction_hash': TX, **body})


def test_modern_server_key_does_not_replace_the_verified_user_session(api):
    client, services, settings = api
    services.service_key = 'sb_secret_mock-staging'
    settings.supabase_service_role_key = SecretStr(services.service_key)
    response = post(client)
    assert response.status_code == 200
    assert response.json()['status'] == 'verified'
    auth_requests = [req for req, _ in services.calls if req.url.path == '/auth/v1/user']
    assert auth_requests[-1].headers['authorization'] == 'Bearer alice'


def test_valid_payment_decodes_exact_amount_and_calls_atomic_settlement(api, caplog):
    client, services, _ = api
    caplog.set_level(logging.INFO)
    response = post(client)
    assert response.status_code == 200
    assert response.json()['status'] == 'verified'
    payload = [body for request, body in services.calls if request.url.path.endswith('/record_payment_decision')][-1]
    assert payload['p_received_amount'] == '9.990347'
    assert payload['p_block_timestamp'] == MINED.isoformat()
    assert payload['p_block_number'] == 100
    assert payload['p_intent_id'] == INTENT
    assert payload['p_sender_wallet'] == SENDER
    assert TX in caplog.text and 'exact_intent_match' in caplog.text


@pytest.mark.parametrize('amount', [9_990_346, 9_990_348])
def test_underpayment_and_overpayment_require_review(api, amount):
    client, services, _ = api
    services.receipt['logs'] = [transfer(amount)]
    response = post(client)
    assert response.json()['status'] == 'needs_review'
    assert 'exact USDC amount' in response.json()['rejection_reason']


@pytest.mark.parametrize('kind', ['wrong_token', 'wrong_recipient', 'failed', 'malformed_log'])
def test_invalid_transfers_never_activate(api, kind):
    client, services, _ = api
    kwargs = {}
    if kind == 'wrong_token': services.receipt['logs'] = [transfer(token='0x' + '3' * 40)]
    if kind == 'wrong_recipient': services.receipt['logs'] = [transfer(recipient='0x' + '3' * 40)]
    if kind == 'failed': services.receipt['status'] = '0x0'
    if kind == 'malformed_log': services.receipt['logs'][0]['data'] = '0x123'
    response = post(client, **kwargs)
    assert response.status_code == 200
    assert response.json()['status'] == ('rejected' if kind == 'failed' else 'needs_review')


def test_sender_hint_cannot_redirect_or_block_intent_owner(api):
    client, services, _ = api
    assert post(client, token='bob', sender_wallet='0x' + '3' * 40).json()['status'] == 'verified'
    decision = [body for request, body in services.calls if request.url.path.endswith('/record_payment_decision')][-1]
    assert decision['p_sender_wallet'] == SENDER
    assert services.rows[0]['user_id'] == ALICE


def test_sums_only_native_usdc_transfers_to_the_payment_wallet(api):
    client, services, _ = api
    services.receipt['logs'] = [transfer(4_000_000), transfer(5_990_347),
        transfer(999_000_000, recipient='0x' + '3' * 40), transfer(999_000_000, token='0x' + '4' * 40)]
    assert post(client).json()['status'] == 'verified'


@pytest.mark.parametrize('kind', ['unmined', 'confirmations', 'reorg'])
def test_pending_hash_can_be_resubmitted_for_verification(api, kind):
    client, services, _ = api
    original = services.receipt
    if kind == 'unmined': services.receipt = None
    if kind == 'confirmations': services.head = 101
    if kind == 'reorg': services.block['hash'] = '0x' + 'c' * 64
    first = post(client).json()
    assert first['status'] == 'pending'
    services.receipt, services.head, services.block['hash'] = original, 102, BLOCK
    second = post(client).json()
    assert second['status'] == 'verified' and second['id'] == first['id']
    assert len(services.rows) == 1


def test_verified_hash_is_idempotent_without_another_rpc_verification(api):
    client, services, _ = api
    assert post(client).json()['status'] == 'verified'
    before = sum(request.url.host == 'base.example' for request, _ in services.calls)
    assert post(client).json()['status'] == 'verified'
    assert before == sum(request.url.host == 'base.example' for request, _ in services.calls)


def test_front_running_submitter_never_receives_owner_information(api):
    client, services, _ = api
    response = post(client, token='bob')
    assert response.json()['status'] == 'verified'
    assert 'user_id' not in response.json() and 'id' not in response.json()
    assert services.rows[0]['user_id'] == ALICE


def test_settlement_invalidates_the_intent_owners_cache_not_the_submitters(api, monkeypatch):
    from unittest.mock import Mock
    client, _, _ = api
    invalidate = Mock()
    monkeypatch.setattr(client.app.state.entitlement_cache, 'invalidate_user', invalidate)
    assert post(client, token='bob').json()['status'] == 'verified'
    invalidate.assert_called_once_with(ALICE)


def test_expired_intent_remains_matchable_by_block_time(api):
    client, services, _ = api
    services.intent['status'] = 'expired'
    assert post(client).json()['status'] == 'verified'


@pytest.mark.parametrize('kind', ['outage', 'wrong_chain', 'incomplete_receipt'])
def test_rpc_failure_is_clear_logged_and_keeps_hash_pending(api, kind, caplog):
    client, services, _ = api
    if kind == 'outage': services.rpc_error = True
    if kind == 'wrong_chain': services.chain_id = '0x1'
    if kind == 'incomplete_receipt': del services.receipt['blockHash']
    assert post(client).status_code == 503
    assert services.rows[0]['status'] == 'pending'
    assert TX in caplog.text
    assert 'private-service-key' not in caplog.text


def test_rpc_provider_url_credentials_are_not_logged(api, caplog):
    _, _, settings = api
    settings.base_rpc_url = SecretStr('https://base.example/rpc/private-provider-credential')
    caplog.set_level(logging.INFO)
    assert post(api[0]).status_code == 200
    assert 'private-provider-credential' not in caplog.text
    assert TX in caplog.text


@pytest.mark.parametrize('body', [{'transaction_hash': 'bad'}, {'plan': 'unsupported_plan'},
    {'sender_wallet': 'bad'}, {'user_id': BOB}])
def test_bad_submission_format_is_rejected(api, body):
    assert post(api[0], **body).status_code == 422


def test_checkout_reserves_through_rpc_after_sweep(api):
    client, services, _ = api
    response = client.post('/api/payments/intents', headers={'Authorization': 'Bearer alice'}, json={'plan': 'basic_monthly'})
    assert response.status_code == 201
    assert response.json()['wallet_address'] == WALLET
    paths = [request.url.path for request, _ in services.calls]
    assert paths.index('/rest/v1/rpc/sweep_expired_payment_intents') < paths.index('/rest/v1/rpc/reserve_payment_intent')


@pytest.mark.parametrize('path', ['/api/payments/submissions/me', '/api/payments/admin/access', '/api/me/plan'])
def test_payment_routes_require_verified_session(api, path):
    client, services, _ = api
    assert client.get(path).status_code == 401
    assert client.get(path, headers={'Authorization': 'Bearer forged'}).status_code == 401
    services.auth_status = 401
    assert client.get(path, headers={'Authorization': 'Bearer alice'}).status_code == 401


@pytest.mark.parametrize('bucket', ['ip:', 'user:'])
def test_database_rate_limits_are_per_ip_and_per_user(api, bucket):
    client, services, _ = api
    services.rate_denied = bucket
    response = post(client)
    assert response.status_code == 429 and response.headers['retry-after'] == '60'
    assert not services.rows


def test_untrusted_forwarded_header_is_not_used_as_rate_limit_key(api):
    client, services, _ = api
    client.get('/api/payments/submissions/me', headers={'Authorization': 'Bearer alice', 'X-Forwarded-For': '1.2.3.4'})
    keys = [body['p_key'] for request, body in services.calls if request.url.path.endswith('/consume_payment_rate_limit')]
    assert keys[0] == 'ip:testclient'


def test_only_owner_history_is_queried(api):
    client, services, _ = api
    post(client)
    assert client.get('/api/payments/submissions/me', headers={'Authorization': 'Bearer bob'}).json() == []


def test_admin_access_and_non_admin_blocks(api):
    client, services, _ = api
    post(client)
    for token, allowed in [('alice', False), ('admin', True)]:
        headers = {'Authorization': f'Bearer {token}'}
        assert client.get('/api/payments/admin/access', headers=headers).json() == {'is_admin': allowed}
        assert client.get('/api/payments/admin/submissions', headers=headers).status_code == (200 if allowed else 403)
        if not allowed:
            assert client.post(f'/api/payments/admin/submissions/{PAYMENT}/review', headers=headers,
                               json={'status': 'approved', 'review_note': 'test'}).status_code == 403


@pytest.mark.parametrize('status', ['approved', 'rejected'])
def test_admin_review_is_audited_and_atomic(api, status):
    client, services, _ = api
    services.receipt['logs'] = [transfer(1)]
    assert post(client).json()['status'] == 'needs_review'
    response = client.post(f'/api/payments/admin/submissions/{PAYMENT}/review', headers={'Authorization': 'Bearer admin'},
        json={'status': status, 'review_note': 'Inspected transfer', 'beneficiary': ALICE,
              'rejection_reason': 'Wrong amount' if status == 'rejected' else None})
    assert response.status_code == 200
    assert response.json()['reviewed_by'] == ADMIN and response.json()['intent_id'] is None
    assert response.json()['status'] == ('verified' if status == 'approved' else 'rejected')


def test_admin_requires_note_or_rejection_reason(api):
    client, services, _ = api
    services.receipt = None
    post(client)
    for status in ['approved', 'rejected']:
        assert client.post(f'/api/payments/admin/submissions/{PAYMENT}/review', headers={'Authorization': 'Bearer admin'},
                           json={'status': status}).status_code == 422


@pytest.mark.parametrize('expiry,status,expected', [
    [None, 'active', 'expired'], ['2000-01-01T00:00:00Z', 'active', 'expired'],
    ['2099-01-01T00:00:00Z', 'free', 'free'], ['2099-01-01T00:00:00Z', 'active', 'active']])
def test_entitlement_needs_active_status_and_future_expiry(api, expiry, status, expected):
    client, services, _ = api
    services.profile.update(subscription_expires_at=expiry, subscription_status=status)
    result = client.get('/api/me/plan', headers={'Authorization': 'Bearer alice'}).json()
    assert result['status'] == expected
    assert (result['days_left'] > 0) == (expected == 'active')
    assert result['telegram_linked'] is True


def test_missing_storage_configuration_fails_closed(api):
    client, _, settings = api
    settings.supabase_url = ''
    assert post(client).status_code == 503


def test_checkout_configuration_error_does_not_issue_unpayable_quote(api):
    client, services, settings = api
    settings.payment_wallet = ''
    response = client.post('/api/payments/intents', headers={'Authorization': 'Bearer alice'}, json={'plan': 'basic_monthly'})
    assert response.status_code == 503
    assert not any(request.url.path.endswith('/reserve_payment_intent') for request, _ in services.calls)


def test_checkout_requires_a_profile_before_the_user_pays(api):
    client, services, _ = api
    services.profile = None
    response = client.post('/api/payments/intents', headers={'Authorization': 'Bearer alice'}, json={'plan': 'basic_monthly'})
    assert response.status_code == 409
    assert not any(request.url.path.endswith('/reserve_payment_intent') for request, _ in services.calls)


def test_active_pro_cannot_request_a_basic_quote(api):
    client, services, _ = api
    services.profile['plan'] = 'pro'
    response = client.post('/api/payments/intents', headers={'Authorization': 'Bearer alice'}, json={'plan': 'basic_monthly'})
    assert response.status_code == 409
    assert response.json()['detail'] == "You're on Pro. Renew Pro to extend it."
    assert not any(request.url.path.endswith('/reserve_payment_intent') for request, _ in services.calls)


@pytest.mark.parametrize('status,expiry', [('expired', '2000-01-01T00:00:00Z'),
    ('active', None), ('free', '2099-01-01T00:00:00Z'), ('active', '2000-01-01T00:00:00Z')])
def test_only_an_active_future_pro_term_blocks_basic(api, status, expiry):
    client, services, _ = api
    services.profile.update(plan='pro', subscription_status=status, subscription_expires_at=expiry)
    assert client.post('/api/payments/intents', headers={'Authorization': 'Bearer alice'}, json={'plan': 'basic_monthly'}).status_code == 201


def enable_pro(client, monkeypatch):
    monkeypatch.setattr(payments.get_payment_settings(), 'pro_plan_enabled', True)


def test_pro_cannot_be_bought_while_launch_is_basic_only(api):
    client, services, _ = api
    response = client.post('/api/payments/intents', headers={'Authorization': 'Bearer alice'}, json={'plan': 'pro_monthly'})
    assert response.status_code == 409
    assert "Pro isn't available yet" in response.json()['detail']


@pytest.mark.parametrize('current,status,requested,warning', [
    ('basic', 'active', 'pro_monthly', True), ('basic', 'expired', 'pro_monthly', False),
    ('basic', 'active', 'basic_monthly', False), ('pro', 'active', 'pro_monthly', False)])
def test_checkout_discloses_a_fresh_basic_to_pro_term(api, current, status, requested, warning, monkeypatch):
    client, services, _ = api
    enable_pro(client, monkeypatch)
    services.profile.update(plan=current, subscription_status=status)
    response = client.post('/api/payments/intents', headers={'Authorization': 'Bearer alice'}, json={'plan': requested})
    assert response.status_code == 201
    assert response.json()['upgrade_starts_fresh_term'] is warning
    if warning:
        assert 'fresh 30-day Pro term' in response.json()['upgrade_message']
        assert 'not carried over' in response.json()['upgrade_message']
    else:
        assert response.json()['upgrade_message'] is None


def test_off_amount_first_submitter_does_not_choose_the_manual_beneficiary(api):
    client, services, _ = api
    services.receipt['logs'] = [transfer(9_990_300)]
    assert post(client, token='bob').json()['status'] == 'needs_review'
    assert post(client, token='alice').json()['status'] == 'needs_review'
    queue = client.get('/api/payments/admin/submissions', headers={'Authorization': 'Bearer admin'}).json()
    assert {claim['user_id'] for claim in queue[0]['claimants']} == {ALICE, BOB}
    assert queue[0]['sender_wallet'] == SENDER
    assert queue[0]['received_amount'] == '9.990300'
    assert queue[0]['block_timestamp'] == MINED.isoformat()
    assert queue[0]['closest_intents'][0]['owner'] == ALICE
    assert queue[0]['closest_intents'][0]['quoted_amount'] == '9.990347'
    response = client.post(f'/api/payments/admin/submissions/{PAYMENT}/review', headers={'Authorization': 'Bearer admin'},
        json={'status': 'approved', 'p_beneficiary': ALICE, 'review_note': 'Confirmed payer and near quote'})
    assert response.status_code == 200
    assert response.json()['user_id'] == ALICE and response.json()['intent_id'] is None
    payload = [body for request, body in services.calls if request.url.path.endswith('/record_payment_decision')][-1]
    assert payload['p_beneficiary'] == ALICE
    assert payload['p_submitter'] == BOB  # original row owner is explicitly overridden


def test_approval_requires_beneficiary_even_with_a_valid_note(api):
    client, services, _ = api
    services.receipt = None
    post(client)
    response = client.post(f'/api/payments/admin/submissions/{PAYMENT}/review', headers={'Authorization': 'Bearer admin'},
                           json={'status': 'approved', 'review_note': 'Checked transfer'})
    assert response.status_code == 422 and 'beneficiary' in response.json()['detail']


def test_approval_rejects_a_beneficiary_without_a_profile(api):
    client, services, _ = api
    services.receipt = None
    post(client)
    services.profile = None
    response = client.post(f'/api/payments/admin/submissions/{PAYMENT}/review', headers={'Authorization': 'Bearer admin'},
                           json={'status': 'approved', 'review_note': 'Checked transfer', 'beneficiary': BOB})
    assert response.status_code == 422 and 'no profile' in response.json()['detail']


def test_repeat_submitters_are_claimants_even_after_verification(api):
    client, services, _ = api
    post(client)
    assert post(client, token='bob').json()['status'] == 'verified'
    assert services.claims[PAYMENT] == {ALICE, BOB}


def test_startup_logs_the_authoritative_client_ip_source(caplog):
    app = FastAPI()
    app.include_router(payments.router, prefix='/api')
    with caplog.at_level(logging.INFO, logger='uvicorn.error'), TestClient(app):
        pass
    assert 'Payments client IP source: ASGI request.client.host' in caplog.text
    assert 'raw forwarded headers are ignored' in caplog.text


def test_postgres_settlement_transactions():
    # CI sets the installed runtime explicitly. A missing dependency fails this
    # required money test rather than silently skipping it.
    module = os.environ.get('SWIFTCHART_TEST_PGLITE', '/private/tmp/swiftchart-payments-db-test/node_modules/@electric-sql/pglite/dist/index.js')
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(['node', str(root / 'supabase/tests/payment_api.test.mjs'), module],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_admin_identity_lookup_is_private_and_service_role_only(api):
    client, services, _ = api
    services.receipt['logs'] = [transfer(9_990_300)]
    post(client, token='bob');post(client, token='alice')
    response=client.get('/api/payments/admin/submissions',headers={'Authorization':'Bearer admin'})
    assert response.status_code==200
    assert {c['email'] for c in response.json()[0]['claimants']}=={'alice@example.test','bob@example.test'}
    assert response.json()[0]['closest_intents'][0]['owner_username']=='alice'
    services.calls=[]
    assert client.get('/api/payments/admin/submissions',headers={'Authorization':'Bearer alice'}).status_code==403
    assert not any(r.url.params.get('select')=='id,email,username' for r,_ in services.calls)
    assert 'email' not in str(client.get('/api/payments/submissions/me',headers={'Authorization':'Bearer bob'}).json())


def test_telegram_link_endpoint_uses_authenticated_owner_and_configured_bot(api):
    client,services,settings=api
    settings.telegram_bot_username='ConfiguredSwiftBot'
    result=client.post('/api/me/telegram/link',headers={'Authorization':'Bearer alice'})
    assert result.status_code==200
    assert result.json()['url']=='https://t.me/ConfiguredSwiftBot?start=link_'+'a'*32
    assert [b for r,b in services.calls if r.url.path.endswith('/create_telegram_link_code')]==[{'p_user_id':ALICE}]
    result=client.delete('/api/me/telegram',headers={'Authorization':'Bearer bob'})
    assert result.json()=={'telegram_linked':False}
    assert [b for r,b in services.calls if r.url.path.endswith('/unlink_telegram')]==[{'p_user_id':BOB}]


@pytest.mark.parametrize('status',['inactive_plan','already_linked','no_profile'])
def test_telegram_link_conflicts_are_clear(api,status):
    client,services,settings=api;settings.telegram_bot_username='ConfiguredSwiftBot';services.link_status=status
    assert client.post('/api/me/telegram/link',headers={'Authorization':'Bearer alice'}).status_code==409


def test_telegram_link_unconfigured_and_unauthenticated(api):
    client,services,settings=api
    assert client.post('/api/me/telegram/link').status_code==401
    settings.telegram_bot_username=''
    assert client.post('/api/me/telegram/link',headers={'Authorization':'Bearer alice'}).status_code==503


def test_complimentary_grant_requires_admin_and_records_actor(api):
    client,services,_=api
    body={'user_id':ALICE,'plan':'pro','days':7,'note':'Launch access'}
    assert client.post('/api/payments/admin/complimentary',json=body,headers={'Authorization':'Bearer alice'}).status_code==403
    response=client.post('/api/payments/admin/complimentary',json=body,headers={'Authorization':'Bearer admin'})
    assert response.status_code==200 and response.json()['reviewed_by']==ADMIN
    payload=[b for r,b in services.calls if r.url.path.endswith('/grant_complimentary_access')][0]
    assert payload=={'p_user_id':ALICE,'p_plan':'pro','p_days':7,'p_note':'Launch access','p_reviewed_by':ADMIN}


def test_complimentary_grant_invalidates_the_beneficiary_cache(api, monkeypatch):
    from unittest.mock import Mock
    client, _, _ = api
    invalidate = Mock()
    monkeypatch.setattr(client.app.state.entitlement_cache, 'invalidate_user', invalidate)
    response = client.post('/api/payments/admin/complimentary', headers={'Authorization':'Bearer admin'},
        json={'user_id':ALICE,'plan':'basic','days':7,'note':'Approved launch access'})
    assert response.status_code == 200
    invalidate.assert_called_once_with(ALICE)


@pytest.mark.parametrize('change',[{'note':''},{'note':'   '},{'days':0},{'days':366},{'plan':'lifetime'}])
def test_complimentary_grant_validates_term_and_note(api,change):
    client,_,_=api
    assert client.post('/api/payments/admin/complimentary',json={'user_id':ALICE,'plan':'pro','days':7,'note':'note',**change},headers={'Authorization':'Bearer admin'}).status_code==422
