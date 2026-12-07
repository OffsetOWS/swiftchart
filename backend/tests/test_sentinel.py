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


def test_new_discovery_scope_runs_once_without_bypassing_active_lease_or_new_cooldown(store):
    store.save({'assets':[],'coverage':{'partial':True}})
    token=store.acquire(3600,'coingecko_active_solana_catalog')
    assert token and store.acquire(3600,'coingecko_active_solana_catalog') is None
    store.release(token)
    store.save({'assets':[],'coverage':{'source':'coingecko_active_solana_catalog'}})
    assert store.acquire(3600,'coingecko_active_solana_catalog') is None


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
        monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs:AuthClient())
        assert client.post('/api/sentinel/scan',headers=headers).status_code==401
        status=503
        assert client.post('/api/sentinel/scan',headers=headers).status_code==503
        status,body=200,{'id':'00000000-0000-4000-8000-000000000001'}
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
        async def catalog(self):
            return [{'mint':'A'*32,'symbol':'FIXTURE','name':'Fixture','coingecko_id':'fixture'}]
        async def token_markets(self, entries):
            token={'id':'solana_'+'A'*32,'attributes':{'address':'A'*32,'symbol':'FIXTURE'},
                'relationships':{'top_pools':{'data':[{'id':'solana_'+'B'*32}]}}}
            pool={'id':'solana_'+'B'*32,'attributes':{'address':'B'*32,'reserve_in_usd':'1'},
                'relationships':{'base_token':{'data':{'id':'solana_'+'A'*32}}}}
            return [token],{pool['id']:pool}
    monkeypatch.setattr(module,'CoinGeckoClient',Provider)
    instance=SentinelService(settings,store)
    asyncio.run(instance.refresh())
    latest=store.snapshot()['assets'][0]
    assert latest['state']=='EXCLUDED' and not latest['qualified']
    assert latest['qualification_reasons'][0]=='Critical liquidity deterioration detected.'


def test_full_solana_catalog_includes_small_tokens_native_sol_and_aliases(settings, store):
    rows=[{'id':f'coin-{i}','name':f'Coin {i}','symbol':'same','platforms':{'solana':str(i+1).replace('0','A').rjust(32,'B')}} for i in range(140)]
    rows += [{'id':'solana','name':'Solana','symbol':'sol','platforms':{}},
        {'id':'alias','name':'Alias','symbol':'alias','platforms':{'solana':rows[0]['platforms']['solana']}},
        {'id':'ethereum-only','name':'Unrelated','platforms':{'ethereum':'0x123'}}]
    requests=[]
    def handler(request):
        requests.append(request)
        assert request.url.path.endswith('/coins/list')
        assert request.url.params['include_platform']=='true'
        assert request.url.params['status']=='active'
        return httpx.Response(200,json=rows)
    async def run():
        client=CoinGeckoClient(settings,store,httpx.MockTransport(handler))
        try:
            result=await client.catalog()
            assert len(result)==141
            assert next(x for x in result if x['mint']==rows[0]['platforms']['solana'])['coingecko_ids']==['coin-0','alias']
            assert next(x for x in result if x['coingecko_id']=='solana')['mint']=='So11111111111111111111111111111111111111112'
            assert await client.catalog()==result
        finally: await client.close()
    asyncio.run(run())
    assert len(requests)==1


