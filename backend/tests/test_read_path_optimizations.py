import json
import sqlite3

import pytest

from app.config import get_settings
from app.sentinel.store import SentinelStore
from app.services.trade_history import (
    ACTIVE_TRADE_STATUSES,
    _release_stale_active_trades,
    list_active_crypto_trades,
)
from app.utils import database


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    db_path = tmp_path / "swiftchart.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    get_settings.cache_clear()
    database._INITIALIZED = False
    database.init_db()
    yield db_path
    database._INITIALIZED = False
    get_settings.cache_clear()


def _insert_trade(connection, *, symbol, result="OPEN", lifecycle_status="active", status="PENDING", expires_at=None, sl_hit_at=None):
    cur = connection.execute(
        """
        INSERT INTO trade_ideas (
            symbol, timeframe, exchange, direction,
            entry_zone_low, entry_zone_high, stop_loss, take_profit_1, take_profit_2,
            risk_reward, confidence, reason, invalidation,
            status, result, lifecycle_status, expires_at, sl_hit_at, opportunity_key
        ) VALUES (?, '4h', 'hyperliquid', 'LONG', 100, 101, 95, 110, 120, 2.0, 0.8, 'test', 'test', ?, ?, ?, ?, ?, ?)
        """,
        (symbol, status, result, lifecycle_status, expires_at, sl_hit_at, f"opp-{symbol}-{lifecycle_status}-{status}"),
    )
    return cur.lastrowid


def test_active_crypto_trades_uses_composite_result_lifecycle_index(temp_db):
    with database.get_connection() as connection:
        for i in range(20):
            _insert_trade(connection, symbol=f"NO{i}USDT", result="OPEN", lifecycle_status="no_trade", status="PENDING")
        active_id = _insert_trade(connection, symbol="BTCUSDT", result="OPEN", lifecycle_status="active", status="OPEN")
        dispatch_id = connection.execute(
            """
            INSERT INTO telegram_dispatches (trade_idea_id, opportunity_key, status, eligible_at)
            VALUES (?, 'opp-BTCUSDT-active-OPEN', 'SENT', '2026-12-06T00:00:00Z')
            """,
            (active_id,),
        ).lastrowid
        connection.execute(
            """
            INSERT INTO telegram_dispatch_recipients (dispatch_id, chat_id, status)
            VALUES (?, '1001', 'SENT')
            """,
            (dispatch_id,),
        )
        plan = [
            row[3]
            for row in connection.execute(
                f"""
                EXPLAIN QUERY PLAN
                SELECT t.*
                FROM trade_ideas t
                JOIN telegram_dispatches d ON d.trade_idea_id = t.id
                WHERE t.result = 'OPEN'
                  AND t.lifecycle_status IN ('active','tp1_hit')
                  AND t.status IN ({','.join('?' for _ in ACTIVE_TRADE_STATUSES)})
                  AND t.exchange != 'forex'
                  AND EXISTS (SELECT 1 FROM telegram_dispatch_recipients r WHERE r.dispatch_id = d.id AND r.status = 'SENT')
                ORDER BY COALESCE(t.market_volume_24h,0) DESC, datetime(COALESCE(t.executable_at, t.created_at)) DESC, t.id DESC
                LIMIT ?
                """,
                [*ACTIVE_TRADE_STATUSES, 50],
            ).fetchall()
        ]
    assert any("idx_trade_ideas_result_lifecycle" in step for step in plan), plan
    trades = list_active_crypto_trades()
    assert [t["symbol"] for t in trades] == ["BTCUSDT"]


