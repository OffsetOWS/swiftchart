"""Sentinel universe exclusions by verified identity, never by price or ticker."""
import re

from app.sentinel.stablecoin_registry import USD_STABLECOIN_IDS, USD_STABLECOIN_MINTS

CACHE_KEY = 'sentinel:usd-stablecoin-identities:v1'
CATEGORIES = ('usd-stablecoin', 'stablecoins', 'yield-bearing-stablecoins')


def classified_usd_ids(rows, category):
    # USD category is authoritative. USD/DAI/Frax names are considered only
    # inside the provider's stablecoin categories, never against arbitrary assets.
    return {row['id'] for row in rows if category == 'usd-stablecoin' or re.search(
        r'usd|dai|frax', ' '.join(str(row.get(key,'')) for key in ('id','name','symbol')), re.I)}


def is_usd_stablecoin(asset, extra_ids=()):
    identities = {asset.get('coingecko_id'), *(asset.get('coingecko_ids') or [])}
    return (asset.get('mint') in USD_STABLECOIN_MINTS
        or not identities.isdisjoint(USD_STABLECOIN_IDS)
        or not identities.isdisjoint(extra_ids))
