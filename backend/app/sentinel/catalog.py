"""Mint-verified catalog market normalization; qualification thresholds live elsewhere."""
from datetime import UTC, datetime
from app.sentinel.qualification import ADDRESS, assets_from_pools, number


def market_research(token, pools, mint, primary, now):
    """Additional provider facts only. Never feeds qualification or selects a pool."""
    periods = ('m5', 'm15', 'm30', 'h1', 'h6', 'h24')
    def mapping(value):
        return value if isinstance(value, dict) else {}
    markets = []
    for pool in pools:
        attrs, relations = pool.get('attributes', {}), pool.get('relationships', {})
        address = attrs.get('address')
        if not isinstance(address, str) or not ADDRESS.fullmatch(address):
            continue
        side = next((s for s in ('base', 'quote') if relations.get(f'{s}_token', {}).get('data', {}).get('id') == f'solana_{mint}'), None)
        if side is None:
            continue
        changes = mapping(attrs.get('price_change_percentage')) if side == 'base' else {}
        volume, activity = mapping(attrs.get('volume_usd')), mapping(attrs.get('transactions'))
        # Price changes may be negative; the qualification number helper rejects them.
        def change(value):
            try:
                import math
                return float(value) if not isinstance(value, bool) and math.isfinite(float(value)) else None
            except (ValueError, TypeError):
                return None
        markets.append({'address':address, 'name':attrs.get('name'), 'token_side':side,
            'dex':relations.get('dex', {}).get('data', {}).get('id'),
            'liquidity_usd':number(attrs.get('reserve_in_usd')), 'created_at':attrs.get('pool_created_at'),
            'volume_usd':{p:number(volume.get(p)) for p in periods},
            'price_change_percentage':{p:change(changes.get(p)) for p in periods},
            'transactions':{p:{key:number(mapping(activity.get(p)).get(key))
                for key in ('buys','sells','buyers','sellers','unique_traders')} for p in periods}})
    return {'source':'CoinGecko Onchain', 'updated_at':datetime.fromtimestamp(now, UTC).isoformat(),
        'primary_pool':primary, 'pools':markets,
        'token_volume_usd':{p:number(mapping(token.get('volume_usd')).get(p)) for p in periods},
        'token_total_reserve_usd':number(token.get('total_reserve_in_usd'))}


def catalog_asset(entry, now):
    return dict(entry) | {
        'pool_address':None, 'network':'solana', 'market_type':'spot',
        'qualified':False, 'state':'EXCLUDED', 'discovery_status':'unavailable',
        'qualification_reasons':['Onchain market data is unavailable for this asset.'],
        'price_usd':None, 'price_change_24h':None, 'liquidity_usd':None,
        'volume_24h_usd':None, 'market_cap_usd':None, 'fdv_usd':None,
        'pool_age_days':None, 'transactions_24h':None, 'pool_prices':[],
        'candles':{}, 'analysis':[], 'security':{'status':'unverified'},
        'updated_at':datetime.fromtimestamp(now, UTC).isoformat(), 'fetched_at':now,
    }


def catalog_market_assets(entries, tokens, included, now):
    by_mint = {token['attributes']['address']:token for token in tokens}
    output = []
    for entry in entries:
        mint = entry['mint']
        token = by_mint.get(mint)
        candidates, verified_pools = [], []
        if token:
            attrs = token.get('attributes', {})
            for reference in token.get('relationships', {}).get('top_pools', {}).get('data', []):
                pool = included.get(reference.get('id'), {})
                pool_attrs = pool.get('attributes', {})
                address = pool_attrs.get('address')
                if not isinstance(address, str) or not ADDRESS.fullmatch(address) or pool.get('id') != f'solana_{address}':
                    continue
                relationships = pool.get('relationships', {})
                side = next((side for side in ('base', 'quote')
                    if relationships.get(f'{side}_token', {}).get('data', {}).get('id') == f'solana_{mint}'), None)
                if side is None:
                    continue
                verified_pools.append(pool)
                # The pool's capitalization, FDV and change refer to its base.
                # Always use the requested token's verified cap/FDV. For quote
                # tokens, an absent USD daily change stays unknown.
                normalized = dict(pool_attrs) | {
                    'market_cap_usd':attrs.get('market_cap_usd'), 'fdv_usd':attrs.get('fdv_usd'),
                    'base_token_price_usd':pool_attrs.get(f'{side}_token_price_usd'),
                    'price_change_percentage':pool_attrs.get('price_change_percentage', {}) if side == 'base' else {},
                }
                synthetic_pool = {'attributes':normalized, 'relationships':{'base_token':{'data':{'id':f'solana_{mint}'}}}}
                candidates.append(synthetic_pool)
            markets = assets_from_pools(candidates, {f'solana_{mint}':token}, now)
        else:
            attrs, markets = {}, []
        current = markets[0] if markets else catalog_asset(entry, now)
        current.update(entry)
        current['logo_url'] = attrs.get('image_url')
        current['discovery_status'] = 'available' if markets else 'unavailable'
        current['market_research'] = market_research(attrs, verified_pools, mint, current['pool_address'], now)
        output.append(current)
    return output