def test_release_stale_active_trades_skips_write_lock_when_clean_and_updates_when_stale(temp_db):
    db_path = temp_db
    with database.get_connection() as connection:
        _insert_trade(connection, symbol="ETHUSDT", result="OPEN", lifecycle_status="active", status="OPEN", expires_at="2099-01-01T00:00:00Z")

    writer = sqlite3.connect(db_path, timeout=0.05)
    reader = sqlite3.connect(db_path, timeout=0.05)
    try:
        writer.execute("BEGIN IMMEDIATE")
        # Must not block or fail with database is locked when there are no stale rows.
        assert _release_stale_active_trades(reader, now_iso="2026-12-06T12:00:00Z") == 0
        writer.rollback()
    finally:
        reader.close()
        writer.close()

    with database.get_connection() as connection:
        stale_id = _insert_trade(
            connection,
            symbol="SOLUSDT",
            result="LOSS",
            lifecycle_status="active",
            status="SL_HIT",
            sl_hit_at="2026-12-06T11:00:00Z",
        )
        assert _release_stale_active_trades(connection, now_iso="2026-12-06T12:00:00Z") == 1
        row = connection.execute("SELECT lifecycle_status FROM trade_ideas WHERE id = ?", (stale_id,)).fetchone()
        assert row["lifecycle_status"] == "closed"


def test_sentinel_store_caches_isolate_mutations_and_invalidate_on_direct_writes(tmp_path):
    store = SentinelStore(tmp_path / "sentinel.db")
    entries = [
        {"mint": "A" * 32, "symbol": "PUMP", "name": "Pump Token", "coingecko_id": "pump"},
        {"mint": "B" * 32, "symbol": "PUMP2", "name": "Pump Two", "coingecko_id": "pump2"},
    ]
    store.replace_catalog(entries)
    store.save(
        {
            "updated_at": "2026-12-06T12:00:00Z",
            "coverage": {"partial": False, "catalog_tokens": 2},
            "assets": [
                {
                    "mint": "A" * 32,
                    "symbol": "PUMP",
                    "name": "Pump Token",
                    "state": "WATCHLIST",
                    "qualified": False,
                    "qualification_reasons": [],
                    "volume_24h_usd": 2_000_000,
                    "fetched_at": 1_800_000_000.0,
                    "candles": {"1h": [{"close": 1.0}]},
                },
                {
                    "mint": "B" * 32,
                    "symbol": "PUMP2",
                    "name": "Pump Two",
                    "state": "EXCLUDED",
                    "qualified": False,
                    "qualification_reasons": ["low volume"],
                    "volume_24h_usd": 100_000,
                    "fetched_at": 1_800_000_000.0,
                    "candles": {"1h": [{"close": 2.0}]},
                },
            ],
        }
    )

    first = store.snapshot(summary_only=True)
    first["coverage"]["partial"] = True
    first["assets"][0]["state"] = "MUTATED"
    second = store.snapshot(summary_only=True)
    assert second["coverage"]["partial"] is False
    assert second["assets"][0]["state"] == "WATCHLIST"
    assert "candles" not in second["assets"][0]

    full_search = store.search("pump", min_volume=1_000_000, summary_only=False)
    summary_search = store.search("pump", min_volume=1_000_000, summary_only=True)
    assert full_search["total"] == summary_search["total"] == 1
    assert full_search["catalog_size"] == summary_search["catalog_size"] == 2
    assert summary_search["assets"][0]["mint"] == full_search["assets"][0]["mint"] == "A" * 32
    assert "candles" not in summary_search["assets"][0]
    assert "candles" in full_search["assets"][0]

    # Direct raw SQL update must invalidate summary snapshot cache via trigger.
    with store.connect() as db:
        db.execute(
            "UPDATE assets SET payload = json_set(payload, '$.state', 'ESTABLISHED') WHERE mint = ?",
            ("A" * 32,),
        )
    refreshed = store.snapshot(summary_only=True)
    assert refreshed["assets"][0]["state"] == "ESTABLISHED"

    # Direct raw SQL catalog change must invalidate catalog cache via trigger.
    with store.connect() as db:
        db.execute("DELETE FROM catalog WHERE mint = ?", ("B" * 32,))
    after_delete = store.search("pump", summary_only=True)
    assert after_delete["catalog_size"] == 1
    assert [a["mint"] for a in after_delete["assets"]] == ["A" * 32]
