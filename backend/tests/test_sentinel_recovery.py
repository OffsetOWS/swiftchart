import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest

from app.sentinel.config import SentinelSettings
from app.sentinel.service import SentinelService
from app.sentinel.store import SentinelStore


def test_market_reader_cannot_block_provider_cache_commit(tmp_path):
    store = SentinelStore(tmp_path / "sentinel.db")
    with store.connect() as db:
        db.executemany("INSERT INTO assets VALUES (?,?)", [
            (str(i), json.dumps({"mint": str(i), "evidence": "x" * 12000})) for i in range(4)
        ])
    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.connect() as reader:
            reader.execute("BEGIN")
            cursor = reader.execute("SELECT payload FROM assets")
            cursor.fetchone()  # A real, unfinished market-list read transaction.
            write = pool.submit(store.cache, "new-market-response", {"data": []}, 60)
            try:
                write.result(timeout=1)
            finally:
                cursor.close()
                reader.rollback()
    assert store.cached("new-market-response") == {"data": []}


def test_refresh_scheduling_keeps_evidence_without_decoding_large_research(tmp_path):
    store = SentinelStore(tmp_path / "sentinel.db")
    with store.connect() as db:
        db.executemany("INSERT INTO assets VALUES (?,?)", [
            ("assessed", json.dumps({"technical_checked_at": 123.5, "candles": {"1h": [1] * 1000}})),
            ("queued", json.dumps({"candles": {}})),
        ])
    assert store.technical_schedule() == {"assessed": 123.5, "queued": 0}


def test_existing_evidence_is_backfilled_and_projection_tracks_legacy_writes(tmp_path):
    path = tmp_path / "existing.db"
    asset = {"mint": "existing", "price_usd": 12, "candles": {"1h": [1] * 1000},
             "security": {"status": "unverified"}, "pool_prices": [12], "market_research": {"pools": []}}
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE assets (mint TEXT PRIMARY KEY, payload TEXT)")
        db.execute("INSERT INTO assets VALUES (?,?)", (asset["mint"], json.dumps(asset)))
    store = SentinelStore(path)
    expected = {"mint": "existing", "price_usd": 12}
    assert store.snapshot(summary_only=True)["assets"] == [expected]
    assert store.snapshot()["assets"] == [asset]
    # Old releases write the raw table directly. Rollback must not leave a
    # stale cached price if this database is later reopened by the new release.
    with store.connect() as db:
        db.execute("UPDATE assets SET payload=json_set(payload,'$.price_usd',15)")
    assert store.snapshot(summary_only=True)["assets"] == [expected | {"price_usd": 15}]
    with store.connect() as db:
        db.execute("INSERT OR REPLACE INTO assets VALUES (?,?)", (asset["mint"], json.dumps(asset | {"price_usd": 20})))
    assert store.snapshot(summary_only=True)["assets"] == [expected | {"price_usd": 20}]
    with store.connect() as db:
        db.execute("DELETE FROM assets")
    assert store.snapshot(summary_only=True)["assets"] == []



def test_bulk_market_read_preserves_order_catalog_scope_and_json_values(tmp_path):
    store = SentinelStore(tmp_path / "sentinel.db")
    assets = [
        {"mint": "z", "name": 'Quote " and unicode £', "price_usd": 1.23456789, "analysis": [], "stale": False},
        {"mint": "a", "name": "First", "price_usd": None, "analysis": [{"opportunities": []}]},
    ]
    with store.connect() as db:
        db.executemany("INSERT INTO assets VALUES (?,?)", [(a["mint"], json.dumps(a)) for a in assets])
    assert store.snapshot(summary_only=True)["assets"] == list(reversed(assets))
    store.replace_catalog([{"mint": "z", "symbol": "Z", "name": assets[0]["name"]}])
    assert store.snapshot(summary_only=True)["assets"] == [assets[0]]
    assert store.search("quote")["assets"] == [assets[0]]
    with store.connect() as db:
        db.execute("DELETE FROM assets")
    assert store.snapshot(summary_only=True)["assets"] == []


def test_acquisition_error_is_reported_without_crashing_refresh_or_leaking_details(tmp_path, monkeypatch, caplog):
    store = SentinelStore(tmp_path / "sentinel.db")

    def locked(*args):
        raise sqlite3.OperationalError("private diagnostic detail")

    monkeypatch.setattr(store, "acquire", locked)
    service = SentinelService(SentinelSettings(_env_file=None), store)
    asyncio.run(service.refresh())
    assert service.error == "Sentinel discovery is temporarily unavailable."
    assert "phase=lease error_type=OperationalError" in caplog.text
    assert "private diagnostic detail" not in caplog.text


@pytest.mark.parametrize("budget", [False, True])
def test_worker_recovers_after_failure_and_keeps_budget_backoff(tmp_path, monkeypatch, budget):
    from app.sentinel import service as module

    service = SentinelService(SentinelSettings(_env_file=None), SentinelStore(tmp_path / "sentinel.db"))
    cycles, delays = [], []

    async def refresh():
        cycles.append(True)
        if len(cycles) == 1:
            if budget:
                service.error = "Sentinel provider request budget reached."
            else:
                raise RuntimeError("private cycle detail")
        else:
            service.error = None

    async def sleep(delay):
        delays.append(delay)
        if len(delays) == 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(service, "refresh", refresh)
    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(service.loop())
    assert len(cycles) == 2
    assert delays == ([3600, 3600] if budget else [60, 3600])
    assert service.error is None


def test_cleanup_failure_cannot_abandon_lease_or_kill_worker(tmp_path, monkeypatch, caplog):
    from app.sentinel import service as module
    from app.sentinel.provider import ProviderUnavailable

    store = SentinelStore(tmp_path / "sentinel.db")
    released = []
    release = store.release

    def release_lease(token):
        released.append(token)
        release(token)

    class Provider:
        def __init__(self, *args):
            pass

        async def catalog(self):
            raise ProviderUnavailable("CoinGecko could not be reached.")

        async def close(self):
            raise RuntimeError("private provider credential")

    monkeypatch.setattr(module, "CoinGeckoClient", Provider)
    monkeypatch.setattr(store, "release", release_lease)
    service = SentinelService(SentinelSettings(_env_file=None), store)
    asyncio.run(service.refresh())
    assert released
    assert service.error == "CoinGecko could not be reached."
    assert "error_type=RuntimeError" in caplog.text
    assert "private provider credential" not in caplog.text
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM lease").fetchone()[0] == 0
