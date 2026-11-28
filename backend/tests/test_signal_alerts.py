from datetime import UTC, datetime
import sqlite3
from contextlib import contextmanager
import asyncio
from types import SimpleNamespace

from app.services import signal_log
from app.utils.database import _ensure_signal_log_schema
from app.services.signal_alerts import (
    batch_target_message,
    due_board_week,
    duration_text,
    format_expiry,
    format_final_tp,
    format_stop,
    format_tp1,
    progress_bar,
    realized_r_from_fills,
    week_score,
    weekly_metrics,
)
from bot.alerts import weekly_board_text
from bot.handlers import board_preview


NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def fill(price, qty):
    return {"entry": 100, "stop": 90, "price": price, "quantity": qty, "side": "LONG"}


def event(**overrides):
    row = {
        "signal_id": 11, "event_type": "TP1", "pair": "BTCUSDT", "side": "LONG",
        "opened_at": "2026-11-28T08:48:00+00:00", "stop_loss": 90,
        "tp1": 116, "tp2": 130, "tp3": None, "r_multiple": 1.6,
        "banked_r": 0.8, "realized_r": 0.8, "tps_hit": 1,
    }
    return row | overrides


def test_fill_based_r_accounting_scenarios():
    tp1_then_tp2 = realized_r_from_fills([fill(116, 0.5), fill(130, 0.5)])
    tp1_then_original_stop = realized_r_from_fills([fill(116, 0.5), fill(90, 0.5)])
    stop_without_tp = realized_r_from_fills([fill(90, 1.0)])
    tp1_then_expiry = realized_r_from_fills([fill(116, 0.5), fill(104, 0.5)])
    assert tp1_then_tp2 == 2.3
    assert round(tp1_then_original_stop, 8) == 0.3
    assert stop_without_tp == -1.0
    assert round(tp1_then_expiry, 8) == 1.0


def test_duration_and_six_block_progress():
    assert duration_text("2026-11-27T08:48:00Z", NOW) == "1d 3h"
    assert duration_text("2026-11-28T08:48:00Z", NOW) == "3h 12m"
    assert progress_bar(0) == "▱▱▱▱▱▱"
    assert progress_bar(1) == "▰▰▰▱▱▱"
    assert progress_bar(2) == "▰▰▰▰▰▰"


def test_tp1_template_has_exact_r_only_progress_and_bottom_sl():
    rendered = format_tp1(event(), NOW)
    assert rendered == (
        "🎯 TP1 HIT · BTC/USDT 🟢 LONG\n━━━━━━━━━━━━━━━\n"
        "💰 +1.6R · half closed, +0.8R banked\n⏱ 3h 12m in trade\n\n"
        "▰▰▰▱▱▱  TP2 next → 130\n🛡 SL 90"
    )
    assert "%" not in rendered


def test_final_tp_template_and_week_line():
    final = event(event_type="TP2", r_multiple=3.0, banked_r=1.5, realized_r=2.3, tps_hit=2)
    rendered = format_final_tp(final, {"wins": 3, "losses": 1, "net_r": 4.6}, NOW)
    assert "🔥 TP2 SMASHED · BTC/USDT 🟢 LONG" in rendered
    assert "💰 +3.0R · total banked +2.3R" in rendered
    assert "⏱ 3h 12m in trade" in rendered
    assert "▰▰▰▰▰▰  Trade complete ✅" in rendered
    assert "📊 This week: 3W · 1L · net +4.6R" in rendered
    assert "%" not in rendered


def test_stop_and_expiry_templates():
    stopped = format_stop(event(event_type="STOP", banked_r=-1.0, realized_r=-1.0, tps_hit=0), NOW)
    assert "🛑 STOPPED · BTC/USDT 🟢 LONG" in stopped
    assert "−1.0R" in stopped and "⏱ 3h 12m in trade" in stopped
    after_tp = format_stop(event(event_type="STOP", banked_r=-0.5, realized_r=0.3, tps_hit=1), NOW)
    assert "TP1 banked earlier · net +0.3R" in after_tp
    expired = format_expiry(event(event_type="EXPIRED", realized_r=1.0), NOW)
    assert "⌛ CLOSED AT 48H · BTC/USDT 🟢 LONG" in expired
    assert "Closed at market · net +1.0R" in expired
    assert "⏱ 48h in trade" in expired
    assert "%" not in stopped + after_tp + expired