def test_catalog_market_normalization_keeps_quote_identity_and_missing_data_explicit():
    from app.sentinel.catalog import catalog_market_assets
    entry={'mint':'A'*32,'symbol':'QUOTE','name':'Quote asset','coingecko_id':'quote'}
    pool={'id':'solana_'+'B'*32,'attributes':{'address':'B'*32,'reserve_in_usd':'3000000',
        'market_cap_usd':'999999999999','fdv_usd':'999999999999','base_token_price_usd':'123',
        'quote_token_price_usd':'5','price_change_percentage':{'h24':'42'}},
        'relationships':{'base_token':{'data':{'id':'solana_'+'C'*32}},'quote_token':{'data':{'id':'solana_'+'A'*32}}}}
    token={'id':'solana_'+'A'*32,'attributes':{'address':'A'*32,'symbol':'QUOTE','market_cap_usd':None,'fdv_usd':'5000'},
        'relationships':{'top_pools':{'data':[{'id':pool['id']}]}}}
    current=catalog_market_assets([entry],[token],{pool['id']:pool},10000)[0]
    assert current['price_usd']==5 and current['market_cap_usd'] is None and current['fdv_usd']==5000
    assert current['price_change_24h'] is None  # The base coin's return is not the quote's return.
    assert current['mint']==entry['mint'] and not current['qualified']
    missing=catalog_market_assets([entry],[],{},10000)[0]
    assert missing['discovery_status']=='unavailable' and missing['price_usd'] is None and not missing['qualified']
    pool['relationships']['quote_token']['data']['id']='ethereum_'+'A'*32
    assert catalog_market_assets([entry],[token],{pool['id']:pool},10000)[0]['discovery_status']=='unavailable'


def test_token_market_batch_rejects_wrong_network_or_unrequested_mint(settings, store):
    async def run():
        for response in [{'data':{}}, {'data':[{'id':'ethereum_'+'A'*32,'attributes':{'address':'A'*32}}]},
                         {'data':[{'id':'solana_'+'C'*32,'attributes':{'address':'C'*32}}]}]:
            client=CoinGeckoClient(settings,store,httpx.MockTransport(lambda request:httpx.Response(200,json=response)))
            try:
                with pytest.raises(ProviderUnavailable):await client.token_markets([{'mint':'A'*32}])
            finally: await client.close()
    asyncio.run(run())


def test_service_checks_entire_catalog_in_fifty_token_batches(settings, store, monkeypatch):
    from app.sentinel import service as module
    entries=[{'mint':str(i+1).replace('0','A').rjust(32,'B'),'coingecko_id':f'coin-{i}','symbol':f'C{i}','name':f'Coin {i}'} for i in range(137)]
    batches=[]
    class Provider:
        requests=0
        def __init__(self,*args):pass
        async def close(self):pass
        async def catalog(self):return entries
        async def token_markets(self, entries):
            batches.append([e['mint'] for e in entries])
            return [],{}  # Absent onchain data must still get a recorded check.
    monkeypatch.setattr(module,'CoinGeckoClient',Provider)
    instance=SentinelService(settings,store)
    asyncio.run(instance.refresh())
    snapshot=asyncio.run(instance.snapshot())
    assert [len(batch) for batch in batches]==[50,50,37]
    assert len(snapshot['assets'])==137 and snapshot['coverage']['market_tokens_checked']==137
    assert snapshot['coverage']['partial'] is False and snapshot['coverage']['market_data_unavailable']==137
    assert all(not row['qualified'] for row in snapshot['assets'])


def test_catalog_search_finds_nonqualified_coins_and_exact_symbols_first(settings, store):
    entries=[{'mint':'A'*32,'coingecko_id':'not-the-ticker','name':'PUMP Alternative','symbol':'OTHER'},
        {'mint':'C'*32,'coingecko_id':'pump-fun','name':'Pump.fun','symbol':'PUMP'},
        {'mint':'D'*28+'pump','coingecko_id':'unrelated','name':'Unrelated token','symbol':'OTHER'}]
    store.replace_catalog(entries)
    result=store.search('pump')
    assert result['total']==2 and result['catalog_size']==3
    assert result['assets'][0]['coingecko_id']=='pump-fun'
    assert not result['assets'][0]['qualified'] and result['assets'][0]['discovery_status']=='unavailable'
    assert store.search('C'*32)['assets'][0]['mint']=='C'*32
    assert store.search('%')['assets']==[]  # Query characters are literal, never SQL wildcards.
    with pytest.raises(ValueError):store.replace_catalog([])
    assert store.search('pump')['total']==2
    assert asyncio.run(SentinelService(settings,store).asset('C'*32)) is None  # No verified volume yet.


