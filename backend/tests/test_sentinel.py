"""Offline Sentinel regression fixtures; no live markets, bot, database or keys."""
import asyncio
from copy import deepcopy
from datetime import UTC, datetime
import json
from types import SimpleNamespace

import httpx
import pytest

from app.sentinel.config import SentinelSettings
from app.sentinel.provider import CoinGeckoClient, ProviderUnavailable
from app.sentinel.qualification import assets_from_pools, final_qualification, metric_tier, number, validated_candles
from app.sentinel.service import SentinelService, analyze_spot
from app.sentinel.store import SentinelStore


@pytest.fixture
def settings(tmp_path):
    return SentinelSettings(_env_file=None, coingecko_api_key='test-only-not-a-real-key', sentinel_database=str(tmp_path/'sentinel.db'), sentinel_request_spacing_seconds=0)


@pytest.fixture
def store(settings):
    return SentinelStore(settings.sentinel_database)


def asset():
    return {'mint':'A'*32,'pool_address':'B'*32,'symbol':'FIXTURE','state':'EXCLUDED','qualified':False,
        'market_cap_usd':60e6,'liquidity_usd':3e6,'volume_24h_usd':2e6,'transactions_24h':100,
        'pool_age_days':300,'price_usd':10,'pool_prices':[{'price':10,'liquidity':3e6}],
        'qualification_reasons':[],'candles':{},'analysis':[], 'fetched_at':10_000,'updated_at':'2026-01-01T00:00:00+00:00'}


def test_missing_cap_never_uses_fdv(settings):
    current = asset() | {'market_cap_usd':None, 'fdv_usd':1e12}
    tier, reasons = metric_tier(current, settings)
    assert tier == 'EXCLUDED'
    assert any('market cap' in reason for reason in reasons)
    assert number(float('inf')) is None
    assert number(True) is None


def test_metric_tiers_are_provisional_and_configurable(settings):
    assert metric_tier(asset(), settings)[0] == 'ESTABLISHED'
    assert metric_tier(asset() | {'market_cap_usd':10e6}, settings)[0] == 'EMERGING'
    assert metric_tier(asset() | {'market_cap_usd':2e6}, settings)[0] == 'WATCHLIST'
    strict = settings.model_copy(update={'sentinel_established':settings.sentinel_established.model_copy(update={'market_cap':1e12})})
    assert metric_tier(asset(), strict)[0] == 'EMERGING'


def test_admission_requires_history_and_explicit_enable(settings):
    previous = {'liquidity':3e6,'volume':2e6,'fetched_at':6400}
    assert not final_qualification(asset(), 'ESTABLISHED', settings, previous, 10_000, [])['qualified']
    enabled = settings.model_copy(update={'sentinel_admission_enabled':True})
    assert not final_qualification(asset(), 'ESTABLISHED', enabled, None, 10_000, [])['qualified']
    assert final_qualification(asset(), 'ESTABLISHED', enabled, previous, 10_000, [])['qualified']
    assert not final_qualification(asset(), 'ESTABLISHED', enabled, previous | {'fetched_at':0}, 10_000, [])['qualified']
    assert not final_qualification(asset(), 'ESTABLISHED', enabled, previous, 10_000, ['Candle gaps.'])['qualified']


def test_critical_liquidity_and_cross_pool_price_fail_closed(settings):
    previous = {'liquidity':10e6,'volume':2e6,'fetched_at':6400}
    assert final_qualification(asset(), 'ESTABLISHED', settings, previous, 10_000, [])['state'] == 'EXCLUDED'
    current = asset(); current['pool_prices'].append({'price':30,'liquidity':1e6})
    assert final_qualification(current, 'ESTABLISHED', settings, None, 10_000, [])['state'] == 'EXCLUDED'


def candles(count=261):
    start = 3600*1000
    return {'data':{'attributes':{'ohlcv_list':[[start+i*3600,10,12,9,11,100] for i in range(count)]}}}


def test_candles_exclude_forming_and_require_real_continuity():
    payload = candles(); now=3600*(1000+260)+1
    bars, issues = validated_candles(payload, '1h', now)
    assert len(bars) == 260 and not issues
    gap = deepcopy(payload); gap['data']['attributes']['ohlcv_list'].pop(100)
    assert any('gaps' in reason for reason in validated_candles(gap, '1h', now)[1])
    duplicate=deepcopy(payload); duplicate['data']['attributes']['ohlcv_list'].append(payload['data']['attributes']['ohlcv_list'][0])
    assert 'Duplicate' in validated_candles(duplicate, '1h', now)[1][0]
    malformed=deepcopy(payload);malformed['data']['attributes']['ohlcv_list'][0][2]=1
    assert 'Invalid' in validated_candles(malformed, '1h', now)[1][0]
    assert any('stale' in reason for reason in validated_candles(payload,'1h',now+3600*5)[1])


