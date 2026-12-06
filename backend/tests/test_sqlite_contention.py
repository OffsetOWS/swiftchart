"""Regress the shared-database lock contention between the API and the bot.

Production runs the API and the Telegram bot as separate processes on one SQLite
file. In rollback-journal mode a commit's exclusive lock made API reads fail with
``database is locked`` after the 5 s busy timeout. These tests use an independent
plain connection, exactly what the separately deployed bot opens, as the other
process.
"""
import asyncio
import sqlite3
import threading
import time

import pytest

from app.config import get_settings
from app.models.schemas import RiskSettings
from app.services import scanner, trade_history
from app.utils import database
from test_market_regime import candles_from_prices


@pytest.fixture
def db(monkeypatch, tmp_path):
    path = tmp_path / "swiftchart.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    get_settings.cache_clear()
    database._INITIALIZED = False
    database.init_db()
    yield path
    database._INITIALIZED = False
    get_settings.cache_clear()


def test_init_db_stores_wal_in_the_file_for_every_process(db):
    # A connection that never sets a pragma (the bot, an older API) sees WAL.
    other = sqlite3.connect(db)
    try:
        assert other.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        other.close()


def test_busy_timeout_and_durability_are_not_weakened(db):
    assert database.BUSY_TIMEOUT_SECONDS == 5.0
    with database.get_connection() as connection:
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL


def test_refuses_to_start_when_wal_is_unavailable(monkeypatch):
    class Refusing:
        def execute(self, _sql):
            return self

        def fetchone(self):
            return ("delete",)

    with pytest.raises(RuntimeError, match="WAL"):
        database.ensure_wal(Refusing())


def _hold_exclusive_write(path, ready, release):
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    other.execute("INSERT INTO signal_reviews(symbol,timeframe,exchange,direction,accepted,reason,regime_score,regime_label,trend_alignment) "
                  "VALUES('BTCUSDT','4h','hyperliquid','LONG',0,'held',50,'TRENDING','ALIGNED')")
    ready.set()
    release.wait(10)
    other.execute("COMMIT")
    other.close()


def test_api_reads_proceed_while_another_process_commits(db):
    ready, release = threading.Event(), threading.Event()
    holder = threading.Thread(target=_hold_exclusive_write, args=(db, ready, release))
    holder.start()
    try:
        assert ready.wait(5)
        started = time.monotonic()
        page = trade_history.query_trade_history({}, limit=20)
        active = trade_history.list_active_crypto_trades()
        elapsed = time.monotonic() - started
    finally:
        release.set()
        holder.join()
    # Rollback-journal mode raised "database is locked" here after 5 s.
    assert elapsed < 1.0
    assert page["records"] == [] and active == []


def test_api_writes_commit_while_another_process_reads(db):
    reader = sqlite3.connect(db, isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM trade_ideas").fetchone()  # holds a read snapshot
    try:
        started = time.monotonic()
        review = trade_history.SignalReview(symbol="BTCUSDT", timeframe="4h", exchange="hyperliquid", direction="Long",
                                            accepted=False, reason="contention regression", regime_score=50.0,
                                            regime_label="TRENDING", trend_alignment="with-trend")
        assert trade_history.save_signal_reviews([review]) == 1
        elapsed = time.monotonic() - started
    finally:
        reader.execute("COMMIT")
        reader.close()
    # Rollback-journal mode could not commit while any reader held its lock.
    assert elapsed < 1.0
    with database.get_connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM signal_reviews WHERE reason='contention regression'").fetchone()[0] == 1


def _candidate():
    df = candles_from_prices([100 + (n % 8) * 0.1 for n in range(260)])
    return scanner.Candidate("hyperliquid", "BTCUSDT", "BTCUSDT", df, 1, 1)


def _run_candidate(monkeypatch, *, save):
    async def no_htf(*_args, **_kwargs):
        raise ValueError("no higher timeframe in this test")

    monkeypatch.setattr(scanner, "_scan_candles", no_htf)
    monkeypatch.setattr(scanner, "save_signal_reviews", save)
    return asyncio.run(scanner._analyze_candidate(_candidate(), "4h", RiskSettings(), asyncio.Semaphore(1), scanner.ScanFetchStats()))


def test_scan_does_not_swallow_a_failed_review_write(monkeypatch):
    def locked(_reviews):
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError, match="locked"):
        _run_candidate(monkeypatch, save=locked)


def test_scan_still_skips_a_market_on_non_database_errors(monkeypatch):
    def broken(_reviews):
        raise ValueError("bad market data")

    assert _run_candidate(monkeypatch, save=broken) == []



def test_wal_transition_preserves_an_existing_bot_connection(monkeypatch, tmp_path):
    path = tmp_path / "legacy.db"
    bot = sqlite3.connect(path)
    bot.execute("CREATE TABLE historical_marker(value TEXT)")
    bot.execute("INSERT INTO historical_marker VALUES('before cutover')")
    bot.commit()
    assert bot.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + str(path))
    get_settings.cache_clear()
    database._INITIALIZED = False
    try:
        database.init_db()
        # Existing bot stays connected across API initialization, as on the VPS.
        bot.execute("INSERT INTO historical_marker VALUES('after cutover')")
        bot.commit()
        with database.get_connection() as api:
            assert api.execute("SELECT value FROM historical_marker ORDER BY rowid").fetchall()[0][0] == 'before cutover'
            assert api.execute("SELECT COUNT(*) FROM historical_marker").fetchone()[0] == 2
        assert bot.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        bot.close()
        database._INITIALIZED = False
        get_settings.cache_clear()
