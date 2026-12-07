"""Conservative provisional policy. Missing cap is never replaced by FDV."""
from datetime import UTC, datetime
import math
import re

ADDRESS = re.compile(r'^[1-9A-HJ-NP-Za-km-z]{32,44}$')
STEPS = {'1h':3600, '4h':14400, '1d':86400}


def number(value):
    if value is None or isinstance(value, bool) or value == '':
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError):
        return None


def timestamp(value):
    try:
        date = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return date.timestamp() if date.tzinfo else None
    except (ValueError, TypeError, AttributeError):
        return None


def assets_from_pools(pools, included, now):
    grouped = {}
    for pool in pools:
        attrs = pool.get('attributes', {})
        base_id = pool.get('relationships', {}).get('base_token', {}).get('data', {}).get('id')
        token = included.get(base_id, {}).get('attributes', {})
        mint, address = token.get('address', ''), attrs.get('address', '')
        if not ADDRESS.fullmatch(mint) or not ADDRESS.fullmatch(address):
            continue
        created = timestamp(attrs.get('pool_created_at'))
        buys = number(attrs.get('transactions', {}).get('h24', {}).get('buys'))
        sells = number(attrs.get('transactions', {}).get('h24', {}).get('sells'))
        asset = {
            'mint':mint, 'pool_address':address, 'symbol':token.get('symbol') or mint[:6], 'name':token.get('name') or mint,
            'market_cap_usd':number(attrs.get('market_cap_usd')), 'fdv_usd':number(attrs.get('fdv_usd')),
            'liquidity_usd':number(attrs.get('reserve_in_usd')), 'volume_24h_usd':number(attrs.get('volume_usd', {}).get('h24')),
            'price_usd':number(attrs.get('base_token_price_usd')), 'price_change_24h':attrs.get('price_change_percentage', {}).get('h24'),
            'transactions_24h':buys+sells if buys is not None and sells is not None else None,
            'pool_age_days':(now-created)/86400 if created is not None and created <= now else None,
            'pool_created_at':attrs.get('pool_created_at'), 'updated_at':datetime.fromtimestamp(now, UTC).isoformat(),
            'fetched_at':now, 'network':'solana', 'market_type':'spot', 'qualified':False, 'state':'EXCLUDED',
            'qualification_reasons':[], 'candles':{}, 'analysis':[], 'security':{'status':'unverified'},
        }
        grouped.setdefault(mint, []).append(asset)
    output = []
    for candidates in grouped.values():
        candidates.sort(key=lambda a:a['liquidity_usd'] or 0, reverse=True)
        primary = candidates[0]
        primary['pool_prices'] = [{'pool_address':a['pool_address'], 'price':a['price_usd'], 'liquidity':a['liquidity_usd']} for a in candidates]
        output.append(primary)
    return output


def meets_volume_floor(asset, minimum):
    volume = number(asset.get('volume_24h_usd'))
    return volume is not None and volume >= minimum


def volume_floor_reason(settings):
    return f'24-hour volume is below the ${settings.sentinel_min_volume_usd:,.0f} minimum or unavailable.'


def metric_tier(asset, settings):
    if not meets_volume_floor(asset, settings.sentinel_min_volume_usd):
        return 'EXCLUDED', [volume_floor_reason(settings)]
    fields = ('market_cap_usd', 'liquidity_usd', 'volume_24h_usd', 'pool_age_days', 'transactions_24h', 'price_usd')
    missing = [key for key in fields if asset.get(key) is None or (key != 'pool_age_days' and asset.get(key) <= 0)]
    if missing:
        labels = {'market_cap_usd':'market capitalization', 'liquidity_usd':'pool liquidity', 'volume_24h_usd':'24-hour volume',
            'pool_age_days':'pool creation timestamp', 'transactions_24h':'24-hour transaction activity', 'price_usd':'token price'}
        return 'EXCLUDED', [f'Missing or invalid {labels[key]}.' for key in missing]
    for state in ('ESTABLISHED', 'EMERGING', 'WATCHLIST'):
        policy = getattr(settings, f'sentinel_{state.lower()}')
        if all(asset[key] >= threshold for key, threshold in (
            ('market_cap_usd', policy.market_cap), ('liquidity_usd', policy.liquidity),
            ('volume_24h_usd', policy.volume), ('pool_age_days', policy.age_days),
        )):
            return state, []
    return 'EXCLUDED', ['Below provisional watchlist market cap, liquidity, volume or pool age requirements.']


