from datetime import UTC, datetime, timedelta
import time

import httpx
import pytest
from fastapi import FastAPI, Depends
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.main import app
from app.services.entitlements import Entitlement, entitlement_context, PlanRequired, plan_required_response, require_plan
from app.services.payment_config import PaymentSettings
from app.services.payment_http import payment_lifespan
from scripts.crypto_soak_auth import fixture_token


def public_route(path):
    return (path == '/health' or path.startswith('/api/payments/')
            or path in {'/api/me/plan','/api/me/telegram','/api/me/telegram/link'}
            or internal_route(path))


def internal_route(path):
    # Agent Swift's private API: internal token only, blocked at nginx ingress.
    return path.startswith('/internal/')


def gated(dependant):
    return getattr(dependant.call,'plan_feature',None)=='app' or any(gated(dep) for dep in dependant.dependencies)


def test_every_deployed_data_route_has_require_plan_dependency():
    data=[route for route in app.routes if isinstance(route,APIRoute) and not public_route(route.path)]
    assert len(data)>=30
    assert not [route.path for route in data if not gated(route.dependant)]


@pytest.mark.parametrize('plan,status,offset,allowed',[
 ('basic','active',1,True),('pro','active',1,True),('basic','active',0,False),
 ('pro','active',-1,False),('basic','free',1,False),(None,'active',1,False)])
def test_plan_gate_uses_verified_owner_and_strict_expiry(plan,status,offset,allowed):
    async def context():
        return Entitlement('verified-user',plan,time.time()+offset*86400,time.time()+3600,
                           None if status=='active' else 402)
    local=FastAPI();local.add_exception_handler(PlanRequired,plan_required_response)
    local.dependency_overrides[entitlement_context]=context
    @local.get('/data',dependencies=[Depends(require_plan('app'))])
    def data():return {'private':'result'}
    result=TestClient(local).get('/data')
    assert result.status_code==(200 if allowed else 402)
    if not allowed:assert result.json()['code']=='plan_required'


def test_auth_service_outage_cannot_return_data(monkeypatch):
    from app.routes import payments
    settings=PaymentSettings(_env_file=None,supabase_url='https://db.example',supabase_service_role_key='private-test-key')
    monkeypatch.setattr(payments,'get_payment_settings',lambda:settings)
    real=httpx.AsyncClient
    def offline(request):return httpx.Response(503)
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:real(**kw,transport=httpx.MockTransport(offline)))
    local=FastAPI(lifespan=payment_lifespan)
    @local.get('/data', dependencies=[Depends(require_plan('app'))])
    def data():return {'ideas':[]}
    token=fixture_token('test','active',int(time.time())+3600)
    with TestClient(local) as client:
        result=client.get('/data',headers={'Authorization':f'Bearer {token}'})
    assert result.status_code==503 and 'ideas' not in result.json()


def test_unpaid_user_gets_402_on_every_data_route_before_its_handler():
    import re
    async def context():raise PlanRequired('https://swiftchart.xyz/app/upgrade')
    app.dependency_overrides[entitlement_context]=context
    try:
        client=TestClient(app)
        for route in app.routes:
            if not isinstance(route,APIRoute) or public_route(route.path):continue
            path=re.sub(r'\{[^}]+\}','1',route.path)
            for method in route.methods:
                result=client.request(method,path,json={} if method in {'POST','PATCH','PUT'} else None)
                assert result.status_code==402,(method,path,result.text)
                assert result.json()['code']=='plan_required'
                assert 'no-store' in result.headers['cache-control']
    finally:app.dependency_overrides.pop(entitlement_context,None)


def test_paid_user_cannot_select_another_paper_trade_owner():
    async def context():return Entitlement('verified-user','basic',time.time()+86400,time.time()+3600)
    app.dependency_overrides[entitlement_context]=context
    try:assert TestClient(app).get('/api/paper-trades?user_id=another-user').status_code==403
    finally:app.dependency_overrides.pop(entitlement_context,None)


def test_internal_agent_routes_refuse_callers_without_the_internal_token():
    import re
    client=TestClient(app)
    internal=[route for route in app.routes if isinstance(route,APIRoute) and internal_route(route.path)]
    assert internal
    for route in internal:
        path=re.sub(r'\{[^}]+\}','1',route.path)
        for method in route.methods:
            result=client.request(method,path,json={} if method in {'POST','PATCH','PUT'} else None)
            assert result.status_code in {401,403},(method,path,result.status_code)


def test_public_outcomes_feed_exposes_closed_results_only():
    from app.routes.public_outcomes import public_outcome
    assert public_outcome({'result':'OPEN','symbol':'ETHUSDT'}) is None
    assert public_outcome({'result':'NO_ENTRY','symbol':'ETHUSDT'}) is None
    item=public_outcome({'id':1,'result':'WIN','symbol':'ETHUSDT','direction':'LONG','gross_r_multiple':2.0,
                         'entry_zone_low':1,'stop_loss':0.5,'take_profit_1':3,'closed_at':'2026-12-01T00:00:00Z'})
    assert item['gross_r_multiple']==2.0
    assert not {'entry_zone_low','entry_zone_high','stop_loss','take_profit_1','take_profit_2','reason'} & set(item)
