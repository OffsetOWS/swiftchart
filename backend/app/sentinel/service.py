import asyncio
from collections import Counter
from datetime import UTC, datetime
import logging
import time

from app.sentinel.config import get_sentinel_settings
from app.sentinel.provider import CoinGeckoClient, ProviderUnavailable
from app.sentinel.qualification import assets_from_pools, final_qualification, metric_tier, number, timestamp, validated_candles
from app.sentinel.store import SentinelStore

logger = logging.getLogger(__name__)


def analyze_spot(asset, frames):
    """Reuse existing rules without saving into perpetual history/execution feeds."""
    import pandas as pd
    from app.config import get_settings
    from app.models.schemas import RiskSettings
    from app.strategy.trade_ideas import analyze_dataframe
    from app.strategy.decision_engine import evaluate_strategy_decision

    settings = get_settings()
    dataframes = {}
    for timeframe, bars in frames.items():
        df = pd.DataFrame(bars)
        df['timestamp'] = pd.to_datetime(df['timestamp'], utc=True)
        df['complete'] = True
        df.attrs.update(timeframe=timeframe, requested_at=asset['updated_at'], fetched_at=asset['updated_at'], market_metadata={'market_type':'spot', 'token_mint':asset['mint'], 'pool_address':asset['pool_address']})
        dataframes[timeframe] = df
    output = []
    for timeframe in ('1h', '4h'):
        risk = RiskSettings(account_size=settings.default_account_size, risk_per_trade_pct=settings.default_risk_per_trade, min_rr=settings.default_min_rr, max_open_trades=settings.default_max_open_trades, preferred_timeframe=timeframe)
        htfs = [dataframes['4h'], dataframes['1d']] if timeframe == '1h' else [dataframes['1d']]
        result = analyze_dataframe(asset['mint'], timeframe, 'coingecko', dataframes[timeframe], risk, htfs)
        opportunities = []
        for idea in result.trade_ideas:
            evaluate_strategy_decision(idea)
            if str(idea.direction).lower() != 'long' or idea.strategy_decision != 'TRADE' or idea.entry_status != 'READY':
                continue
            opportunities.append(idea.model_dump(mode='json'))
        output.append({'timeframe':timeframe, 'direction':result.higher_timeframe_bias, 'market_regime':result.market_condition,
            'reason':result.no_trade_reason, 'opportunities':opportunities})
    return output