def test_failed_full_catalog_pass_never_reports_complete_coverage(settings, store, monkeypatch):
    from app.sentinel import service as module
    store.save({'assets':[asset()],'coverage':{'partial':True},'updated_at':'prior-cycle'})
    with store.connect() as db:db.execute('UPDATE runs SET fetched_at=0')
    class Provider:
        requests=0
        def __init__(self,*args):pass
        async def close(self):pass
        async def catalog(self):return [{'mint':'A'*32,'symbol':'A','name':'Asset','coingecko_id':'a'}]
        async def token_markets(self, entries):raise ProviderUnavailable('Sentinel provider request budget reached.')
    monkeypatch.setattr(module,'CoinGeckoClient',Provider)
    instance=SentinelService(settings,store)
    asyncio.run(instance.refresh())
    result=asyncio.run(instance.snapshot())
    assert result['coverage']['partial'] is True and result['updated_at']=='prior-cycle'
    assert result['error']=='Sentinel provider request budget reached.'


def test_candle_slots_rotate_across_catalog_candidates(settings, store, monkeypatch):
    import time
    from app.sentinel import service as module
    entries=[{'mint':'A'*32,'symbol':'A','name':'A','coingecko_id':'a'},
        {'mint':'C'*32,'symbol':'C','name':'C','coingecko_id':'c'}]
    calls=[]
    class Provider:
        requests=0
        def __init__(self,*args):pass
        async def close(self):pass
        async def catalog(self):return entries
        async def token_markets(self, batch):return [],{}
        async def token_info(self,pool):calls.append(pool);return {'data':[]}
        async def candles(self,pool,mint,frame):return {'meta':{'base':{'address':mint}}}
    def markets(batch,tokens,included,now):
        return [asset() | entry | {'pool_address':('B' if entry['symbol']=='A' else 'D')*32,
            'volume_24h_usd':3e6 if entry['symbol']=='A' else 2e6,
            'fetched_at':now,'discovery_status':'available'} for entry in batch]
    monkeypatch.setattr(module,'CoinGeckoClient',Provider)
    monkeypatch.setattr(module,'catalog_market_assets',markets)
    monkeypatch.setattr(module,'validated_candles',lambda *args:([],[]))
    instance=SentinelService(settings.model_copy(update={'sentinel_max_candle_assets':1}),store)
    asyncio.run(instance.refresh())
    with store.connect() as db:db.execute('UPDATE runs SET fetched_at=?',(time.time()-3601,))
    asyncio.run(instance.refresh())
    assert calls==['B'*32,'D'*32]
    assert all(not a['qualified'] for a in store.snapshot()['assets'])


