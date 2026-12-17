"""Deterministic, fail-closed metadata and mint-address classification for Sentinel.

Preserves all assets internally in sentinel.db while separating verified emerging
Solana-native projects and memecoins from tokenized equities/ETFs, stablecoins,
wrapped/bridged assets, liquid staking derivatives, and unclassified/unknown
assets in the primary feed.
"""
from __future__ import annotations

import re

from app.sentinel.qualification import ADDRESS
from app.sentinel.stablecoins import is_usd_stablecoin

WRAPPED_SOL_MINT = 'So11111111111111111111111111111111111111112'

# Verified Solana mint registries for non-emerging asset classes
NON_USD_STABLECOIN_MINTS = frozenset({
    'HzwqbKZw8HxMN6bF2yFZNrht3c2iXXzpKcFu7uBEDKtr',  # EURC
    '2u1tszSeqZ3qBWF3uNGPFc8TzMk2tdiwknnRMWGWjGWH',  # USDG
    '2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo',  # PYUSD
    'USDSwr9ApdHk5bvJKMjzff41FfuX8bSxdKcR81vTwcA',   # USDS
    'A1KLoBrKBde8Ty9qtNQUtq3C2ortoC3u7twggz7sEto6',  # USDY
})

LST_MINTS = frozenset({
    'J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn',  # JitoSOL
    'mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So',   # mSOL
    'BNso1VUJnh4zcfpZa6986Ea66P6TCp59hvtNJ8b1X85',   # BNSOL
    'jupSoLaHXQiZZTSfEWMTRRgpnyFm8f6sZdosWBjx93v',   # JupSOL
    'bSo13r4TkiE4KumL71LsHTPpL2euBYLFx6h9HP3piy1',   # bSOL
    '5oVNBeEEQvYi1cX3ir8Dx5n1P7pdxydbGF2X4TxVusJm',  # INF
    '7dHbWXmci3dT8UFYWYZweBLXgycu7Y3iL6trKn1Y7ARj',  # stSOL
    '27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4',  # JLP
})

WRAPPED_BRIDGED_MINTS = frozenset({
    WRAPPED_SOL_MINT,
    'cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij',  # cbBTC
    '3NZ9JMVBmGAqocybic2c7LQCJScmgsAZ6vQqTDzcqmJh',  # WBTC (Portal)
    '7vfCXTUXx5WJV5JADk17DUJ4ksgau7utNKj4b963voxs',  # WETH (Portal)
    '6DNSN2BJsaPFdFFc1zP37kkeNe4Usc1Sqkzr9C9vPWcU',   # tBTC
    'zBTCug3er3tLyffELcvDNrKkCymbPWysGcWihESYfLg',   # zBTC
    '98sMhvDwXj1RQi5c5Mndm3vPe9cBqPrbLaufMXFNMh5g',  # Wormhole Bridged HYPE
})

NON_USD_STABLECOIN_SYMBOLS = frozenset({
    'EURC', 'EURS', 'EURT', 'AGEUR', 'EURA', 'PAXG', 'XAUT', 'KAU', 'KAG',
    'SUSDAI', 'USDAI', 'USDY', 'USDS', 'USDE', 'SUSDE', 'PYUSD', 'FDUSD',
    'DAI', 'TUSD', 'USDP', 'GUSD', 'LUSD', 'FRAX', 'CRVUSD', 'GHO', 'RLUSD',
    'GYEN', 'XSGD', 'CADC', 'BRZ', 'TRYB', 'ZARP', 'AUSD', 'USX',
})

NON_USD_STABLECOIN_IDS = frozenset({
    'euro-coin', 'eurc', 'pax-gold', 'tether-gold', 'staked-usdai', 'usdai',
    'ondo-us-dollar-yield', 'paypal-usd', 'usds', 'ethena-usde', 'ethena-staked-usde',
    'first-digital-usd', 'dai', 'stasis-eurs', 'tether-eurt', 'ageur',
})

TOKENIZED_EQUITY_PHRASES = (
    'xstock',
    'backpack securities',
    'prestocks',
    'prestock',
    'tokenized reinsurance',
    'tokenized stock',
    'tokenized equity',
    'tokenized etf',
    'tokenized treasury',
    'tokenized bond',
    'ondo tokenized',
    'backed finance',
    'dinari ',
)

TOKENIZED_EQUITY_ID_FRAGMENTS = (
    'xstock',
    'backpack-securities',
    'prestocks',
    'tokenized-reinsurance',
    'tokenized-stock',
    'tokenized-etf',
    'backed-',
    'dinari-',
)

LST_SYMBOLS = frozenset({
    'JITOSOL', 'MSOL', 'BNSOL', 'JUPSOL', 'BSOL', 'INF', 'JSOL', 'DSOL',
    'HSOL', 'STSOL', 'VSOL', 'HUBSOL', 'LAINESOL', 'COMPASSSOL', 'PSOL',
    'EDGE', 'STRONGSOL', 'PICOSOL', 'BONKSOL', 'HELIOSSOL', 'JLP',
    'STETH', 'WSTETH', 'CBETH', 'RETH', 'FRXETH', 'SFRXETH', 'EETH', 'WEETH',
})

LST_PHRASES = (
    'staked sol',
    'liquid staked',
    'liquid staking',
    'perpetuals liquidity',
    'sanctum infinity',
)

