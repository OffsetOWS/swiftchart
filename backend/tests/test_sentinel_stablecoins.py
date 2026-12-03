"""Stablecoin exclusions affect Sentinel assets, not quote pools or other engines."""
import asyncio
import time
from types import SimpleNamespace
import httpx
import pytest

from app.sentinel.stablecoins import CACHE_KEY, is_usd_stablecoin, classified_usd_ids
from app.sentinel.store import SentinelStore
from app.sentinel.service import SentinelService
from app.sentinel.config import SentinelSettings
from app.sentinel.provider import CoinGeckoClient, ProviderUnavailable


def token(mint, coin_id, symbol):
    return {'mint':mint,'coingecko_id':coin_id,'coingecko_ids':[coin_id],'symbol':symbol,'name':symbol,
        'state':'WATCHLIST','qualified':False,'fetched_at':time.time(),'updated_at':'2026-12-03T12:00:00Z',
        'volume_24h_usd':2e6,'liquidity_usd':1e6,'price_usd':1,'qualification_reasons':[],'analysis':[]}


@pytest.mark.parametrize('coin_id',['paypal-usd','usd-coin','tether','global-dollar','cash-4','jupusd','usd1-wlfi','syrupusdc','usdh','uxd-stablecoin','usd-coin-wormhole-from-ethereum','frontier-stable-token','stable-coin-2'])
def test_usd_stables_and_wrappers_are_excluded_by_identity(coin_id):
    assert is_usd_stablecoin({'coingecko_id':coin_id})


def test_ticker_collisions_and_usdc_quote_pools_do_not_hide_normal_assets():
    assert not is_usd_stablecoin({'coingecko_id':'unrelated-meme','symbol':'USDC','name':'USD stablecoin fan token'})
    assert not is_usd_stablecoin({'coingecko_id':'solana','symbol':'SOL','market_research':{'pools':[{'name':'SOL / USDC'}]}})
    assert not is_usd_stablecoin({'coingecko_id':'euro-coin','symbol':'EURC'})
    assert is_usd_stablecoin({'mint':'2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo'})


def test_cached_assets_search_totals_deep_links_and_restart_use_same_policy(tmp_path):
    settings=SentinelSettings(_env_file=None,sentinel_enabled=True,sentinel_database=str(tmp_path/'sentinel.db'))
    store=SentinelStore(settings.sentinel_database)
    assets=[token('A'*32,'paypal-usd','PYUSD'),token('B'*32,'solana','SOL'),token('C'*32,'new-usd-stable','NEWUSD')]
    store.replace_catalog(assets);store.save({'assets':assets})
    service=SentinelService(settings,store)
    # Persisted classification also reaches an already-running reader.
    store.cache(CACHE_KEY,['new-usd-stable'],-1)
    async def run():
        assert [a['symbol'] for a in (await service.snapshot())['assets']]==['SOL']
        assert (await service.search('USD'))['total']==0
        assert (await service.search('SOL'))['assets'][0]['symbol']=='SOL'
        assert await service.asset('A'*32) is None
        assert await service.asset('C'*32) is None
        assert (await service.asset('B'*32))['symbol']=='SOL'
        restarted=SentinelService(settings,store)
        assert await restarted.asset('C'*32) is None
    asyncio.run(run())


def test_provider_classification_paginates_caches_and_keeps_non_usd_stables(tmp_path):
    settings=SentinelSettings(_env_file=None,coingecko_api_key='fixture',sentinel_request_spacing_seconds=0,sentinel_database=str(tmp_path/'sentinel.db'))
    store=SentinelStore(settings.sentinel_database);calls=[]
    def handler(request):
        category=request.url.params['category'];page=int(request.url.params['page']);calls.append((category,page))
        if category=='usd-stablecoin':
            rows=[{'id':'usd-fixture-'+str(i)} for i in range(250)] if page==1 else [{'id':'usd-final'}]
        else:
            rows=[{'id':'usd-wrapper','symbol':'sUSDC','name':'USD wrapper'},{'id':'euro-stable','symbol':'EURC','name':'Euro stable'}]
        return httpx.Response(200,json=rows)
    async def run():
        client=CoinGeckoClient(settings,store,httpx.MockTransport(handler))
        try:
            ids=await client.usd_stablecoin_ids()
            assert len(ids)==252 and 'usd-wrapper' in ids and 'euro-stable' not in ids
            assert 'usd-final' in store.stablecoin_ids()
            await client.usd_stablecoin_ids()
            assert len(calls)==4
        finally:await client.close()
    asyncio.run(run())


def test_arbitrary_usd_names_are_not_classification_evidence():
    assert classified_usd_ids([{'id':'euro-stable','symbol':'EURC'}],'stablecoins')==set()
