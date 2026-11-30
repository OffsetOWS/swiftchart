from contextlib import contextmanager
import asyncio
import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace

from app.services import signal_log
from app.services.signal_alerts import (
    batch_target_message, due_board_week, duration_text, format_expiry,
    format_final_tp, format_stop, format_tp1, format_weekly_board,
    latest_board_boundary, progress_bar, r_multiple, weekly_r_bars,
)


NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def _event(**changes):
    return {
        "event_type": "TP1", "pair": "BTCUSDT", "side": "LONG",
        "opened_at": "2026-11-28T08:48:00+00:00", "stop_loss": 90,
        "tp1": 116, "tp2": 130, "tp3": None, "r_multiple": 1.6,
        "banked_r": 0.8, "realized_r": 0.8, "tps_hit": 1,
    } | changes


def test_fill_based_r_accounting_matches_all_requested_exit_paths():
    def banked(price, quantity):
        return r_multiple(100, 90, price, "LONG") * quantity

    assert round(banked(116, .5) + banked(130, .5), 8) == 2.3
    assert round(banked(116, .5) + banked(90, .5), 8) == .3
    assert banked(90, 1) == -1
    assert round(banked(116, .5) + banked(104, .5), 8) == 1.0
    assert r_multiple(100, 90, 116, "LONG") == 1.6
    assert r_multiple(100, 90, 130, "LONG") == 3.0
    assert r_multiple(100, 110, 84, "SHORT") == 1.6


def test_duration_progress_and_pair_format():
    assert duration_text("2026-11-28T08:48:00Z", NOW) == "3h 12m"
    assert duration_text("2026-11-27T08:48:00Z", NOW) == "1d 3h"
    assert progress_bar(0) == "▱▱▱▱▱▱"
    assert progress_bar(1) == "▰▰▰▱▱▱"
    assert progress_bar(2) == "▰▰▰▰▰▰"


def test_tp1_final_stop_and_expiry_templates():
    assert format_tp1(_event(), NOW) == (
        "🎯 TP1 HIT · BTC/USDT 🟢 LONG\n━━━━━━━━━━━━━━━\n"
        "💰 +1.6R · half closed, +0.8R banked\n⏱ 3h 12m in trade\n\n"
        "▰▰▰▱▱▱  TP2 next → 130\n🛡 SL 90"
    )
    final = _event(event_type="TP2", r_multiple=3, banked_r=1.5, realized_r=2.3, tps_hit=2)
    rendered_final = format_final_tp(final, {"wins": 3, "losses": 1, "net_r": 4.6}, NOW)
    assert "💰 +3.0R · total banked +2.3R" in rendered_final
    assert "📊 This week: 3W · 1L · net +4.6R" in rendered_final
    stopped = format_stop(_event(event_type="STOP", banked_r=-1, realized_r=-1, tps_hit=0), NOW)
    assert "−1.0R\n⏱ 3h 12m in trade" in stopped
    after_tp = format_stop(_event(event_type="STOP", banked_r=-.5, realized_r=.3), NOW)
    assert "TP1 banked earlier · net +0.3R" in after_tp
    expired = format_expiry(_event(event_type="EXPIRED", realized_r=1.0), NOW)
    assert "⌛ CLOSED AT 48H · BTC/USDT 🟢 LONG" in expired
    assert "Closed at market · net +1.0R\n⏱ 48h in trade" in expired
    no_entry = format_expiry(_event(event_type="EXPIRED", no_entry=True), NOW)
    assert "No entry triggered · 0.0R" in no_entry
    assert all("%" not in text for text in (format_tp1(_event(), NOW), rendered_final, stopped, expired))


def test_batch_lines_sum_to_session_total_and_collapse_same_pair():
    rendered = batch_target_message([
        _event(),
        _event(event_type="TP2", banked_r=1.5, r_multiple=3),
        _event(pair="ETHUSDT", side="SHORT", banked_r=.6),
    ], {"wins": 1, "losses": 0, "net_r": 2.9})
    assert "⚡ 2 TARGETS HIT" in rendered
    assert "🎯 BTC/USDT  TP1+TP2  +2.3R" in rendered
    assert "🎯 ETH/USDT  TP1  +0.6R" in rendered
    assert "💰 Session total: +2.9R" in rendered
    detail = [line for line in rendered.splitlines() if line.startswith("🎯 ")]
    assert len(detail) == 2
    assert round(sum(float(line.split()[-1][:-1]) for line in detail), 8) == 2.9
    rounded = batch_target_message([
        _event(banked_r=.04), _event(pair="ETHUSDT", banked_r=.04),
    ])
    rounded_detail = [line for line in rounded.splitlines() if line.startswith("🎯 ")]
    total_line = next(line for line in rounded.splitlines() if line.startswith("💰 Session"))
    assert sum(float(line.split()[-1][:-1]) for line in rounded_detail) == float(total_line.split()[-1][:-1])