LST_ID_FRAGMENTS = (
    'staked-sol',
    'jito-staked-sol',
    'marinade-staked-sol',
    'binance-staked-sol',
    'jupiter-staked-sol',
    'blazestake-staked-sol',
    'sanctum-infinity',
    'jupiter-perpetuals-liquidity',
)

WRAPPED_BRIDGED_SYMBOLS = frozenset({
    'CBBTC', 'WBTC', 'TBTC', 'ZBTC', 'SBTC', 'LBTC', 'SOLVBTC',
    'WETH', 'WSOL', 'WBNB', 'WAVAX', 'WMATIC', 'WPOL', 'WFTM',
})

WRAPPED_BRIDGED_PHRASES = (
    'wrapped ',
    'wormhole bridged',
    'omnibridge bridged',
    'portal bridged',
    'allbridge ',
    'bridged ',
    'coinbase wrapped',
)

WRAPPED_BRIDGED_ID_FRAGMENTS = (
    'wrapped-',
    'coinbase-wrapped',
    'wormhole-bridged',
    'omnibridge-bridged',
    'portal-bridged',
    'bridged-',
    'tbtc',
)

CLASS_LABELS = {
    'solana_emerging': 'Solana Emerging',
    'tokenized_equity': 'Tokenized Equity / RWA',
    'stablecoin': 'Stablecoin / Pegged',
    'wrapped_bridged': 'Wrapped / Bridged',
    'liquid_staking': 'Liquid Staking / LP',
    'unclassified': 'Unclassified',
}

EXCLUSION_REASONS = {
    'tokenized_equity': 'Tokenized equities, ETFs, and RWAs are preserved internally and excluded from the primary emerging-token feed.',
    'stablecoin': 'Stablecoins and fiat/commodity-pegged assets are preserved internally and excluded from the primary emerging-token feed.',
    'wrapped_bridged': 'Wrapped and bridged assets are preserved internally and excluded from the primary emerging-token feed.',
    'liquid_staking': 'Liquid staking derivatives and LP receipts are preserved internally and excluded from the primary emerging-token feed.',
    'unclassified': 'Asset metadata or mint verification is incomplete; preserved internally and excluded from the primary emerging-token feed.',
}


def _tokens_text(asset: dict) -> tuple[str, str, str, list[str]]:
    symbol = str(asset.get('symbol') or '').strip().upper()
    name = str(asset.get('name') or '').strip().casefold()
    mint = str(asset.get('mint') or '').strip()
    ids = []
    if asset.get('coingecko_id'):
        ids.append(str(asset['coingecko_id']).strip().casefold())
    for item in asset.get('coingecko_ids') or ():
        if item:
            ids.append(str(item).strip().casefold())
    return symbol, name, mint, ids


def _has_verified_metadata(symbol: str, name: str, mint: str, ids: list[str]) -> bool:
    """Fail-closed check: unknown/incomplete assets cannot default to solana_emerging."""
    if not ADDRESS.fullmatch(mint):
        return False
    if not ids:
        return False
    if not symbol or not name:
        return False
    if name == mint.casefold() or symbol == mint[:6].upper():
        return False
    return True


def classify_sentinel_asset(asset: dict, usd_stablecoin_ids=()) -> dict:
    """Classify a Sentinel asset using verified mint addresses and reliable metadata."""
    symbol, name, mint, ids = _tokens_text(asset)

    if (
        mint in NON_USD_STABLECOIN_MINTS
        or is_usd_stablecoin(asset, usd_stablecoin_ids)
        or symbol in NON_USD_STABLECOIN_SYMBOLS
        or any(cid in NON_USD_STABLECOIN_IDS for cid in ids)
        or 'stablecoin' in name
    ):
        asset_class = 'stablecoin'
    elif (
        any(phrase in name for phrase in TOKENIZED_EQUITY_PHRASES)
        or any(frag in cid for cid in ids for frag in TOKENIZED_EQUITY_ID_FRAGMENTS)
    ):
        asset_class = 'tokenized_equity'
    elif (
        mint in LST_MINTS
        or symbol in LST_SYMBOLS
        or any(phrase in name for phrase in LST_PHRASES)
        or any(frag in cid for cid in ids for frag in LST_ID_FRAGMENTS)
        or bool(re.search(r'\bstaked\b.*\bsol\b', name))
    ):
        asset_class = 'liquid_staking'
    elif (
        mint in WRAPPED_BRIDGED_MINTS
        or symbol in WRAPPED_BRIDGED_SYMBOLS
        or any(phrase in name for phrase in WRAPPED_BRIDGED_PHRASES)
        or any(frag in cid for cid in ids for frag in WRAPPED_BRIDGED_ID_FRAGMENTS)
    ):
        asset_class = 'wrapped_bridged'
    elif not _has_verified_metadata(symbol, name, mint, ids):
        asset_class = 'unclassified'
    else:
        asset_class = 'solana_emerging'

    eligible = asset_class == 'solana_emerging'
    return {
        'asset_class': asset_class,
        'asset_class_label': CLASS_LABELS[asset_class],
        'primary_feed_eligible': eligible,
        'primary_feed_exclusion_reason': None if eligible else EXCLUSION_REASONS[asset_class],
    }


def annotate_asset_classification(asset: dict, usd_stablecoin_ids=()) -> dict:
    """Attach additive classification metadata to an asset dict in-place."""
    asset.update(classify_sentinel_asset(asset, usd_stablecoin_ids))
    return asset