def test_batch_collapses_same_pair_and_sums_banked_r():
    tp1 = event(batch_id="run-a")
    tp2 = event(signal_id=11, event_type="TP2", batch_id="run-a", r_multiple=3.0, banked_r=1.5)
    other = event(signal_id=12, pair="ETHUSDT", side="SHORT", event_type="TP1", r_multiple=1.2, banked_r=0.6)
    rendered = batch_target_message([tp1, tp2, other], {"wins": 1, "losses": 0, "net_r": 2.9})
    assert "⚡ 2 TARGETS HIT" in rendered
    assert "🎯 BTC/USDT  TP1+TP2  +2.3R" in rendered
    assert "🎯 ETH/USDT  TP1  +0.6R" in rendered
    assert "💰 Session total: +2.9R" in rendered
    assert "📊 This week: 1W · 0L · net +2.9R" in rendered
    assert "%" not in rendered
    details = [line for line in rendered.splitlines() if line.startswith("🎯 ")]
    assert len(details) == 2
    assert sum(float(line.split()[-1][:-1]) for line in details) == 2.9


def test_week_stats_empty_losing_and_streak_cases():
    assert week_score([]) == {"wins": 0, "losses": 0, "net_r": 0}
    assert week_score([{"realized_r": -1}, {"realized_r": -0.5}, {"realized_r": -2}]) == {
        "wins": 0, "losses": 3, "net_r": -3.5,
    }
    assert week_score([{"realized_r": 1}, {"realized_r": 0.3}, {"realized_r": -1}, {"realized_r": 2}]) == {
        "wins": 3, "losses": 1, "net_r": 2.3,
    }
    streak_stats = weekly_metrics([], [
        {"realized_r": 1.0, "closed_at": "2026-11-25T00:00:00+00:00"},
        {"realized_r": 0.3, "closed_at": "2026-11-26T00:00:00+00:00"},
        {"realized_r": -1.0, "closed_at": "2026-11-27T00:00:00+00:00"},
        {"realized_r": 2.0, "closed_at": "2026-11-28T00:00:00+00:00"},
    ])
    assert streak_stats["longest_streak"] == 2
    empty_stats = weekly_metrics([], [])
    assert empty_stats["closed"] == 0
    assert empty_stats["wins"] == empty_stats["losses"] == empty_stats["net_r"] == 0
    empty_board = weekly_board_text("empty", {
        "signals": 0, "wins": 0, "losses": 0, "open": 0, "closed": 0,
        "win_rate": 0, "net_r": 0, "best_call": None, "longest_streak": 0,
        "last4": [], "period_start": NOW, "period_end": NOW,
    })
    assert "No closed signals this week" in empty_board


def test_board_week_cutoff_is_sunday_20_lagos_and_catches_up_after_restart():
    before = datetime(2026, 11, 29, 18, 59, tzinfo=UTC)  # 19:59 Lagos Sunday
    due = datetime(2026, 11, 29, 19, 0, tzinfo=UTC)  # 20:00 Lagos Sunday
    after_downtime = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
    assert due_board_week(before) is None
    due_start, due_end = due_board_week(due)
    assert due_start.isoformat() == "2026-11-22T20:00:00+01:00"
    assert due_end.isoformat() == "2026-11-29T20:00:00+01:00"
    assert due_board_week(datetime(2026, 11, 29, 19, 1, tzinfo=UTC), due_end.isoformat()) is None
    catch_up = due_board_week(after_downtime, "2026-11-08T20:00:00+01:00")
    assert catch_up is not None
    assert catch_up == (
        datetime(2026, 11, 22, 20, 0, tzinfo=signal_log.LAGOS),
        datetime(2026, 11, 29, 20, 0, tzinfo=signal_log.LAGOS),
    )