def test_board_boundary_is_sunday_20_lagos_and_no_gap():
    before = datetime(2026, 11, 29, 18, 59, tzinfo=UTC)
    at = datetime(2026, 11, 29, 19, 0, tzinfo=UTC)
    assert latest_board_boundary(before).isoformat() == "2026-11-22T20:00:00+01:00"
    assert latest_board_boundary(at).isoformat() == "2026-11-29T20:00:00+01:00"
    assert due_board_week(before) is None
    assert due_board_week(at) == (
        datetime.fromisoformat("2026-11-22T20:00:00+01:00"),
        datetime.fromisoformat("2026-11-29T20:00:00+01:00"),
    )


def test_board_trend_is_oldest_first_scaled_and_marks_negative():
    bars = weekly_r_bars([
        {"start": datetime(2026, 11, 1, 20, tzinfo=signal_log.LAGOS), "net_r": .5},
        {"start": datetime(2026, 11, 8, 20, tzinfo=signal_log.LAGOS), "net_r": -.5},
        {"start": datetime(2026, 11, 15, 20, tzinfo=signal_log.LAGOS), "net_r": 1.5},
        {"start": datetime(2026, 11, 22, 20, tzinfo=signal_log.LAGOS), "net_r": .75},
    ])
    assert bars[1]["bar"] == "▼▼▱▱▱▱"
    assert bars[-1]["bar"] == "▰▰▰▱▱▱"
    stats = {"signals": 4, "wins": 1, "losses": 1, "open": 2, "closed": 2,
             "win_rate": 50, "net_r": .7,
             "best_call": {"pair": "BTCUSDT", "side": "LONG", "realized_r": 1.2},
             "longest_streak": 1, "last4": bars}
    start = datetime(2026, 11, 22, 20, tzinfo=signal_log.LAGOS)
    end = datetime(2026, 11, 29, 20, tzinfo=signal_log.LAGOS)
    rendered = format_weekly_board(start, end, stats, "https://t.me/SwiftChartBot")
    assert "Nov 22 – Nov 29" in rendered
    assert "🎯 Win rate: 50%" in rendered
    assert "🔥 Longest streak: 1 win" in rendered
    assert "Nov 08  −0.5R ▼▼▱▱▱▱" in rendered
    trend_lines = [line for line in rendered.splitlines() if line.startswith("Nov ") and "R " in line]
    assert [line[:6] for line in trend_lines] == ["Nov 01", "Nov 08", "Nov 15", "Nov 22"]
    assert "📲 Follow live: https://t.me/SwiftChartBot" in rendered


def test_weekly_stats_exclude_open_partial_r_and_support_empty_losing_streak_catchup(tmp_path, monkeypatch):
    path = tmp_path / "signal-board.sqlite3"

    @contextmanager
    def connection():
        db = sqlite3.connect(path)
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
            ("BTCUSDT", "LONG", "CLOSED", "2026-11-23T10:00:00+00:00", "2026-11-24T10:00:00+00:00", -1.0),
            ("ETHUSDT", "SHORT", "CLOSED", "2026-11-24T10:00:00+00:00", "2026-11-25T10:00:00+00:00", -.5),
            ("SOLUSDT", "LONG", "OPEN", "2026-11-25T10:00:00+00:00", None, 4.0),
        ])
    score = signal_log.this_week_scoreboard(datetime(2026, 11, 29, 18, 59, tzinfo=UTC))
    assert (score["signals"], score["open"], score["wins"], score["losses"], score["net_r"]) == (3, 1, 0, 2, -1.5)
    assert score["win_rate"] == 0
    assert score["longest_streak"] == 0
    assert score["last4"][-1]["net_r"] == score["net_r"]
    rendered = format_weekly_board(
        score["period_start"], score["period_end"], score, "https://t.me/SwiftChartBot"
    )
    header_net = next(line for line in rendered.splitlines() if line.startswith("💰 Net:")).split(": ", 1)[1]
    trend_rows = [line for line in rendered.splitlines() if line.startswith("Nov ") and "R " in line]
    assert trend_rows[-1].split()[2] == header_net

    with connection() as db:
        db.execute("DELETE FROM signals")
    empty = signal_log.this_week_scoreboard(datetime(2026, 11, 29, 18, 59, tzinfo=UTC))
    assert empty["closed"] == 0 and empty["net_r"] == 0
    empty_text = format_weekly_board(
        empty["period_start"], empty["period_end"], empty, "https://t.me/SwiftChartBot"
    )
    assert "No closed signals this week" in empty_text

    with connection() as db:
        db.executemany("INSERT INTO signals VALUES(?,?,?,?,?,?)", [
            ("AUSDT", "LONG", "CLOSED", "2026-11-23T10:00:00+00:00", "2026-11-24T10:00:00+00:00", 1.0),
            ("BUSDT", "LONG", "CLOSED", "2026-11-24T10:00:00+00:00", "2026-11-25T10:00:00+00:00", .2),
            ("CUSDT", "LONG", "CLOSED", "2026-11-25T10:00:00+00:00", "2026-11-26T10:00:00+00:00", -1.0),
            ("DUSDT", "LONG", "CLOSED", "2026-11-26T10:00:00+00:00", "2026-11-27T10:00:00+00:00", 2.0),
        ])
        db.execute("INSERT INTO signal_log_state VALUES('scoreboard_week','2026-11-08T20:00:00+01:00')")
    restart = datetime(2026, 12, 4, 8, 0, tzinfo=UTC)
    catchup = signal_log.weekly_scoreboard(restart)
    assert catchup and catchup[0] == "2026-11-29T20:00:00+01:00"
    assert catchup[1]["longest_streak"] == 2
    assert catchup[1]["last4"][-1]["net_r"] == catchup[1]["net_r"]
    signal_log.mark_scoreboard_sent(catchup[0])
    assert signal_log.weekly_scoreboard(restart) is None


