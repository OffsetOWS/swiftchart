from __future__ import annotations

import asyncio
import logging
from time import monotonic
from typing import Any
from contextlib import nullcontext

import pandas as pd

from app.exchanges import hl_budget
from app.exchanges.base import HistoricalDataUnavailable, MarketDataUnavailable
from app.exchanges.factory import get_exchange
from app.exchanges.variational import variational_candles_configured
from app.services.candle_provenance import prepare_candle_provenance

logger = logging.getLogger(__name__)

_candle_cache: dict[tuple[str, str, str, int], tuple[float, pd.DataFrame]] = {}
_market_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_locks: dict[str, asyncio.Lock] = {}
_candle_semaphores: dict[str, asyncio.Semaphore] = {}


def _lock(name: str) -> asyncio.Lock:
    if name not in _locks:
        _locks[name] = asyncio.Lock()
    return _locks[name]


def _candle_semaphore(exchange: str) -> asyncio.Semaphore:
    normalized = exchange.lower()
    if normalized not in _candle_semaphores:
        _candle_semaphores[normalized] = asyncio.Semaphore(8)
    return _candle_semaphores[normalized]


def candle_ttl(timeframe: str) -> int:
    normalized = timeframe.lower()
    if normalized in {"30m", "1h"}:
        return 45
    if normalized in {"2h", "4h"}:
        return 90
    return 240


async def _with_retries(coro_factory, *, attempts: int = 3, base_delay: float = 0.35):
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            return await coro_factory()
        except Exception as exc:
            last_error = exc
            if attempt < attempts - 1:
                await asyncio.sleep(base_delay * (attempt + 1))
    raise last_error  # type: ignore[misc]


async def _fetch_candles_with_retries(exchange: str, symbol: str, timeframe: str, limit: int) -> pd.DataFrame:
    if exchange == "variational" and not variational_candles_configured():
        raise MarketDataUnavailable("Variational candle API is not configured (missing VARIATIONAL_API_KEY).")
    shared = exchange in {"hyperliquid", "all"}
    attempts = 1 if shared else 3
    base_delay = 0.35
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            async with nullcontext() if shared else _candle_semaphore(exchange):
                from datetime import UTC, datetime
                from app.services.tracking_rules import timeframe_duration
                requested_at = datetime.now(UTC)
                df = await get_exchange(exchange).get_candles(symbol, timeframe, limit)
                snapshot = df.attrs.get("source_snapshot") or {}
                end = snapshot.get("request", {}).get("req", {}).get("endTime")
                if shared and end is not None:
                    requested_at = datetime.fromtimestamp(end / 1000, UTC)
                step = timeframe_duration(timeframe)
                df = prepare_candle_provenance(df).copy()
                df["complete"] = [(value.to_pydatetime() if hasattr(value, "to_pydatetime") else value) + step <= requested_at for value in df["timestamp"]]
                df.attrs.update(requested_at=requested_at.isoformat(), fetched_at=datetime.now(UTC).isoformat(), timeframe=timeframe)
                return df
        except HistoricalDataUnavailable:
            raise
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Candle fetch failed symbol=%s timeframe=%s exchange=%s attempt=%s/%s error=%s",
                symbol,
                timeframe,
                exchange,
                attempt,
                attempts,
                exc,
            )
            if attempt < attempts:
                await asyncio.sleep(base_delay * (2 ** (attempt - 1)))
    raise last_error  # type: ignore[misc]


async def get_markets_cached(exchange: str) -> list[dict]:
    normalized = exchange.lower()
    now = monotonic()
    cached = _market_cache.get(normalized)
    if cached and now - cached[0] < 1200:
        return cached[1]

    async with _lock(f"markets:{normalized}"):
        cached = _market_cache.get(normalized)
        now = monotonic()
        if cached and now - cached[0] < 1200:
            return cached[1]

        markets = await _with_retries(lambda: get_exchange(normalized).get_markets(),
                                      attempts=1 if normalized in {"hyperliquid", "all"} else 3)
        normalized_markets = []
        for market in markets:
            exchange_symbol = str(market.get("symbol", ""))
            normalized_markets.append(
                {
                    **market,
                    "symbol": exchange_symbol.upper(),
                    "exchange_symbol": exchange_symbol,
                    "exchange": normalized,
                    "active": market.get("active", True),
                    "volume": market.get("volume"),
                    "perpVolume24h": market.get("perpVolume24h", market.get("perp_volume_24h", market.get("volume_24h", market.get("volume")))),
                }
            )
        _market_cache[normalized] = (monotonic(), normalized_markets)
        logger.info("Cached %s markets for %s", len(normalized_markets), normalized)
        return normalized_markets


