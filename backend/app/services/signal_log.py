"""Persistent Telegram signal lifecycle log using the application's SQLite database."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.utils.database import get_connection
from app.services.signal_alerts import (
    LAGOS, banked_r, due_board_week, latest_board_boundary, r_multiple,
    week_score, weekly_metrics, weekly_r_bars,
)


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _parse(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def record_signal_delivery(trade_idea_id: int, chat_id: int, message_id: int) -> None:
    with get_connection() as db:
        row = db.execute("SELECT * FROM trade_ideas WHERE id=?", (trade_idea_id,)).fetchone()
        if not row:
            return
        item = dict(row)
        entry = (float(item["entry_zone_low"]) + float(item["entry_zone_high"])) / 2
        db.execute("""INSERT OR IGNORE INTO signals
            (trade_idea_id,pair,side,timeframe,setup_type,entry,stop_loss,tp1,tp2,opened_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", (
            trade_idea_id, item["symbol"], item["direction"].upper(), item["timeframe"],
            item.get("setup_family") or "trend", entry, item["stop_loss"],
            item["take_profit_1"], item["take_profit_2"], _now()))
        signal = db.execute("SELECT id FROM signals WHERE trade_idea_id=?", (trade_idea_id,)).fetchone()
        if signal:
            db.execute("UPDATE signals SET telegram_message_id=COALESCE(telegram_message_id, ?) WHERE id=?",
                       (message_id, signal["id"]))
            db.execute("INSERT OR IGNORE INTO signal_telegram_messages(signal_id,chat_id,message_id) VALUES(?,?,?)",
                       (signal["id"], str(chat_id), message_id))


def trade_idea_id_for(idea) -> int | None:
    from app.services.alert_dedupe import setup_fingerprint
    with get_connection() as db:
        row = db.execute("SELECT id FROM trade_ideas WHERE signal_fingerprint=? ORDER BY id DESC LIMIT 1",
                         (setup_fingerprint(idea),)).fetchone()
    return int(row["id"]) if row else None


def _target_r(entry: float, stop: float, target: float, side: str) -> float:
    return r_multiple(entry, stop, target, side)


def sync_signal_outcome(trade_idea_id: int, outcome: dict, batch_id: str) -> None:
    with get_connection() as db:
        row = db.execute("""SELECT s.*,t.status AS original_status,t.setup_family
            FROM signals s JOIN trade_ideas t ON t.id=s.trade_idea_id WHERE s.trade_idea_id=?""",
            (trade_idea_id,)).fetchone()
        if not row:
            return
        entry, stop, side = float(row["entry"]), float(row["stop_loss"]), row["side"]
        status = str(outcome.get("status") or "")
        event_at = outcome.get("outcome_checked_at") or _now()
        partial = bool(outcome.get("tp1_hit_at"))
        for key, target_col, time_col in (("TP1", "tp1", "tp1_hit_at"), ("TP2", "tp2", "tp2_hit_at")):
            at = outcome.get(time_col)
            if at:
                raw_r = _target_r(entry, stop, float(row[target_col]), side)
                db.execute("""INSERT OR IGNORE INTO signal_events
                    (signal_id,event_type,price,r_multiple,banked_r,created_at,batch_id)
                    VALUES(?,?,?,?,?,?,?)""", (row["id"], key, row[target_col], raw_r,
                    banked_r(entry, stop, row[target_col], side, 0.5), at, batch_id))
        if outcome.get("sl_hit_at"):
            runner = partial
            exit_price = entry if status == "BREAK_EVEN" else stop
            raw_r = _target_r(entry, stop, exit_price, side)
            banked = banked_r(entry, stop, exit_price, side, 0.5 if runner else 1.0)
            db.execute("""INSERT OR IGNORE INTO signal_events
                (signal_id,event_type,price,r_multiple,banked_r,created_at,batch_id)
                VALUES(?,?,?,?,?,?,?)""", (row["id"], "STOP", exit_price, raw_r, banked, outcome["sl_hit_at"], batch_id))
        expiry_at = outcome.get("signal_log_expired_at")
        expiry_price = outcome.get("signal_log_expiry_price")
        if expiry_at and expiry_price is not None:
            opened_position = bool(outcome.get("entry_triggered_at"))
            remaining = 0.5 if partial else 1.0
            raw_r = _target_r(entry, stop, float(expiry_price), side) if opened_position else 0.0
            db.execute("""INSERT OR IGNORE INTO signal_events
                (signal_id,event_type,price,r_multiple,banked_r,created_at,batch_id)
                VALUES(?,?,?,?,?,?,?)""", (row["id"], "EXPIRED", expiry_price,
                raw_r if opened_position else None,
                banked_r(entry, stop, float(expiry_price), side, remaining) if opened_position else 0.0,
                expiry_at, batch_id))
        events = db.execute("SELECT event_type,banked_r FROM signal_events WHERE signal_id=?", (row["id"],)).fetchall()
        tps_hit = sum(item["event_type"] in {"TP1", "TP2", "TP3"} for item in events)
        realized = sum(float(item["banked_r"] or 0) for item in events)
        closed = status in {"TP2_HIT", "SL_HIT", "CLOSED_AFTER_TP1", "BREAK_EVEN"} or bool(expiry_at)
        close_reason = (
            "TP_FINAL" if status == "TP2_HIT" else
            "STOP_AFTER_TP" if status in {"CLOSED_AFTER_TP1", "BREAK_EVEN"} else
            "STOP" if status == "SL_HIT" else "EXPIRED" if expiry_at else None
        )
        closed_at = outcome.get("closed_at") if status in {"TP2_HIT", "SL_HIT", "CLOSED_AFTER_TP1", "BREAK_EVEN"} else expiry_at
        db.execute("""UPDATE signals SET tps_hit=?,realized_r=?,status=?,closed_at=?,close_reason=? WHERE id=?""",
                   (tps_hit, realized, "CLOSED" if closed else "OPEN", closed_at, close_reason, row["id"]))