def test_board_delivery_records_prevent_duplicate_posts(tmp_path, monkeypatch):
    from bot import alerts

    path = tmp_path / "board-delivery.sqlite3"

    @contextmanager
    def connection():
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    monkeypatch.setattr(signal_log, "get_connection", connection)
    with connection() as db:
        db.execute("CREATE TABLE signal_log_state(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("CREATE TABLE signal_board_deliveries(week_key TEXT,chat_id TEXT,delivered_at TEXT,status TEXT NOT NULL DEFAULT 'SENT',PRIMARY KEY(week_key,chat_id))")
    week_key = "2026-11-29T20:00:00+01:00"
    board_stats = {"signals": 0, "wins": 0, "losses": 0, "open": 0, "closed": 0,
                   "win_rate": 0, "net_r": 0, "best_call": None, "longest_streak": 0,
                   "last4": [], "period_start": datetime(2026, 11, 22, 20, tzinfo=signal_log.LAGOS),
                   "period_end": datetime(2026, 11, 29, 20, tzinfo=signal_log.LAGOS)}
    monkeypatch.setattr(alerts, "_crypto_subscribers", lambda: {101, 202})
    monkeypatch.setattr(alerts, "weekly_scoreboard", lambda: (week_key, board_stats))

    class FakeBot:
        def __init__(self):
            self.messages = []

        async def send_message(self, **kwargs):
            self.messages.append(kwargs)

    bot = FakeBot()
    assert asyncio.run(alerts.post_weekly_scoreboard(bot)) is True
    assert len(bot.messages) == 2
    assert asyncio.run(alerts.post_weekly_scoreboard(bot)) is True
    assert len(bot.messages) == 2
    assert signal_log.delivered_board_chats(week_key) == {"101", "202"}


def test_board_preview_is_admin_private_chat_only(monkeypatch):
    from bot.handlers import board_preview

    monkeypatch.setenv("TELEGRAM_ADMIN_ID", "4242")
    monkeypatch.setattr("app.services.signal_log.this_week_scoreboard", lambda: {
        "signals": 0, "wins": 0, "losses": 0, "open": 0, "closed": 0,
        "win_rate": 0, "net_r": 0, "best_call": None, "longest_streak": 0,
        "last4": [], "period_start": NOW, "period_end": NOW,
    })

    class Message:
        text = None

        async def reply_text(self, value):
            self.text = value

    async def run(user_id, chat_id):
        message = Message()
        update = SimpleNamespace(effective_user=SimpleNamespace(id=user_id),
                                 effective_chat=SimpleNamespace(id=chat_id),
                                 effective_message=message)
        await board_preview(update, SimpleNamespace())
        return message.text

    assert asyncio.run(run(4242, 4242)).startswith("🏆 SWIFTCHART WEEKLY BOARD")
    assert "private chat only" in asyncio.run(run(4242, -1004242))


def test_signal_log_migration_is_idempotent_and_adds_batch_id():
    from app.utils.database import _ensure_signal_log_schema

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE trade_ideas(id INTEGER PRIMARY KEY)")
    db.execute("CREATE TABLE signals(id INTEGER PRIMARY KEY)")
    db.execute("CREATE TABLE signal_events(id INTEGER PRIMARY KEY)")
    db.execute("CREATE TABLE signal_board_deliveries(week_key TEXT,chat_id TEXT,delivered_at TEXT,PRIMARY KEY(week_key,chat_id))")
    db.execute("""CREATE TABLE telegram_dispatch_events(
        id INTEGER PRIMARY KEY,dispatch_id INTEGER,event_kind TEXT,event_at TEXT,
        price REAL,quantity REAL,correction_id INTEGER,created_at TEXT)""")
    _ensure_signal_log_schema(db)
    _ensure_signal_log_schema(db)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(signals)")}
    event_columns = {row["name"] for row in db.execute("PRAGMA table_info(signal_events)")}
    dispatch_columns = {row["name"] for row in db.execute("PRAGMA table_info(telegram_dispatch_events)")}
    board_columns = {row["name"] for row in db.execute("PRAGMA table_info(signal_board_deliveries)")}
    assert {"pair", "side", "timeframe", "setup_type", "entry", "stop_loss", "tp1", "tp2",
            "tp3", "opened_at", "closed_at", "status", "close_reason", "tps_hit", "realized_r",
            "telegram_message_id"} <= columns
    assert {"signal_id", "event_type", "price", "r_multiple", "banked_r", "created_at", "batch_id"} <= event_columns
    assert "batch_id" in dispatch_columns
    assert "status" in board_columns
