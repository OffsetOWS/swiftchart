from __future__ import annotations

import re
from typing import Any

from app.forex.config import SUPPORTED_FOREX_PAIRS


ALLOWED_CRYPTO_ASSETS = frozenset({"BTC", "ETH", "HYPE"})
ALLOWED_CRYPTO_LABEL = "BTC, ETH, and HYPE"

# The deterministic message gate covers the liquid crypto symbols users are
# likely to name without a quote currency. Pair-like input (for example,
# FOOUSDT) is detected separately and does not depend on this catalog.
KNOWN_CRYPTO_ASSETS = frozenset(
    {
        *ALLOWED_CRYPTO_ASSETS,
        "AAVE",
        "ADA",
        "ARB",
        "ATOM",
        "AVAX",
        "BCH",
        "BNB",
        "DOGE",
        "DOT",
        "FIL",
        "ICP",
        "INJ",
        "LINK",
        "LTC",
        "NEAR",
        "ONDO",
        "OP",
        "PEPE",
        "RENDER",
        "SEI",
        "SHIB",
        "SOL",
        "SUI",
        "TAO",
        "TON",
        "TRX",
        "UNI",
        "WIF",
        "XRP",
    }
)
AMBIGUOUS_CRYPTO_TICKERS = frozenset({"DOT", "FIL", "INJ", "LINK", "NEAR", "OP", "RENDER", "TON"})
CRYPTO_NAME_ALIASES = {
    "bitcoin": "BTC",
    "ethereum": "ETH",
    "hyperliquid": "HYPE",
    "solana": "SOL",
    "dogecoin": "DOGE",
    "cardano": "ADA",
    "avalanche": "AVAX",
    "chainlink": "LINK",
    "polkadot": "DOT",
    "litecoin": "LTC",
    "ripple": "XRP",
}
_QUOTED_CRYPTO_PATTERN = re.compile(
    r"(?<![A-Z0-9])([A-Z0-9]{2,15})(?:\s*[-/]\s*)?(USDT|USDC|USD|PERP)(?![A-Z0-9])",
    re.IGNORECASE,
)
_DOLLAR_TICKER_PATTERN = re.compile(r"(?<![A-Z0-9])\$([A-Z][A-Z0-9]{1,14})(?![A-Z0-9])", re.IGNORECASE)
_MARKET_REQUEST_PATTERN = re.compile(
    r"\b(analy[sz]e|analysis|scan|signal|setup|chart|price|market|trade|trading|technical|"
    r"crypto|coin|token|news|outlook|forecast|about|buy|sell|long|short)\b",
    re.IGNORECASE,
)


class UnsupportedMarket(ValueError):
    """Raised before an out-of-scope market can reach an agent tool."""


def normalize_crypto_asset(value: Any) -> str:
    normalized = "".join(character for character in str(value or "").upper() if character.isalnum())
    for suffix in ("USDT", "USDC", "PERP", "USD"):
        if normalized.endswith(suffix) and len(normalized) > len(suffix):
            return normalized[: -len(suffix)]
    return normalized


def unsupported_market_response(asset: str) -> str:
    return (
        f"{asset} is not supported by the trading agent yet. Forex is the primary market; "
        f"crypto analysis is currently limited to {ALLOWED_CRYPTO_LABEL}."
    )


def ensure_supported_crypto(value: Any) -> str:
    asset = normalize_crypto_asset(value)
    if asset not in ALLOWED_CRYPTO_ASSETS:
        raise UnsupportedMarket(unsupported_market_response(asset or "That crypto asset"))
    return asset


def record_symbol(record: Any) -> str:
    if isinstance(record, dict):
        return str(record.get("symbol") or "")
    return str(getattr(record, "symbol", "") or "")


def is_allowed_crypto_record(record: Any) -> bool:
    return normalize_crypto_asset(record_symbol(record)) in ALLOWED_CRYPTO_ASSETS


def unsupported_crypto_asset_from_message(message: str) -> str | None:
    """Return an explicitly requested unsupported crypto asset, if one is present."""
    text = str(message or "")
    upper = text.upper()

    for match in _QUOTED_CRYPTO_PATTERN.finditer(upper):
        combined = f"{match.group(1)}{match.group(2)}"
        if combined in SUPPORTED_FOREX_PAIRS:
            continue
        asset = normalize_crypto_asset(combined)
        if asset not in ALLOWED_CRYPTO_ASSETS:
            return asset

    for match in _DOLLAR_TICKER_PATTERN.finditer(upper):
        asset = normalize_crypto_asset(match.group(1))
        if asset in KNOWN_CRYPTO_ASSETS and asset not in ALLOWED_CRYPTO_ASSETS:
            return asset

    if _MARKET_REQUEST_PATTERN.search(text):
        tokens = set(re.findall(r"\b[A-Z][A-Z0-9]{1,14}\b", upper))
        for asset in sorted(KNOWN_CRYPTO_ASSETS - ALLOWED_CRYPTO_ASSETS):
            if asset in tokens:
                if (
                    asset in AMBIGUOUS_CRYPTO_TICKERS
                    and not re.search(rf"\b{re.escape(asset)}\b", text)
                    and not re.search(r"\b(crypto|coin|token)\b", text, re.IGNORECASE)
                ):
                    continue
                return asset

    lower = text.lower()
    for name, asset in CRYPTO_NAME_ALIASES.items():
        if re.search(rf"\b{re.escape(name)}\b", lower) and asset not in ALLOWED_CRYPTO_ASSETS:
            return asset
    return None
