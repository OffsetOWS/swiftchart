import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import get_settings
from app.exchanges import hl_budget as budget
from app.exchanges.base import HistoricalDataUnavailable, MarketDataUnavailable
from app.exchanges.hyperliquid import HyperliquidClient
from app.services import market_data


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "hyperliquid_budget_path", str(tmp_path / "pace.db"))
    monkeypatch.setattr(get_settings(), "hyperliquid_weight_per_minute", 600)
    monkeypatch.setattr(market_data, "_candle_cache", {})


def test_weights_fairness_and_shared_cooldown(monkeypatch):
    clock = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(budget, "time", clock)
    now = 100
    req = dict(interval="4h", startTime=0, endTime=1000*14400000)
    cost = budget.weight(dict(type="candleSnapshot", req=req))
    assert cost == 37
    assert budget.weight(dict(type="fundingHistory", startTime=0, endTime=86399999)) == 22
    assert budget._schedule("scan", cost) == 0
    assert budget._schedule("manual", 20) == pytest.approx(3.7)
    for i in range(3):
        now += 4
        assert budget._schedule(str(i), 20, True) == 0
    now += 4
    assert budget._schedule("tracking", 20, True) > 0
    assert budget._schedule("manual", 20) == 0
    budget._schedule(None, 0, cooldown=17)
    assert budget._schedule("tracking", 20, True) == 17
    assert budget.backoff(0, "Thu, 01 Jan 1970 00:02:10 GMT") == 14
    assert budget.backoff(0, "invalid") < budget.backoff(1) < budget.backoff(2)


def test_simultaneous_claims(tmp_path):
    async def run():
        return await asyncio.gather(*(asyncio.to_thread(budget._schedule, str(i), 20) for i in range(8)))
    assert asyncio.run(run()).count(0) == 1


def test_coalesced_exhaustion_and_recovery(monkeypatch):
    async def run():
        client = HyperliquidClient()
        key = ("hyperliquid", "TESTUSDT", "4h", 300)
        market_data._candle_cache[key] = (-1000, None)
        calls = []
        async def post(self, url, json):
            calls.append(json["req"]["endTime"])
            if len(calls) <= 3:
                return httpx.Response(429, request=httpx.Request("POST", url), headers={"Retry-After":"4"})
            return httpx.Response(200, request=httpx.Request("POST", url),
                                  json=[dict(t=1000, o=1, h=2, l=1, c=2, v=10)])
        monkeypatch.setattr(httpx.AsyncClient, "post", post)
        monkeypatch.setattr(market_data, "get_exchange", lambda _: client)
        monkeypatch.setattr(budget, "_schedule", lambda *args: 0)
        cooldown = AsyncMock()
        monkeypatch.setattr(budget, "defer", cooldown)
        monkeypatch.setattr(asyncio, "sleep", AsyncMock())
        results = await asyncio.gather(*(market_data.get_candles_cached(*key) for _ in range(6)),
                                       return_exceptions=True)
        assert len(calls) == 3 and cooldown.await_count == 3
        assert all(c.args[0] >= 4 for c in cooldown.await_args_list)
        assert all(type(e) is MarketDataUnavailable and not isinstance(e, HistoricalDataUnavailable)
                   and e.__cause__.response.status_code == 429 for e in results)
        assert market_data._candle_cache[key][0] == -1000
        result = await market_data.get_candles_cached(*key)
        assert result.iloc[0]["close"] == 2 and len(calls) == 4
        assert result.attrs["source_snapshot"]["request"]["req"]["endTime"] == calls[-1]
    asyncio.run(run())


def test_reserved_charts_repay_debt_and_obey_pause(monkeypatch):
    now = 100
    monkeypatch.setattr(budget, "time", SimpleNamespace(time=lambda: now))
    assert budget._schedule("active", 37, True) == 0
    assert budget._schedule("scan", 25) > 0
    now += 1
    assert budget._schedule("chart", 25, 2) == 0
    now += 1
    assert budget._schedule("chart2", 25, 2) == 0
    assert budget._schedule("chart3", 25, 2) > 0
    assert budget._schedule("scan", 25) == pytest.approx(6.7)
    now += 7
    assert budget._schedule("scan", 25) == 0
    budget._schedule(None, 0, cooldown=10)
    assert budget._schedule("chart3", 25, 2) == 10


def test_rolling_weight_cap(monkeypatch):
    now = 100
    monkeypatch.setattr(budget, "time", SimpleNamespace(time=lambda: now))
    for i in range(24):
        assert budget._schedule(str(i), 25, 2) == 0
        now += 1
    assert budget._schedule("next", 25, 2) > 0
    now = 161
    assert budget._schedule("next", 25, 2) == 0


def test_chart_promotes_shared_fetch_keeps_wire_case_and_cache(monkeypatch):
    import pandas as pd
    from app.routes.markets import _interactive_read
    key = ("hyperliquid", "KCOINUSDT", "4h", 240)
    monkeypatch.setattr(market_data, "_market_cache", {"hyperliquid": (market_data.monotonic(),
                       [{"symbol": key[1], "exchange_symbol": "kCoinUSDT"}])})
    async def run():
        gate = asyncio.Event()
        calls = []
        async def load(*args):
            calls.append(args)
            await gate.wait()
            assert budget.shared_demand.get()["interactive"]
            return pd.DataFrame({"close":[5]})
        monkeypatch.setattr(market_data, "_fetch_candles_with_retries", load)
        scan = asyncio.create_task(market_data.get_candles_cached(*key))
        await asyncio.sleep(0)
        chart = asyncio.create_task(_interactive_read(market_data.get_candles_cached(*key), 1))
        await asyncio.sleep(0)
        gate.set()
        a,b = await asyncio.gather(scan,chart)
        a.iloc[0,0] = 42
        assert b.iloc[0,0] == (await market_data.get_candles_cached(*key)).iloc[0,0] == 5
        assert len(calls) == 1 and calls[0][1] == "kCoinUSDT"
    asyncio.run(run())


def test_interactive_timeout_is_recoverable_and_not_cached(monkeypatch):
    from app.routes.markets import _interactive_read
    from fastapi import HTTPException
    async def run():
        monkeypatch.setattr(market_data, "_fetch_candles_with_retries", lambda *a: asyncio.sleep(30))
        with pytest.raises(HTTPException) as exc:
            await _interactive_read(market_data.get_candles_cached("hyperliquid","AAA","4h"), .02)
        assert exc.value.status_code == 503 and exc.value.headers["Retry-After"]
        assert not budget.interactive.get() and not market_data._candle_cache
    asyncio.run(run())
