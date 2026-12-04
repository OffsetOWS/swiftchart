import asyncio
from datetime import UTC, datetime, timedelta

import pandas as pd

from app.services import scanner
from app.strategy.bounce_market_filter import build_btc_market_context


NOW = datetime(2026, 12, 5, tzinfo=UTC)


def frame(timeframe):
    step = timedelta(hours=4) if timeframe == "4h" else timedelta(days=1)
    values = [100 + index * .3 for index in range(220)]
    return pd.DataFrame({
        "timestamp": [NOW - step * (220 - index) for index in range(220)],
        "open": values, "high": [v + 1 for v in values],
        "low": [v - 1 for v in values], "close": values,
        "volume": [1000] * 220, "complete": [True] * 220,
    })


def test_home_context_is_independent_of_candidate_selection_and_keeps_strategy_gate(monkeypatch):
    frames = {("BTCUSDT", tf): frame(tf) for tf in ("4h", "1d")}

    async def candles(exchange, symbol, timeframe, limit, stats):
        return frames[(symbol, timeframe)]

    original = scanner.home_context_from_frames
    monkeypatch.setattr(scanner, "_scan_candles", candles)
    monkeypatch.setattr(scanner, "home_context_from_frames", lambda values: original(values, as_of=NOW))
    monkeypatch.setattr(scanner, "_home_context_cache", {})
    result = asyncio.run(scanner._bounce_market_context("all", "F1", scanner.ScanFetchStats()))
    assert result == build_btc_market_context(frames[("BTCUSDT", "4h")], frames[("BTCUSDT", "1d")])
    assert scanner._home_context_cache["hyperliquid"]["available"] is True
    assert scanner._home_context_cache["hyperliquid"]["source"] == "BTCUSDT"
    assert scanner._scan_context([], "4h")[2] is None


def test_missing_or_stale_btc_data_never_invents_a_neutral_read():
    assert scanner.home_context_from_frames({}, as_of=NOW)["score"] is None
    assert scanner.home_context_from_frames({("BTCUSDT", "4h"): frame("4h")}, as_of=NOW + timedelta(days=2))["available"] is False


def test_presentation_failure_cannot_break_the_strategy_gate(monkeypatch):
    frames = {("BTCUSDT", tf): frame(tf) for tf in ("4h", "1d")}

    async def candles(exchange, symbol, timeframe, limit, stats):
        return frames[(symbol, timeframe)]

    def unavailable(values):
        raise ValueError("presentation unavailable")

    monkeypatch.setattr(scanner, "_scan_candles", candles)
    monkeypatch.setattr(scanner, "home_context_from_frames", unavailable)
    monkeypatch.setattr(scanner, "_home_context_cache", {})
    result = asyncio.run(scanner._bounce_market_context("all", "F1", scanner.ScanFetchStats()))
    assert result == build_btc_market_context(frames[("BTCUSDT", "4h")], frames[("BTCUSDT", "1d")])
    assert scanner._home_context_cache["hyperliquid"]["available"] is False