def test_search_endpoint_is_local_bounded_and_redacts_engine_diagnostics(settings, store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import sentinel
    store.replace_catalog([{'mint':'A'*32,'symbol':'PUMP','name':'Pump fixture','coingecko_id':'pump-fixture'}])
    store.save({'assets':[asset() | {'symbol':'PUMP','qualification_reasons':['Internal diagnostic.'],'candles':{'fixture':['private']}}]})
    monkeypatch.setattr(sentinel,'get_sentinel_settings',lambda:settings.model_copy(update={'sentinel_enabled':True}))
    monkeypatch.setattr(sentinel,'get_sentinel_service',lambda:SentinelService(settings,store))
    app=FastAPI();app.include_router(sentinel.router,prefix='/api')
    with TestClient(app) as client:
        assert client.get('/api/sentinel/search?q=x').status_code==422
        response=client.get('/api/sentinel/search?q=pump')
        assert response.status_code==200 and len(response.json()['assets'])==1
        assert 'qualification_reasons' not in response.json()['assets'][0]
        assert 'candles' not in response.json()['assets'][0]
        assert client.get('/api/sentinel/universe').json()['assets']==[]


def test_general_volume_floor_applies_to_every_tier_with_inclusive_boundary(settings):
    for cap, expected_tier in ((60e6, 'ESTABLISHED'), (10e6, 'EMERGING'), (2e6, 'WATCHLIST')):
        assert metric_tier(asset() | {'market_cap_usd':cap, 'volume_24h_usd':199999.99},settings)[0]=='EXCLUDED'
        assert metric_tier(asset() | {'market_cap_usd':cap, 'volume_24h_usd':200000},settings)[0]==expected_tier
    for volume in (None, '', 0, -1, True, float('nan'), float('inf')):
        assert metric_tier(asset() | {'volume_24h_usd':volume},settings)[0]=='EXCLUDED'
    stricter=settings.model_copy(update={'sentinel_min_volume_usd':3e6})
    assert metric_tier(asset(),stricter)[0]=='EXCLUDED'


def test_final_admission_cannot_bypass_general_volume_floor(settings):
    enabled=settings.model_copy(update={'sentinel_admission_enabled':True})
    current=asset() | {'volume_24h_usd':199999, 'qualified':True, 'analysis':[{'opportunities':['old']}]}
    result=final_qualification(current,'ESTABLISHED',enabled,{'liquidity':3e6,'volume':2e6,'fetched_at':6400},10000,[])
    assert result['state']=='EXCLUDED' and not result['qualified'] and result['analysis']==[]
    assert '$200,000' in result['qualification_reasons'][0]
    boundary=asset() | {'volume_24h_usd':200000}
    admitted=final_qualification(boundary,'ESTABLISHED',enabled,{'liquidity':3e6,'volume':200000,'fetched_at':6400},10000,[])
    assert admitted['state']=='ESTABLISHED' and admitted['qualified']
    low_prev=final_qualification(asset() | {'volume_24h_usd':250000},'ESTABLISHED',enabled,{'liquidity':3e6,'volume':199999,'fetched_at':6400},10000,[])
    assert not low_prev['qualified']


def test_volume_filter_precedes_search_limit_and_excludes_unknown_volume(settings, store):
    import time
    entries=[{'mint':letter*32,'symbol':symbol,'name':name,'coingecko_id':name} for letter,symbol,name in
        [('A','PUMP','Pump low'),('C','BOUNDARY','Pump boundary'),('D','HIGH','Pump high'),('E','UNKNOWN','Pump unknown')]]
    store.replace_catalog(entries)
    store.save({'assets':[asset() | entry | {'volume_24h_usd':volume,'fetched_at':time.time()} for entry,volume in
        zip(entries[:3],[199999.99,200000,2000000])]})
    result=store.search('pump',limit=1,min_volume=200000)
    assert result['total']==2 and len(result['assets'])==1
    assert result['assets'][0]['volume_24h_usd']>=200000
    assert len(asyncio.run(SentinelService(settings,store).search('pump'))['assets'])==2


def test_cached_low_volume_rows_lose_qualification_and_public_access_immediately(settings, store, monkeypatch):
    import time
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import sentinel
    current=asset() | {'state':'ESTABLISHED','qualified':True,'volume_24h_usd':150000,
        'fetched_at':time.time(),'symbol':'LOW','analysis':[{'opportunities':['old']}]}
    store.replace_catalog([{'mint':current['mint'],'symbol':'LOW','name':'Low token','coingecko_id':'low'}])
    store.save({'assets':[current]})
    instance=SentinelService(settings,store)
    result=asyncio.run(instance.snapshot())['assets'][0]
    assert result['state']=='EXCLUDED' and not result['qualified'] and result['analysis']==[]
    monkeypatch.setattr(sentinel,'get_sentinel_settings',lambda:settings.model_copy(update={'sentinel_enabled':True}))
    monkeypatch.setattr(sentinel,'get_sentinel_service',lambda:instance)
    app=FastAPI();app.include_router(sentinel.router,prefix='/api')
    with TestClient(app) as client:
        assert client.get('/api/sentinel/universe').json()['assets']==[]
        assert client.get('/api/sentinel/search?q=LOW').json()['assets']==[]
        assert client.get('/api/sentinel/assets/' + current['mint']).status_code==404
    assert store.snapshot()['assets'][0]['qualified']  # Historical evidence is not rewritten by a read.


def test_qualification_explanation_reports_actual_thresholds_and_passed_evidence(settings):
    from app.sentinel.explanation import qualification_explanation
    current=asset() | {'state':'ESTABLISHED','candidate_tier':'ESTABLISHED','qualified':True,'stale':False,
        'candles':{'1h':[{}]*260,'4h':[{}]*260,'1d':[{}]*220}}
    original=deepcopy(current)
    explanation=qualification_explanation(current,settings)
    assert explanation['title']=='Why FIXTURE qualified'
    assert all(check['status']=='passed' for check in explanation['checks'])
    volume=next(check for check in explanation['checks'] if check['title']=='24-hour trading volume')
    assert '$2,000,000' in volume['text'] and '$200,000' in volume['text']
    assert volume['required']==200000
    assert '220 of 220' in next(check['text'] for check in explanation['checks'] if check['title']=='Chart history')
    assert current==original


def test_watchlist_explanation_is_not_a_qualification_claim_or_engine_dashboard(settings):
    from app.sentinel.explanation import qualification_explanation
    current=asset() | {'state':'WATCHLIST','candidate_tier':'ESTABLISHED','stale':False,
        'candles':{'1h':[{}]*260,'4h':[{}]*260,'1d':[{}]*215},
        'qualification_reasons':['1D needs 220 complete candles; received 215.',
            'Automatic admission is pending qualification review.','Candle qualification is queued within the request budget.']}
    explanation=qualification_explanation(current,settings)
    assert not explanation['qualified'] and 'on Watchlist' in explanation['title']
    chart=next(check for check in explanation['checks'] if check['title']=='Chart history')
    assert chart['status']=='pending' and '215 of 220' in chart['text']
    public=json.dumps(explanation).lower()
    assert not any(word in public for word in ('request budget','queued','automatic admission','provisional policy'))
    strict=settings.model_copy(update={'sentinel_min_volume_usd':3e6})
    assert qualification_explanation(current,strict)['checks'][0]['status']=='failed'
    assert '$3,000,000' in qualification_explanation(current,strict)['checks'][0]['text']


def test_explanations_keep_stale_data_unknown_values_and_blocking_reasons_explicit(settings):
    from app.sentinel.explanation import qualification_explanation
    current=asset() | {'state':'ESTABLISHED','qualified':True,'stale':True}
    explanation=qualification_explanation(current,settings)
    assert not explanation['qualified'] and 'fresh data' in explanation['title']
    assert not any(check['status']=='passed' for check in explanation['checks'])
    missing=qualification_explanation(asset() | {'market_cap_usd':None,'fdv_usd':1e12,
        'qualification_reasons':['Price consistency across discovered liquid pools failed.']},settings)
    cap=next(check for check in missing['checks'] if check['title']=='Market capitalization')
    assert cap['status']=='unavailable' and '1,000,000,000,000' not in cap['text']
    assert any('Prices across' in reason for reason in missing['blockers'])


def test_asset_api_includes_plain_language_explanation_without_changing_qualification(settings,store,monkeypatch):
    import time
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import sentinel
    current=asset() | {'state':'WATCHLIST','fetched_at':time.time()}
    store.save({'assets':[current]})
    instance=SentinelService(settings,store)
    monkeypatch.setattr(sentinel,'get_sentinel_settings',lambda:settings.model_copy(update={'sentinel_enabled':True}))
    monkeypatch.setattr(sentinel,'get_sentinel_service',lambda:instance)
    app=FastAPI();app.include_router(sentinel.router,prefix='/api')
    with TestClient(app) as client:
        response=client.get('/api/sentinel/assets/'+current['mint'])
        assert response.status_code==200
        result=response.json()
        assert not result['qualified'] and not result['qualification_explanation']['qualified']
        assert result['qualification_explanation']['checks'][0]['title']=='24-hour trading volume'


def test_default_candle_capacity_is_ten_and_freshness_window_is_bounded(settings):
    assert settings.sentinel_max_candle_assets == 10
    assert settings.sentinel_candle_freshness_seconds == 21600
    assert settings.sentinel_admission_enabled is False


def test_valid_candle_assessment_preserves_across_rotation_until_freshness_expiry(settings, store, monkeypatch):
    import time
    from app.sentinel import service as module
    now_ref = [1_800_000_000.0]
    monkeypatch.setattr(module.time, 'time', lambda: now_ref[0])
    entries = [
        {'mint': 'A'*32, 'symbol': 'FIRST', 'name': 'First', 'coingecko_id': 'first'},
        {'mint': 'C'*32, 'symbol': 'SECOND', 'name': 'Second', 'coingecko_id': 'second'},
    ]
    with store.connect() as db:
        db.execute("INSERT INTO observations VALUES (?,?,?,?)", ('B'*32, now_ref[0]-4000, 3e6, 2e6))
        db.execute("INSERT INTO observations VALUES (?,?,?,?)", ('D'*32, now_ref[0]-4000, 3e6, 2e6))
    calls = []

    class Provider:
        requests = 0
        def __init__(self, *args): pass
        async def close(self): pass
        async def catalog(self): return entries
        async def token_markets(self, batch): return [], {}
        async def token_info(self, pool):
            calls.append(pool)
            return {'data': [{'attributes': {'address': 'A'*32 if pool == 'B'*32 else 'C'*32, 'is_honeypot': False}}]}
        async def candles(self, pool, mint, frame): return {'meta': {'base': {'address': mint}}}

    def markets(batch, tokens, included, now):
        return [asset() | entry | {
            'pool_address': ('B' if entry['symbol'] == 'FIRST' else 'D')*32,
            'volume_24h_usd': 800_000 if entry['symbol'] == 'FIRST' else 500_000,
            'fetched_at': now, 'discovery_status': 'available',
        } for entry in batch]

    monkeypatch.setattr(module, 'CoinGeckoClient', Provider)
    monkeypatch.setattr(module, 'catalog_market_assets', markets)
    monkeypatch.setattr(module, 'validated_candles', lambda payload, tf, now: ([{'close': 10.0}], []))
    monkeypatch.setattr(module, 'analyze_spot', lambda a, frames: [{'timeframe': '4h', 'direction': 'HTF_BULLISH', 'market_regime': 'TRENDING', 'reason': '', 'opportunities': []}])

    admitted_cfg = settings.model_copy(update={'sentinel_max_candle_assets': 1, 'sentinel_admission_enabled': True, 'sentinel_candle_freshness_seconds': 21600})
    instance = SentinelService(admitted_cfg, store)

    # Cycle 1 assesses FIRST
    asyncio.run(instance.refresh())
    assert calls == ['B'*32]
    first_c1 = store.asset('A'*32)
    assert first_c1['qualified'] is True and first_c1['state'] == 'ESTABLISHED'

    # Cycle 2 (+3700s): rotates candle slot to SECOND; FIRST preserves its valid assessment without reset
    now_ref[0] += 3700
    with store.connect() as db:
        db.execute("UPDATE runs SET fetched_at=?", (now_ref[0]-3700,))
        db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?)", ('B'*32, now_ref[0]-4000, 3e6, 800_000))
        db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?)", ('D'*32, now_ref[0]-4000, 3e6, 500_000))
    asyncio.run(instance.refresh())
    assert calls == ['B'*32, 'D'*32]
    first_c2 = store.asset('A'*32)
    second_c2 = store.asset('C'*32)
    assert first_c2['qualified'] is True and first_c2['state'] == 'ESTABLISHED'
    assert first_c2['candles']['1h'] == [{'close': 10.0}]
    assert second_c2['qualified'] is True and second_c2['state'] == 'ESTABLISHED'

    # Cycle 3 (+22000s past FIRST check): freshness window expired, SECOND gets slot if older or FIRST expires when unpicked
    now_ref[0] += 22000
    with store.connect() as db:
        db.execute("UPDATE runs SET fetched_at=?", (now_ref[0]-3700,))
        db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?)", ('B'*32, now_ref[0]-4000, 3e6, 800_000))
        db.execute("INSERT OR REPLACE INTO observations VALUES (?,?,?,?)", ('D'*32, now_ref[0]-4000, 3e6, 500_000))
    # Force FIRST's pool to change so preservation must fail closed even within window
    def markets_changed_pool(batch, tokens, included, now):
        rows = markets(batch, tokens, included, now)
        rows[0]['pool_address'] = 'E'*32
        return rows
    monkeypatch.setattr(module, 'catalog_market_assets', markets_changed_pool)
    # Give SECOND older timestamp so SECOND takes the 1 slot and FIRST must test preservation
    with store.connect() as db:
        db.execute("UPDATE assets SET payload=json_set(payload,'$.technical_checked_at',1) WHERE mint=?", ('C'*32,))
    asyncio.run(instance.refresh())
    first_c3 = store.asset('A'*32)
    assert first_c3['qualified'] is False and first_c3['state'] == 'WATCHLIST'
    assert first_c3['candles'] == {}