class SentinelService:
    def __init__(self, settings=None, store=None):
        self.settings = settings or get_sentinel_settings()
        self.store = store or SentinelStore(self.settings.sentinel_database)
        self.task = None
        self.worker = None
        self.error = None

    async def snapshot(self):
        result = await asyncio.to_thread(self.store.snapshot)
        now = time.time()
        for asset in result['assets']:
            asset['stale'] = now-asset['fetched_at'] > self.settings.sentinel_stale_seconds
            if asset['stale']:
                asset['qualified'] = False
                asset['analysis'] = []
                asset['state'] = 'EXCLUDED'
                asset['qualification_reasons'] = ['Market data is stale; automatic scanning is suspended.']
        result.update(enabled=True, admission_enabled=self.settings.sentinel_admission_enabled, provisional_policy=True,
            refreshing=bool(self.task and not self.task.done()), error=self.error,
            counts=dict(Counter(a['state'] for a in result['assets'])), attribution='Data by CoinGecko API')
        return result

    async def refresh(self):
        lease = await asyncio.to_thread(self.store.acquire, self.settings.sentinel_interval_seconds)
        if not lease:
            return
        client = CoinGeckoClient(self.settings, self.store)
        self.error = None
        try:
            pools, included, pages = await client.discover()
            now = time.time()
            assets = assets_from_pools(pools, included, now)
            metrics_passed, checked = Counter(), 0
            for asset in sorted(assets, key=lambda a:a['volume_24h_usd'] or 0, reverse=True):
                tier, issues = metric_tier(asset, self.settings)
                asset['candidate_tier'] = tier
                recent = await asyncio.to_thread(self.store.previous_observation, asset['pool_address'], now)
                if (recent and now-recent['fetched_at'] <= self.settings.sentinel_stale_seconds
                    and recent['liquidity'] and asset['liquidity_usd'] is not None
                    and asset['liquidity_usd'] < recent['liquidity']*0.5):
                    asset['qualification_reasons'] = ['Critical liquidity deterioration detected.'] + issues
                    continue
                if tier == 'EXCLUDED':
                    asset['qualification_reasons'] = issues
                    continue
                metrics_passed[tier] += 1
                asset['state'] = 'WATCHLIST'
                if tier == 'WATCHLIST':
                    asset['qualification_reasons'] = ['Watchlist assets do not enter automatic technical scans.']
                    continue
                if checked >= self.settings.sentinel_max_candle_assets:
                    asset['qualification_reasons'] = ['Candle qualification is queued within the request budget.']
                    continue
                checked += 1
                try:
                    metadata = await client.token_info(asset['pool_address'])
                    info = next((t.get('attributes', {}) for t in metadata.get('data', []) if t.get('attributes', {}).get('address') == asset['mint']), {})
                    holders = info.get('holders') or {}
                    asset['security'] = {'status':'provider_reported' if info else 'unverified', 'honeypot':info.get('is_honeypot'),
                        'gt_verified':info.get('gt_verified'), 'holder_count':holders.get('count'),
                        'top_10_percentage':number((holders.get('distribution_percentage') or {}).get('top_10')),
                        'holders_updated_at':holders.get('last_updated')}
                    # A provider's unknown string must never coerce to a safe/true classification.
                    if info.get('is_honeypot') is True or info.get('is_honeypot') == 'true':
                        issues.append('Provider reports a honeypot.')
                    for timeframe in ('1h','4h','1d'):
                        payload = await client.candles(asset['pool_address'], asset['mint'], timeframe)
                        if asset['mint'] not in {payload.get('meta', {}).get(side, {}).get('address') for side in ('base','quote')}:
                            issues.append('Candle token identity is unverified.')
                            continue
                        bars, candle_issues = validated_candles(payload, timeframe, now)
                        asset['candles'][timeframe] = bars
                        issues.extend(candle_issues)
                except ProviderUnavailable as exc:
                    issues.append(str(exc))
                previous = await asyncio.to_thread(self.store.previous_observation, asset['pool_address'], now-self.settings.sentinel_liquidity_observation_seconds)
                final_qualification(asset, tier, self.settings, previous, now, issues)
                if asset['qualified']:
                    try:
                        asset['analysis'] = await asyncio.to_thread(analyze_spot, asset, asset['candles'])
                    except Exception:
                        asset.update(qualified=False, state='WATCHLIST', analysis=[], qualification_reasons=['Technical analysis is temporarily unavailable.'])
                        logger.warning('Sentinel strategy evaluation failed; asset removed from automatic scans.')
            result = {'assets':assets, 'updated_at':datetime.now(UTC).isoformat(), 'discovered_pools':len(pools), 'discovered_assets':len(assets),
                'coverage':{'partial':True, 'pages':pages, 'sorts':['liquidity','volume'], 'note':'Bounded discovery sample; not all Solana assets.'},
                'metrics_passed_by_candidate_tier':dict(metrics_passed), 'candle_assets_checked':checked, 'provider_requests':client.requests}
            await asyncio.to_thread(self.store.save, result)
        except ProviderUnavailable as exc:
            self.error = str(exc)
        except Exception:
            self.error = 'Sentinel discovery is temporarily unavailable.'
            logger.warning('Sentinel discovery failed; prior snapshot retained and freshness checks remain active.')
        finally:
            await client.close()
            await asyncio.to_thread(self.store.release, lease)

    def trigger(self):
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self.refresh())

    async def loop(self):
        while True:
            self.trigger()
            # Measure the interval from completion so cooldown cannot skip every
            # other scheduled run when discovery takes longer than a moment.
            await self.task
            await asyncio.sleep(self.settings.sentinel_interval_seconds)


_service = None


def get_sentinel_service():
    global _service
    if _service is None:
        _service = SentinelService()
    return _service


def start_sentinel_worker():
    if not get_sentinel_settings().sentinel_enabled:
        return
    service = get_sentinel_service()
    if service.worker is None or service.worker.done():
        service.worker = asyncio.create_task(service.loop())


async def stop_sentinel_worker():
    if _service:
        tasks = [task for task in (_service.worker, _service.task) if task and not task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
