from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from app.config import get_settings
from app.forex.config import SUPPORTED_FOREX_PAIRS, enabled_forex_timeframes
from app.forex.market_data import (
    ForexMarketDataService,
    latest_expected_candle_open,
    seconds_until_next_candle_close,
)
from app.forex.providers import ForexDataProvider
from app.forex.storage import list_forex_candles, upsert_forex_candles


class CountingProvider(ForexDataProvider):
    name = "oanda"

    def __init__(self, end: datetime) -> None:
        self.end = end
        self.calls = 0

    async def candles(self, pair, timeframe: str, limit: int = 240) -> pd.DataFrame:
        self.calls += 1
        await asyncio.sleep(0.05)
        spacing = {"15m": 0.25, "1h": 1, "4h": 4, "1d": 24}[timeframe]
        return pd.DataFrame(
            [
                {
                    "timestamp": self.end - timedelta(hours=spacing * index),
                    "open": 1.1,
                    "high": 1.2,
                    "low": 1.0,
                    "close": 1.15,
                    "volume": 100,
                }
                for index in reversed(range(min(limit, 100)))
            ]
        )


class LiveCandleProvider(ForexDataProvider):
    name = "oanda"

    async def candles(
        self, pair, timeframe: str, limit: int = 240, *, include_incomplete: bool = False
    ) -> pd.DataFrame:
        assert include_incomplete is True
        return pd.DataFrame([
            {"timestamp": datetime(2026, 8, 19, 11, tzinfo=UTC), "open": 1.1,
             "high": 1.2, "low": 1.0, "close": 1.15, "volume": 100, "complete": True},
            {"timestamp": datetime(2026, 8, 19, 12, tzinfo=UTC), "open": 1.15,
             "high": 1.21, "low": 1.14, "close": 1.19, "volume": 20, "complete": False},
        ])


@pytest.fixture()
def candle_database(monkeypatch, tmp_path: Path):
    import app.utils.database as database

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'candles.db'}")
    monkeypatch.setenv("FOREX_ENABLED_TIMEFRAMES", "15M,1H,4H,1D")
    get_settings.cache_clear()
    database._INITIALIZED = False
    yield
    get_settings.cache_clear()
    database._INITIALIZED = False


def test_active_timeframes_include_15m(candle_database):
    assert enabled_forex_timeframes() == ("15M", "1H", "4H", "1D")


def test_live_candle_is_separate_from_completed_cache(candle_database):
    service = ForexMarketDataService(LiveCandleProvider())
    live = asyncio.run(service.live_candle(
        SUPPORTED_FOREX_PAIRS["EURUSD"],
        "1H",
        completed_through=datetime(2026, 8, 19, 11, tzinfo=UTC),
    ))

    assert live is not None
    assert live["timestamp"] == datetime(2026, 8, 19, 12, tzinfo=UTC)
    assert live["close"] == 1.19
    assert list_forex_candles("EURUSD", "1H") == []


def test_15m_expected_candle_uses_quarter_hour_boundary(candle_database):
    before_close_delay = datetime(2026, 8, 4, 1, 45, 10, tzinfo=UTC)
    after_close_delay = datetime(2026, 8, 4, 1, 45, 20, tzinfo=UTC)

    assert latest_expected_candle_open("15M", before_close_delay) == datetime(
        2026, 8, 4, 1, 15, tzinfo=UTC
    )
    assert latest_expected_candle_open("15M", after_close_delay) == datetime(
        2026, 8, 4, 1, 30, tzinfo=UTC
    )


def test_15m_scheduler_waits_for_next_completed_candle(candle_database):
    now = datetime(2026, 8, 4, 1, 40, 0, tzinfo=UTC)

    assert seconds_until_next_candle_close("15M", now) == pytest.approx(315.0)


def test_repeated_and_concurrent_reads_use_one_provider_request(candle_database):
    now = datetime(2026, 7, 30, 12, 30, tzinfo=UTC)
    expected = latest_expected_candle_open("1H", now, delay_seconds=15)
    provider = CountingProvider(expected)
    pair = SUPPORTED_FOREX_PAIRS["EURUSD"]

    async def run():
        first, second = await asyncio.gather(
            ForexMarketDataService(provider).completed_candles(
                pair, "1H", limit=60, now=now
            ),
            ForexMarketDataService(provider).completed_candles(
                pair, "1H", limit=60, now=now
            ),
        )
        third = await ForexMarketDataService(provider).completed_candles(
            pair, "1H", limit=60, now=now
        )
        return first, second, third

    frames = asyncio.run(run())
    assert provider.calls == 1
    assert all(not frame.empty for frame in frames)
    stored = list_forex_candles("EURUSD", "1H", limit=500)
    assert len(stored) == len({row["candle_open_at"] for row in stored})


def test_provider_filter_prevents_mixed_alignment_frames(candle_database):
    fetched_at = datetime(2026, 8, 18, 12, tzinfo=UTC).isoformat()
    rows = []
    for provider, opened in (
        ("oanda", datetime(2026, 8, 18, 9, tzinfo=UTC)),
        ("twelvedata", datetime(2026, 8, 18, 11, tzinfo=UTC)),
    ):
        rows.append({
            "provider": provider,
            "instrument": "EUR_USD",
            "symbol": "EURUSD",
            "timeframe": "4H",
            "candle_open_at": opened.isoformat(),
            "candle_close_at": (opened + timedelta(hours=4)).isoformat(),
            "open": 1.1,
            "high": 1.2,
            "low": 1.0,
            "close": 1.15,
            "volume": 100,
            "complete": True,
            "source_timestamp": opened.isoformat(),
            "fetched_at": fetched_at,
        })
    upsert_forex_candles(rows)

    oanda = list_forex_candles("EURUSD", "4H", provider="oanda")
    assert len(oanda) == 1
    assert oanda[0]["provider"] == "oanda"
    assert oanda[0]["candle_open_at"] == "2026-08-18T09:00:00+00:00"


def test_completed_candles_serve_only_fresh_primary_provider_rows(candle_database):
    now = datetime(2026, 8, 18, 14, 30, tzinfo=UTC)
    expected = latest_expected_candle_open("4H", now)
    fetched_at = now.isoformat()
    rows = []
    for provider, opened in (
        ("oanda", expected - timedelta(hours=4)),
        ("oanda", expected),
        ("twelvedata", expected + timedelta(hours=2)),
    ):
        rows.append({
            "provider": provider,
            "instrument": "EUR_USD",
            "symbol": "EURUSD",
            "timeframe": "4H",
            "candle_open_at": opened.isoformat(),
            "candle_close_at": (opened + timedelta(hours=4)).isoformat(),
            "open": 1.1,
            "high": 1.2,
            "low": 1.0,
            "close": 1.15,
            "volume": 100,
            "complete": True,
            "source_timestamp": opened.isoformat(),
            "fetched_at": fetched_at,
        })
    upsert_forex_candles(rows)
    provider = CountingProvider(expected)

    frame = asyncio.run(
        ForexMarketDataService(provider).completed_candles(
            SUPPORTED_FOREX_PAIRS["EURUSD"], "4H", limit=20, now=now
        )
    )

    assert provider.calls == 0
    assert frame["timestamp"].tolist() == [
        pd.Timestamp(expected - timedelta(hours=4)),
        pd.Timestamp(expected),
    ]