def test_shadow_technical_analysis_runs_without_exposing_public_signals(settings, store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import sentinel
    from app.sentinel import service as module
    import time

    now = time.time()
    entry = {'mint': 'A'*32, 'symbol': 'SHADOW', 'name': 'Shadow token', 'coingecko_id': 'shadow'}
    with store.connect() as db:
        db.execute("INSERT INTO observations VALUES (?,?,?,?)", ('B'*32, now-4000, 3e6, 500_000))

    class Provider:
        requests = 0
        def __init__(self, *args): pass
        async def close(self): pass
        async def catalog(self): return [entry]
        async def token_markets(self, batch): return [], {}
        async def token_info(self, pool): return {'data': [{'attributes': {'address': 'A'*32, 'is_honeypot': False}}]}
        async def candles(self, pool, mint, frame): return {'meta': {'base': {'address': mint}}}

    def markets(batch, tokens, included, ts):
        return [asset() | entry | {'pool_address': 'B'*32, 'volume_24h_usd': 500_000, 'fetched_at': ts, 'discovery_status': 'available'}]

    fake_ready = [{'timeframe': '4h', 'direction': 'HTF_BULLISH', 'market_regime': 'TRENDING_UP', 'reason': '',
        'opportunities': [{'direction': 'long', 'strategy_decision': 'TRADE', 'entry_status': 'READY',
            'entry_zone': [9.8, 10.0], 'stop_loss': 9.2, 'take_profit_1': 11.5, 'risk_reward_ratio': 2.5}]}]

    monkeypatch.setattr(module, 'CoinGeckoClient', Provider)
    monkeypatch.setattr(module, 'catalog_market_assets', markets)
    monkeypatch.setattr(module, 'validated_candles', lambda payload, tf, ts: ([{'close': 10.0}], []))
    monkeypatch.setattr(module, 'analyze_spot', lambda a, frames: fake_ready)

    cfg = settings.model_copy(update={'sentinel_enabled': True, 'sentinel_admission_enabled': False})
    instance = SentinelService(cfg, store)
    asyncio.run(instance.refresh())

    # Internal shadow audit recorded the genuine strategy opportunity
    shadows = store.shadow_evaluations()
    assert len(shadows) == 1
    assert shadows[0]['symbol'] == 'SHADOW' and shadows[0]['ready_count'] == 1
    assert shadows[0]['ready_opportunities'][0]['risk_reward_ratio'] == 2.5

    # Public API MUST keep admission disabled and strip all shadow fields/trades
    monkeypatch.setattr(sentinel, 'get_sentinel_settings', lambda: cfg)
    monkeypatch.setattr(sentinel, 'get_sentinel_service', lambda: instance)
    app = FastAPI(); app.include_router(sentinel.router, prefix='/api')
    with TestClient(app) as client:
        uni = client.get('/api/sentinel/universe').json()
        assert uni['admission_enabled'] is False
        assert 'shadow_summary' not in uni and 'shadow_records' not in uni
        assert len(uni['assets']) == 1
        row = uni['assets'][0]
        assert row['qualified'] is False and row['state'] == 'WATCHLIST' and row['analysis'] == []
        assert not any(k.startswith('shadow_') or k == 'candle_issues' for k in row)

        srch = client.get('/api/sentinel/search?q=SHADOW').json()['assets'][0]
        assert srch['qualified'] is False and srch['analysis'] == []
        assert not any(k.startswith('shadow_') or k == 'candle_issues' for k in srch)

        detail = client.get('/api/sentinel/assets/' + 'A'*32).json()
        assert detail['qualified'] is False and detail['state'] == 'WATCHLIST' and detail['analysis'] == []
        assert not any(k.startswith('shadow_') or k == 'candle_issues' for k in detail)