async def get_candles_cached(exchange: str, symbol: str, timeframe: str, limit: int = 300) -> pd.DataFrame:
    normalized_exchange = exchange.lower()
    normalized_symbol = symbol.upper()
    normalized_timeframe = timeframe.lower()
    key = (normalized_exchange, normalized_symbol, normalized_timeframe, int(limit))
    now = monotonic()
    cached = _candle_cache.get(key)
    if cached and now - cached[0] < candle_ttl(normalized_timeframe):
        return prepare_candle_provenance(cached[1]).copy()

    # Share failures as well as successes, without caching failures or stale frames.
    loop = asyncio.get_running_loop()
    if not hasattr(loop, "_swiftchart_candles"):
        loop._swiftchart_candles = {}
    pending = loop._swiftchart_candles

    async def load(demand):
        token = hl_budget.shared_demand.set(demand)
        try:
            # Cache keys are canonical. Hyperliquid coin identifiers are case-sensitive.
            wire_symbol = normalized_symbol
            if normalized_exchange in {"hyperliquid", "all"}:
                wire_symbol = symbol if not symbol.islower() else normalized_symbol
                catalog = _market_cache.get("hyperliquid")
                if catalog and monotonic() - catalog[0] < 1200:
                    wire_symbol = next((m["exchange_symbol"] for m in catalog[1]
                                        if m["symbol"] == normalized_symbol), symbol)
            frame = await _fetch_candles_with_retries(normalized_exchange, wire_symbol,
                                                       normalized_timeframe, int(limit))
            _candle_cache[key] = (monotonic(), prepare_candle_provenance(frame).copy())
            return frame
        finally:
            hl_budget.shared_demand.reset(token)
            if pending.get(key) is demand:
                pending.pop(key, None)

    if key not in pending:
        demand = pending[key] = {"interactive": 0, "users": 0}
        demand["task"] = asyncio.create_task(load(demand))
    demand = pending[key]
    demand["users"] += 1
    demand["interactive"] += int(hl_budget.interactive.get())
    try:
        return (await asyncio.shield(demand["task"])).copy()
    finally:
        demand["users"] -= 1
        demand["interactive"] -= int(hl_budget.interactive.get())
        if not demand["users"] and not demand["task"].done():
            pending.pop(key, None)
            demand["task"].cancel()


def _strip_usdt(symbol: str) -> str:
    raw = str(symbol or "").strip()
    return raw[:-4] if raw.upper().endswith("USDT") else raw


def resolve_hyperliquid_coin_from_cache(symbol: str) -> tuple[str, bool]:
    """Return (hyperliquid_coin, matched_from_live_catalog) using the cached Hyperliquid universe."""
    raw = str(symbol or "").strip()
    normalized = raw.upper()
    if not normalized.endswith("USDT"):
        normalized_pair = f"{normalized}USDT"
    else:
        normalized_pair = normalized
    catalog = _market_cache.get("hyperliquid")
    if catalog and monotonic() - catalog[0] < 1200:
        for market in catalog[1]:
            if market.get("symbol") == normalized_pair:
                base = market.get("base_asset")
                if base:
                    return str(base), True
                ex_sym = str(market.get("exchange_symbol") or "")
                if ex_sym:
                    return _strip_usdt(ex_sym), True
    return _strip_usdt(raw), False


async def resolve_hyperliquid_coin(symbol: str, *, refresh: bool = False) -> str:
    """Resolve the case-sensitive Hyperliquid coin identifier (e.g. KSHIBUSDT -> kSHIB)."""
    coin, matched = resolve_hyperliquid_coin_from_cache(symbol)
    if matched and not refresh:
        return coin
    try:
        await get_markets_cached("hyperliquid")
    except Exception:
        return coin
    resolved, _ = resolve_hyperliquid_coin_from_cache(symbol)
    return resolved