def test_pool_dedup_is_by_mint_not_ticker():
    included={key:{'attributes':{'address':mint,'symbol':'SAME','name':'fixture'}} for key,mint in [('a','A'*32),('b','C'*32)]}
    def pool(key, address, liquidity):
        return {'attributes':{'address':address,'reserve_in_usd':liquidity},'relationships':{'base_token':{'data':{'id':key}}}}
    result=assets_from_pools([pool('a','B'*32,10),pool('a','D'*32,20),pool('b','E'*32,30)],included,10_000)
    assert len(result)==2
    assert next(row for row in result if row['mint']=='A'*32)['pool_address']=='D'*32


def test_persistent_budget_cache_and_cross_instance_lease(store, settings):
    other=SentinelStore(settings.sentinel_database)
    assert store.claim_request(1,10)
    assert not other.claim_request(1,10)
    store.cache('key',{'data':[]},60)
    assert other.cached('key')=={'data':[]}
    token=store.acquire(0)
    assert token and other.acquire(0) is None
    other.release('wrong-token');assert other.acquire(0) is None
    store.release(token);assert other.acquire(0)


def test_qualification_transitions_are_durable(store):
    current=asset()
    store.save({'assets':[current],'updated_at':'fixture'})
    store.save({'assets':[current],'updated_at':'fixture'})
    store.save({'assets':[current | {'state':'WATCHLIST','qualification_reasons':['Waiting.']}],'updated_at':'fixture'})
    assert [row['state'] for row in store.history(current['mint'])]==['WATCHLIST','EXCLUDED']


def test_snapshot_stale_suspends_qualification_and_signals(store, settings):
    current=asset() | {'qualified':True,'state':'ESTABLISHED','analysis':[{'opportunities':['fixture']}], 'fetched_at':0}
    store.save({'assets':[current]})
    snapshot=asyncio.run(SentinelService(settings,store).snapshot())
    assert snapshot['assets'][0]['state']=='EXCLUDED'
    assert not snapshot['assets'][0]['qualified']
    assert snapshot['assets'][0]['analysis']==[]


def test_provider_caches_and_redacts_error_details(settings, store):
    requests=[]
    def handler(request):
        requests.append(request)
        assert request.headers['x-cg-pro-api-key']=='test-only-not-a-real-key'
        assert 'test-only' not in str(request.url)
        if request.url.path.endswith('/bad'):
            return httpx.Response(401,json={'error':'test-only-not-a-real-key'})
        return httpx.Response(200,json={'data':[]})
    async def run():
        client=CoinGeckoClient(settings,store,httpx.MockTransport(handler))
        try:
            await client.get('/fixture');await client.get('/fixture')
            assert client.requests==1
            with pytest.raises(ProviderUnavailable) as error: await client.get('/bad')
            assert 'test-only' not in str(error.value)
        finally: await client.close()
    asyncio.run(run());assert len(requests)==2


def test_provider_retries_and_counts_every_attempt(settings, store):
    count=0
    def handler(request):
        nonlocal count
        count+=1
        return httpx.Response(429,headers={'Retry-After':'0'}) if count<3 else httpx.Response(200,json={'data':[]})
    async def run():
        client=CoinGeckoClient(settings,store,httpx.MockTransport(handler))
        try:
            assert await client.get('/fixture')=={'data':[]}
            assert client.requests==3
        finally: await client.close()
    asyncio.run(run())


def test_candle_history_pages_past_provider_date_range(settings, store):
    seen=[]
    def handler(request):
        before=request.url.params.get('before_timestamp');seen.append(before)
        rows=[[3600*(1000+i),10,12,9,11,100] for i in (range(100,261) if before is None else range(100))]
        return httpx.Response(200,json={'data':{'attributes':{'ohlcv_list':rows}},'meta':{'base':{'address':'A'*32}}})
    async def run():
        client=CoinGeckoClient(settings,store,httpx.MockTransport(handler))
        try:
            payload=await client.candles('B'*32,'A'*32,'1h')
            assert len(payload['data']['attributes']['ohlcv_list'])==261
            assert seen==[None,str(3600*1100-1)]
        finally:await client.close()
    asyncio.run(run())


