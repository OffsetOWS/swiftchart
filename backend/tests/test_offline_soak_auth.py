from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from app.routes import payments
from app.services.entitlements import PlanRequired, plan_required_response, require_plan
from app.services.payment_config import PaymentSettings
from scripts.crypto_soak_auth import install


@pytest.mark.parametrize('kind,status', [('active', 200), ('free', 402), ('expired', 402), ('invalid', 401), ('anonymous', 401)])
def test_offline_fixture_uses_real_auth_and_live_entitlement(monkeypatch, kind, status):
    fixture = FastAPI()
    install(fixture, 'local-fixture-token', 'local-service-key')
    settings = PaymentSettings(_env_file=None, supabase_url='http://offline.test/offline-supabase',
        supabase_service_role_key='local-service-key', supabase_anon_key='local-service-key')
    monkeypatch.setattr(payments, 'get_payment_settings', lambda: settings)
    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: client_class(**kw, transport=httpx.ASGITransport(app=fixture)))
    app = FastAPI()
    app.add_exception_handler(PlanRequired, plan_required_response)
    @app.get('/data', dependencies=[Depends(require_plan('app'))])
    def data():
        return {'allowed': True}
    headers = {} if kind == 'anonymous' else {'Authorization': f'Bearer local-fixture-token-{kind}'}
    response = TestClient(app).get('/data', headers=headers)
    assert response.status_code == status