def test_board_database_stats_respect_cutoff_and_persist_once(tmp_path, monkeypatch):
    db_path = tmp_path / "signals.sqlite3"

    @contextmanager
    def connection():
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(signal_log, "get_connection", connection)
    with connection() as db:
        db.execute("CREATE TABLE signals(pair TEXT,side TEXT,status TEXT,opened_at TEXT,closed_at TEXT,realized_r REAL)")
        db.execute("CREATE TABLE signal_log_state(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.executemany("INSERT INTO signals VALUES(?,?,?,?,?,?)", [
            ("BTCUSDT", "LONG", "CLOSED", "2026-11-23T12:00:00+00:00", "2026-11-24T12:00:00+00:00", 1.2),
            ("ETHUSDT", "SHORT", "CLOSED", "2026-11-25T12:00:00+00:00", "2026-11-28T20:00:00+00:00", -0.5),
            ("SOLUSDT", "LONG", "CLOSED", "2026-11-28T12:00:00+00:00", "2026-11-29T19:30:00+00:00", 9.0),  # post-window close
            ("ADAUSDT", "LONG", "OPEN", "2026-11-27T12:00:00+00:00", None, 4.0),  # partial must not count
        ])
    scheduled = datetime(2026, 11, 29, 19, 0, tzinfo=UTC)
    week_key, stats = signal_log.weekly_scoreboard(scheduled)
    assert week_key == "2026-11-29T20:00:00+01:00"
    assert stats["signals"] == 4 and stats["open"] == 2
    assert (stats["wins"], stats["losses"], stats["net_r"]) == (1, 1, 0.7)
    assert stats["win_rate"] == 50.0
    rendered = weekly_board_text(week_key, stats)
    assert "🏆 SWIFTCHART WEEKLY BOARD\nNov 22 – Nov 29" in rendered
    assert "🥇 Best call: BTC/USDT LONG +1.2R" in rendered
    assert "🔥 Longest streak: 1 wins" in rendered
    assert "W1 +0.7R ▰▰▰▰▰▰" in rendered
    assert "2026-11-29T20:00:00" not in rendered
    assert "4.0R" not in rendered
    signal_log.mark_scoreboard_sent(week_key)
    assert signal_log.weekly_scoreboard(scheduled) is None


def test_catch_up_posts_only_the_most_recent_missed_board(tmp_path, monkeypatch):
    db_path = tmp_path / "catchup.sqlite3"

    @contextmanager
    def connection():
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(signal_log, "get_connection", connection)
    with connection() as db:
        db.execute("CREATE TABLE signals(pair TEXT,side TEXT,status TEXT,opened_at TEXT,closed_at TEXT,realized_r REAL)")
        db.execute("CREATE TABLE signal_log_state(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("INSERT INTO signal_log_state VALUES('scoreboard_week','2026-11-08T20:00:00+01:00')")
    restart = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
    first = signal_log.weekly_scoreboard(restart)
    assert first is not None
    latest_key, _ = first
    assert latest_key == "2026-11-29T20:00:00+01:00"
    signal_log.mark_scoreboard_sent(latest_key)
    assert signal_log.weekly_scoreboard(restart) is None


def test_board_preview_is_private_admin_only(monkeypatch):
    monkeypatch.setenv("TELEGRAM_ADMIN_ID", "4242")
    monkeypatch.setattr("bot.handlers.this_week_scoreboard", lambda: {
        "wins": 0, "losses": 0, "open": 0, "signals": 0, "closed": 0,
        "net_r": 0, "win_rate": 0, "best_call": None, "longest_streak": 0,
        "last4": [], "period_start": NOW, "period_end": NOW,
    })

    class Message:
        def __init__(self):
            self.text = None

        async def reply_text(self, text):
            self.text = text

    async def invoke(user_id, chat_id):
        message = Message()
        update = SimpleNamespace(
            effective_user=SimpleNamespace(id=user_id),
            effective_chat=SimpleNamespace(id=chat_id),
            effective_message=message,
        )
        await board_preview(update, SimpleNamespace())
        return message.text

    authorized = asyncio.run(invoke(4242, 4242))
    group_chat = asyncio.run(invoke(4242, -1004242))
    other_user = asyncio.run(invoke(7, 7))
    assert authorized.startswith("🏆 SWIFTCHART WEEKLY BOARD\nNov 28 – Nov 28\n")
    assert "admin's private chat only" in group_chat
    assert "admin's private chat only" in other_user


def test_signal_log_migration_is_idempotent_and_has_requested_columns():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE trade_ideas(id INTEGER PRIMARY KEY)")
    _ensure_signal_log_schema(db)
    _ensure_signal_log_schema(db)
    signal_columns = {row[1] for row in db.execute("PRAGMA table_info(signals)")}
    event_columns = {row[1] for row in db.execute("PRAGMA table_info(signal_events)")}
    assert {"id", "pair", "side", "timeframe", "setup_type", "entry", "stop_loss", "tp1", "tp2",
            "tp3", "opened_at", "closed_at", "status", "close_reason", "tps_hit", "realized_r",
            "telegram_message_id"} <= signal_columns
    assert {"id", "signal_id", "event_type", "price", "r_multiple", "banked_r", "created_at", "batch_id"} <= event_columns