def test_disabled_routes_and_fail_closed_auth(settings, store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import sentinel
    app=FastAPI();app.include_router(sentinel.router,prefix='/api')
    monkeypatch.setattr(sentinel,'get_sentinel_settings',lambda:settings)
    with TestClient(app) as client:
        assert client.get('/api/sentinel/universe').status_code==503
        assert client.post('/api/sentinel/scan').status_code==503
        monkeypatch.setattr(sentinel,'get_sentinel_settings',lambda:settings.model_copy(update={'sentinel_enabled':True}))
        monkeypatch.setattr(sentinel,'get_sentinel_service',lambda:SentinelService(settings,store))
        assert client.post('/api/sentinel/scan').status_code==401
        assert client.get('/api/sentinel/universe').json()['assets']==[]


def test_spot_adapter_reuses_strategy_but_never_publishes_short_or_shadow(monkeypatch):
    from app.sentinel import service
    from app.strategy import trade_ideas, decision_engine
    calls=[]
    class Idea:
        entry_status='READY'
        def __init__(self,direction,decision):self.direction=direction;self.strategy_decision=decision
        def model_dump(self,**kw):return {'direction':self.direction}
    def analyze(symbol, timeframe, exchange, df, risk, htfs):
        calls.append((symbol,timeframe,exchange,len(htfs)))
        return SimpleNamespace(trade_ideas=[Idea('Long','TRADE'),Idea('Short','TRADE'),Idea('Long','SHADOW')],higher_timeframe_bias='HTF_NEUTRAL',market_condition='RANGE_BOUND',no_trade_reason=None)
    monkeypatch.setattr(trade_ideas,'analyze_dataframe',analyze)
    monkeypatch.setattr(decision_engine,'evaluate_strategy_decision',lambda idea:idea.strategy_decision)
    frame=[{'timestamp':datetime.now(UTC).isoformat(),'open':10,'high':12,'low':9,'close':11,'volume':10}]
    result=analyze_spot(asset(),{timeframe:frame for timeframe in ('1h','4h','1d')})
    assert [row['opportunities'] for row in result]==[[{'direction':'Long'}],[{'direction':'Long'}]]
    assert calls==[('A'*32,'1h','coingecko',2),('A'*32,'4h','coingecko',1)]


def test_manual_scan_verifies_auth_service_and_never_accepts_missing_configuration(settings, store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import sentinel
    triggered=[]
    monkeypatch.setattr(sentinel,'get_sentinel_settings',lambda:settings.model_copy(update={'sentinel_enabled':True}))
    monkeypatch.setattr(sentinel,'get_sentinel_service',lambda:SimpleNamespace(trigger=lambda:triggered.append(True)))
    for key in ('SUPABASE_URL','SUPABASE_ANON_KEY','VITE_SUPABASE_URL','VITE_SUPABASE_ANON_KEY'):
        monkeypatch.delenv(key,raising=False)
    app=FastAPI();app.include_router(sentinel.router,prefix='/api')
    headers={'Authorization':'Bearer isolated-test-token'}
    with TestClient(app) as client:
        assert client.post('/api/sentinel/scan',headers=headers).status_code==503
        monkeypatch.setenv('SUPABASE_URL','https://auth.example.test')
        monkeypatch.setenv('SUPABASE_ANON_KEY','isolated-public-fixture')
        status,body=401,{}
        class AuthClient:
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            async def get(self,url,headers):
                assert url=='https://auth.example.test/auth/v1/user'
                assert headers['Authorization']=='Bearer isolated-test-token'
                return httpx.Response(status,json=body)
        monkeypatch.setattr(sentinel.httpx,'AsyncClient',lambda **kwargs:AuthClient())
        assert client.post('/api/sentinel/scan',headers=headers).status_code==401
        status=503
        assert client.post('/api/sentinel/scan',headers=headers).status_code==503
        status,body=200,{'id':'isolated-user'}
        assert client.post('/api/sentinel/scan',headers=headers).status_code==202
        assert triggered==[True]


def test_liquidity_collapse_is_explained_even_below_metric_floor(settings,store,monkeypatch):
    import time
    from app.sentinel import service as module
    current=asset() | {'qualified':True,'state':'ESTABLISHED'}
    store.save({'assets':[current]})
    with store.connect() as db:
        db.execute('UPDATE runs SET fetched_at=?',(time.time()-3601,))
        db.execute('UPDATE observations SET fetched_at=?',(time.time()-3601,))
    class Provider:
        requests=0
        def __init__(self,*args):pass
        async def close(self):pass
        async def discover(self):
            return ([{'attributes':{'address':'B'*32,'reserve_in_usd':'1'},'relationships':{'base_token':{'data':{'id':'base'}}}}],
                {'base':{'attributes':{'address':'A'*32,'symbol':'FIXTURE'}}},1)
    monkeypatch.setattr(module,'CoinGeckoClient',Provider)
    instance=SentinelService(settings,store)
    asyncio.run(instance.refresh())
    latest=store.snapshot()['assets'][0]
    assert latest['state']=='EXCLUDED' and not latest['qualified']
    assert latest['qualification_reasons'][0]=='Critical liquidity deterioration detected.'
