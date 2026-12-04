import asyncio
from datetime import UTC, datetime
import threading

from fastapi import BackgroundTasks
import pytest


def test_cached_forex_storage_wait_does_not_block_the_event_loop(monkeypatch):
    from app.forex import market_data
    from app.forex.config import SUPPORTED_FOREX_PAIRS
    release = threading.Event()
    now = datetime(2026, 12, 4, 12, tzinfo=UTC)
    opened = market_data.latest_expected_candle_open("1H", now).isoformat()

    def stored(*_args, **_kwargs):
        assert release.wait(2), "SQLite wait blocked the HTTP event loop"
        return {"candle_open_at":opened,"provider":"test"}

    monkeypatch.setattr(market_data,"latest_forex_candle",stored)
    monkeypatch.setattr(market_data,"list_forex_candles",lambda *_a,**_k:[{"candle_open_at":opened,"open":1,"high":2,"low":.5,"close":1.5,"volume":10}])
    provider = type("Provider",(),{"name":"test"})()

    async def run():
        asyncio.get_running_loop().call_later(.01, release.set)
        frame = await market_data.ForexMarketDataService(provider).completed_candles(next(iter(SUPPORTED_FOREX_PAIRS.values())),"1H",now=now)
        assert frame.iloc[-1]["close"] == 1.5

    asyncio.run(run())


def test_cancelled_forex_lock_wait_releases_a_late_acquisition(monkeypatch):
    from app.forex import market_data
    entered, release = threading.Event(), threading.Event()
    released=[]

    def acquire(*_args,**_kwargs):
        entered.set()
        assert release.wait(2)
        return True

    monkeypatch.setattr(market_data,"acquire_market_data_lock",acquire)
    monkeypatch.setattr(market_data,"release_market_data_lock",lambda *args:released.append(args))

    async def run():
        task=asyncio.create_task(market_data._acquire_storage_lock("key","owner"))
        try:
            while not entered.is_set():
                await asyncio.sleep(.001)
            task.cancel()
            asyncio.get_running_loop().call_later(.01,release.set)
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()
        assert released == [("key","owner")]

    asyncio.run(run())


def test_saved_history_storage_wait_does_not_block_the_event_loop(monkeypatch):
    from app.routes import paper_trades
    release=threading.Event()

    def stored(_user_id):
        assert release.wait(2), "History storage blocked the HTTP event loop"
        return []

    monkeypatch.setattr(paper_trades,"_list_saved_paper_trades",stored)

    async def run():
        asyncio.get_running_loop().call_later(.01,release.set)
        assert await paper_trades.list_paper_trades(BackgroundTasks(),user_id="test-user") == []

    asyncio.run(run())