def pending_signal_events(limit: int = 500) -> list[dict]:
    with get_connection() as db:
        rows = db.execute("""SELECT e.*,s.pair,s.side,s.timeframe,s.entry,s.stop_loss,s.tp1,s.tp2,s.tp3,
            s.opened_at,s.realized_r,s.tps_hit,s.telegram_message_id,m.chat_id,m.message_id
            FROM signal_events e JOIN signals s ON s.id=e.signal_id
            JOIN signal_telegram_messages m ON m.signal_id=s.id
            LEFT JOIN signal_event_deliveries d ON d.event_id=e.id AND d.chat_id=m.chat_id
            WHERE d.event_id IS NULL ORDER BY e.created_at,e.id LIMIT ?""", (limit,)).fetchall()
        return [dict(row) for row in rows]


def mark_signal_events_delivered(events: list[dict], chat_id: str) -> None:
    with get_connection() as db:
        db.executemany("INSERT OR IGNORE INTO signal_event_deliveries(event_id,chat_id,delivered_at) VALUES(?,?,?)",
                       [(event["id"], str(chat_id), _now()) for event in events])


def _closed_rows_between(db, start: datetime, cutoff: datetime) -> list[dict]:
    start_utc = start.astimezone(UTC).isoformat()
    cutoff_utc = cutoff.astimezone(UTC).isoformat()
    return [dict(row) for row in db.execute("""SELECT pair,side,realized_r,closed_at,status FROM signals
        WHERE status='CLOSED' AND julianday(closed_at)>=julianday(?) AND julianday(closed_at)<julianday(?)
        ORDER BY closed_at""", (start_utc, cutoff_utc)).fetchall()]


def _stats_between(db, start: datetime, cutoff: datetime) -> dict:
    start_utc, cutoff_utc = start.astimezone(UTC).isoformat(), cutoff.astimezone(UTC).isoformat()
    signals = [dict(row) for row in db.execute("""SELECT pair,side,status,opened_at,closed_at,realized_r FROM signals
        WHERE julianday(opened_at)>=julianday(?) AND julianday(opened_at)<julianday(?)""",
        (start_utc, cutoff_utc)).fetchall()]
    for row in signals:
        closed_before_cutoff = row["status"] == "CLOSED" and row.get("closed_at") and _parse(row["closed_at"]) < cutoff
        row["status"] = "CLOSED" if closed_before_cutoff else "OPEN"
    closed = _closed_rows_between(db, start, cutoff)
    result = weekly_metrics(signals, closed)
    result["period_start"] = start
    result["period_end"] = cutoff
    weeks = []
    period_end = cutoff
    for _ in range(4):
        period_start = period_end - timedelta(days=7)
        weeks.append({"net_r": sum(float(row["realized_r"] or 0) for row in _closed_rows_between(db, period_start, period_end))})
        period_end = period_start
    result["last4"] = weekly_r_bars(weeks)
    return result


def this_week_scoreboard(now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    local = now.astimezone(LAGOS)
    start = latest_board_boundary(local)
    with get_connection() as db:
        return _stats_between(db, start, local)


def weekly_scoreboard(now: datetime | None = None) -> tuple[str, dict] | None:
    now = now or datetime.now(UTC)
    with get_connection() as db:
        prior = db.execute("SELECT value FROM signal_log_state WHERE key='scoreboard_week'").fetchone()
        due = due_board_week(now, prior["value"] if prior else None)
        if due is None:
            return None
        start, cutoff = due
        week_key = cutoff.isoformat()
        if prior and prior["value"] == week_key:
            return None
        return week_key, _stats_between(db, start, cutoff)


def mark_scoreboard_sent(week_key: str) -> None:
    with get_connection() as db:
        db.execute("INSERT INTO signal_log_state(key,value) VALUES('scoreboard_week',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (week_key,))


def delivered_board_chats(week_key: str) -> set[str]:
    with get_connection() as db:
        return {str(row["chat_id"]) for row in db.execute(
            "SELECT chat_id FROM signal_board_deliveries WHERE week_key=?", (week_key,)).fetchall()}


def mark_board_chat_delivered(week_key: str, chat_id: int | str) -> None:
    with get_connection() as db:
        db.execute("INSERT OR IGNORE INTO signal_board_deliveries(week_key,chat_id,delivered_at) VALUES(?,?,?)",
                   (week_key, str(chat_id), _now()))

