import asyncio

import pandas as pd
import pytest

from app.forex.currency_strength import (
    CURRENCIES,
    CURRENCY_STRENGTH_PAIRS,
    PAIR_CODES,
    _change_over_horizon,
    _fetch_pair_change,
    calculate_currency_strength,
)


def complete_pair_changes(strengths: dict[str, float]) -> dict[str, float]:
    return {
        pair: strengths[pair[:3]] - strengths[pair[3:]]
        for pair in PAIR_CODES
    }


def test_currency_strength_ranks_complete_major_cross_universe():
    desired = {
        "EUR": 4,
        "GBP": 3,
        "AUD": 2,
        "NZD": 1,
        "USD": 0,
        "CAD": -1,
        "CHF": -2,
        "JPY": -3,
    }

    result = calculate_currency_strength(complete_pair_changes(desired))

    assert result["total_pair_count"] == 28
    assert result["available_pair_count"] == 28
    assert [row["currency"] for row in result["ranking"]] == [
        "EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"
    ]
    assert result["ranking"][0]["normalized_score"] == 100.0
    assert result["ranking"][-1]["normalized_score"] == 0.0
    assert all(row["available_pairs"] == 7 for row in result["ranking"])


def test_base_quote_and_inverted_pair_handling_are_symmetric():
    rising = calculate_currency_strength({"USDJPY": 2.0})
    falling = calculate_currency_strength({"USDJPY": -2.0})

    assert rising["ranking"][0]["currency"] == "USD"
    assert rising["ranking"][1]["currency"] == "JPY"
    assert rising["opportunities"][0]["pair"] == "USDJPY"
    assert rising["opportunities"][0]["direction"] == "BUY"
    assert falling["ranking"][0]["currency"] == "JPY"
    assert falling["ranking"][1]["currency"] == "USD"
    assert falling["opportunities"][0]["pair"] == "USDJPY"
    assert falling["opportunities"][0]["direction"] == "SELL"


def test_missing_pair_data_is_reported_without_fabricating_scores():
    result = calculate_currency_strength({"EURUSD": 0.5, "GBPUSD": None})
    by_currency = {row["currency"]: row for row in result["ranking"]}

    assert result["available_pair_count"] == 1
    assert len(result["missing_pairs"]) == 27
    assert by_currency["EUR"]["available_pairs"] == 1
    assert by_currency["USD"]["available_pairs"] == 1
    assert by_currency["JPY"]["normalized_score"] is None
    assert set(by_currency) == set(CURRENCIES)


def test_equal_changes_normalize_to_neutral_score():
    result = calculate_currency_strength({pair: 0.0 for pair in PAIR_CODES}, horizon="4H")

    assert result["horizon"] == "4H"
    assert {row["normalized_score"] for row in result["ranking"]} == {50.0}


def test_price_change_uses_the_requested_completed_candle_horizon():
    frame = pd.DataFrame({
        "timestamp": pd.date_range("2026-08-19T00:00:00Z", periods=25, freq="h"),
        "close": [100.0] * 24 + [105.0],
    })

    assert _change_over_horizon(frame, 1) == pytest.approx(5.0)
    assert _change_over_horizon(frame, 4) == pytest.approx(5.0)
    assert _change_over_horizon(frame, 24) == pytest.approx(5.0)


def test_pair_change_includes_the_forming_oanda_candle():
    class FakeMarketData:
        async def completed_candles(self, pair, timeframe, *, limit, now):
            return pd.DataFrame({
                "timestamp": pd.to_datetime([
                    "2026-08-19T00:00:00Z",
                    "2026-08-20T00:00:00Z",
                ]),
                "close": [100.0, 105.0],
            })

        async def live_candle(self, pair, timeframe, *, completed_through):
            return {
                "timestamp": pd.Timestamp("2026-08-20T00:30:00Z"),
                "close": 110.0,
            }

    pair, change = asyncio.run(_fetch_pair_change(
        FakeMarketData(),
        CURRENCY_STRENGTH_PAIRS["EURUSD"],
        hours=24,
        now=pd.Timestamp("2026-08-20T00:30:00Z").to_pydatetime(),
        semaphore=asyncio.Semaphore(1),
    ))

    assert pair == "EURUSD"
    assert change == pytest.approx(10.0)


def test_pair_change_falls_back_to_completed_candles_when_live_quote_fails():
    class FakeMarketData:
        async def completed_candles(self, pair, timeframe, *, limit, now):
            return pd.DataFrame({
                "timestamp": pd.to_datetime([
                    "2026-08-19T00:00:00Z",
                    "2026-08-20T00:00:00Z",
                ]),
                "close": [100.0, 105.0],
            })

        async def live_candle(self, pair, timeframe, *, completed_through):
            raise RuntimeError("transient OANDA error")

    _, change = asyncio.run(_fetch_pair_change(
        FakeMarketData(),
        CURRENCY_STRENGTH_PAIRS["EURUSD"],
        hours=24,
        now=pd.Timestamp("2026-08-20T00:30:00Z").to_pydatetime(),
        semaphore=asyncio.Semaphore(1),
    ))

    assert change == pytest.approx(5.0)