def validated_candles(payload, timeframe, now):
    rows = payload.get('data', {}).get('attributes', {}).get('ohlcv_list', [])
    if not isinstance(rows, list):
        return [], ['Invalid candle response.']
    step, bars, seen = STEPS[timeframe], [], set()
    for row in rows:
        if not isinstance(row, list) or len(row) != 6:
            return [], ['Malformed candle data.']
        values = [number(v) for v in row]
        if any(v is None for v in values):
            return [], ['Missing or invalid candle values.']
        ts, op, hi, lo, close, volume = values
        if ts != int(ts) or int(ts) % step or min(op,hi,lo,close) <= 0 or hi < max(op,close,lo) or lo > min(op,close,hi):
            return [], ['Invalid candle timestamp or price range.']
        if ts in seen:
            return [], ['Duplicate candle timestamps.']
        seen.add(ts)
        if ts+step > now:
            continue  # Never analyze the forming candle.
        bars.append({'timestamp':datetime.fromtimestamp(ts, UTC).isoformat(), 'open':op, 'high':hi, 'low':lo, 'close':close, 'volume':volume})
    bars.sort(key=lambda b:b['timestamp'])
    required = 220 if timeframe == '1d' else 260
    issues = []
    if len(bars) < required:
        issues.append(f'{timeframe.upper()} needs {required} complete candles; received {len(bars)}.')
    times = [timestamp(b['timestamp']) for b in bars]
    if any(b-a != step for a,b in zip(times,times[1:])):
        issues.append(f'{timeframe.upper()} candles have gaps.')
    if not times or now-(times[-1]+step) > step:
        issues.append(f'{timeframe.upper()} candles are stale or unavailable.')
    if bars and any(b['volume'] <= 0 for b in bars[-20:]):
        issues.append(f'{timeframe.upper()} recent candles lack sustained trading activity.')
    return bars[-required:], issues


def final_qualification(asset, tier, settings, previous, now, issues):
    if not meets_volume_floor(asset, settings.sentinel_min_volume_usd):
        asset.update(qualified=False, shadow_qualified=False, shadow_tier=None, state='EXCLUDED',
            analysis=[], shadow_analysis=[], qualification_reasons=[volume_floor_reason(settings)])
        return asset
    reasons = list(issues)
    significant = [p for p in asset['pool_prices'] if (p['liquidity'] or 0) >= settings.sentinel_watchlist.liquidity]
    price = asset['price_usd']
    if price and any(p['price'] is None or p['price'] <= 0 or abs(p['price']/price-1) > settings.sentinel_max_price_divergence for p in significant):
        reasons.append('Price consistency across discovered liquid pools failed.')
    policy = getattr(settings, f'sentinel_{tier.lower()}')
    if previous is None:
        reasons.append('Awaiting sustained liquidity and volume observations.')
    elif now-previous['fetched_at'] > settings.sentinel_stale_seconds:
        reasons.append('Previous liquidity and volume observations are stale.')
    elif previous['liquidity'] is None or previous['volume'] is None:
        reasons.append('Previous liquidity or volume observation is unavailable.')
    elif asset['liquidity_usd'] < previous['liquidity'] * 0.5:
        reasons.append('Critical liquidity deterioration detected.')
    elif previous['liquidity'] < policy.liquidity or previous['volume'] < max(settings.sentinel_min_volume_usd, policy.volume):
        reasons.append('Liquidity or volume has not remained above admission thresholds.')
    shadow_qualified = not reasons and tier in ('ESTABLISHED', 'EMERGING')
    asset['shadow_qualified'] = shadow_qualified
    asset['shadow_tier'] = tier if shadow_qualified else None
    if not settings.sentinel_admission_enabled:
        reasons.append('Automatic admission is pending qualification review.')
    asset['qualified'] = shadow_qualified and settings.sentinel_admission_enabled
    asset['state'] = tier if asset['qualified'] else 'WATCHLIST'
    if any('Critical liquidity' in reason or 'Price consistency' in reason or 'honeypot' in reason for reason in reasons):
        asset['state'] = 'EXCLUDED'
        asset['shadow_qualified'] = False
        asset['shadow_tier'] = None
    asset['qualification_reasons'] = reasons or ['All mandatory Sentinel checks passed.']
    return asset
