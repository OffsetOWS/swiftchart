import json
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from app.config import get_settings
from app.routes import paper_trades
from app.services import authentication
from app.utils import database
from app.utils.database import get_connection

A = '00000000-0000-4000-8000-000000000001'
B = '00000000-0000-4000-8000-000000000002'


def payload(**changes):
    return dict(signal_id='signal-auth-check',symbol='BTCUSDT',timeframe='4h',exchange='hyperliquid',
                direction='Long',entry_price=100,stop_loss=95,take_profit_1=110,take_profit_2=120,size=1,**changes)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///' + str(tmp_path/'private.db'))
    monkeypatch.setenv('SUPABASE_URL', 'https://auth.example')
    monkeypatch.setenv('SUPABASE_ANON_KEY', 'public-test-key')
    get_settings.cache_clear();database._INITIALIZED=False;database.init_db()
    original=httpx.AsyncClient
    def provider(request):
        assert str(request.url)=='https://auth.example/auth/v1/user'
        assert request.headers['apikey']=='public-test-key'
        token=request.headers.get('authorization')
        if token=='Bearer alice':return httpx.Response(200,json={'id':A})
        if token=='Bearer bob':return httpx.Response(200,json={'id':B})
        if token=='Bearer outage':return httpx.Response(503,json={})
        if token=='Bearer malformed':return httpx.Response(200,json={'id':'not-a-uuid'})
        return httpx.Response(401,json={})
    monkeypatch.setattr(authentication.httpx,'AsyncClient',lambda **kw:original(**kw,transport=httpx.MockTransport(provider)))
    async def unchanged(rows):return rows
    monkeypatch.setattr(paper_trades,'_refresh_crypto_paper_trades',unchanged)
    app=FastAPI();app.include_router(paper_trades.router,prefix='/api')
    with TestClient(app) as c:yield c
    database._INITIALIZED=False;get_settings.cache_clear()


def headers(user='alice'):return {'Authorization':'Bearer '+user}


@pytest.mark.parametrize('method,path,body',[
    ('get','/api/paper-trades',None),('get','/api/paper-trades/1',None),
    ('post','/api/paper-trade',payload()),('patch','/api/paper-trades/1',{'status':'closed','result':'closed'}),
])
def test_every_saved_trade_operation_requires_verified_identity(client,method,path,body):
    kwargs={'json':body} if body else {}
    assert getattr(client,method)(path,**kwargs).status_code==401
    assert getattr(client,method)(path,headers=headers('forged'),**kwargs).status_code==401
    with get_connection() as db:assert db.execute('SELECT count(*) FROM paper_trades').fetchone()[0]==0


def test_saved_trade_owner_is_derived_from_auth_and_unscoped_reads_are_private(client):
    first=client.post('/api/paper-trade',json=payload(),headers=headers());assert first.status_code==200
    a=first.json();assert a['user_id']==A
    second=client.post('/api/paper-trade',json=payload(),headers=headers('bob'));assert second.status_code==200
    b=second.json();assert b['user_id']==B and b['id']!=a['id']
    rows=client.get('/api/paper-trades',headers=headers()).json();assert [r['id'] for r in rows]==[a['id']]
    assert client.get('/api/paper-trades?user_id='+B,headers=headers()).status_code==403
    assert client.get('/api/paper-trades/'+str(b['id']),headers=headers()).status_code==404
    own=client.get('/api/paper-trades/'+str(a['id'])+'?user_id='+A,headers=headers());assert own.status_code==200
    assert client.post('/api/paper-trade',json=payload(),headers=headers()).json()['already_taken'] is True


@pytest.mark.parametrize('changes',[{'user_id':B},{'notes':json.dumps({'user_id':B})}])
def test_caller_cannot_create_a_trade_for_another_user(client,changes):
    assert client.post('/api/paper-trade',json=payload(**changes),headers=headers()).status_code==403
    with get_connection() as db:assert db.execute('SELECT count(*) FROM paper_trades').fetchone()[0]==0


def test_cross_user_updates_do_not_mutate_or_reveal_saved_trade(client):
    trade=client.post('/api/paper-trade',json=payload(),headers=headers('bob')).json()
    path='/api/paper-trades/'+str(trade['id']);body={'status':'closed','result':'loss','pnl':-1}
    assert client.patch(path,json=body,headers=headers()).status_code==404
    assert client.patch(path+'?user_id='+B,json=body,headers=headers()).status_code==403
    with get_connection() as db:assert db.execute('SELECT status FROM paper_trades WHERE id=?',(trade['id'],)).fetchone()[0]=='taken'
    own=client.patch(path,json=body,headers=headers('bob'));assert own.status_code==200 and own.json()['result']=='loss'


@pytest.mark.parametrize('token',['outage','malformed'])
def test_authentication_provider_failure_fails_closed(client,token):
    assert client.get('/api/paper-trades',headers=headers(token)).status_code==503


def test_missing_auth_configuration_never_accepts_a_development_token(client,monkeypatch):
    for name in ('SUPABASE_URL','SUPABASE_ANON_KEY','VITE_SUPABASE_URL','VITE_SUPABASE_ANON_KEY'):monkeypatch.delenv(name,raising=False)
    get_settings.cache_clear()
    assert client.get('/api/paper-trades',headers=headers()).status_code==503


def test_authentication_supports_existing_server_environment_files(client, monkeypatch, tmp_path):
    for name in ('SUPABASE_URL','SUPABASE_ANON_KEY','VITE_SUPABASE_URL','VITE_SUPABASE_ANON_KEY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path/'.env').write_text('VITE_SUPABASE_URL=https://auth.example\nVITE_SUPABASE_ANON_KEY=public-test-key\n')
    get_settings.cache_clear()
    assert client.get('/api/paper-trades',headers=headers()).status_code==200
