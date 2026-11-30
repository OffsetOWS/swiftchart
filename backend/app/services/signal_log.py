"""SQLite signal history and weekly statistics derived from canonical fills."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import math

from app.services.signal_alerts import LAGOS, latest_board_boundary, r_multiple, weekly_r_bars
from app.utils.database import get_connection


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def ensure_signal(connection, trade_id: int) -> int | None:
    trade = connection.execute("SELECT * FROM trade_ideas WHERE id=?", (trade_id,)).fetchone()
    dispatch = connection.execute("SELECT id FROM telegram_dispatches WHERE trade_idea_id=?", (trade_id,)).fetchone()
    if not trade or not dispatch:
        return None
    row = dict(trade)
    entry = (float(row["entry_zone_low"]) + float(row["entry_zone_high"])) / 2
    connection.execute("""INSERT OR IGNORE INTO signals
        (trade_idea_id,pair,side,timeframe,setup_type,entry,stop_loss,tp1,tp2,tp3,opened_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (
        trade_id, row["symbol"], row["direction"].upper(), row["timeframe"],
        row.get("setup_family") or "trend", entry, row["stop_loss"],
        row["take_profit_1"], row["take_profit_2"], None,
        row.get("created_at") or _now(),
    ))
    signal = connection.execute("SELECT id FROM signals WHERE trade_idea_id=?", (trade_id,)).fetchone()
    return int(signal["id"]) if signal else None


def record_signal_delivery(trade_id: int, chat_id: int, message_id: int, sent_at=None) -> None:
    if not message_id:
        return
    with get_connection() as connection:
        signal_id = ensure_signal(connection, trade_id)
        if signal_id is None:
            return
        signal = connection.execute("SELECT opened_at,telegram_message_id FROM signals WHERE id=?", (signal_id,)).fetchone()
        if signal["telegram_message_id"] is None:
            sent_time = sent_at.isoformat() if isinstance(sent_at, datetime) else sent_at
            connection.execute("UPDATE signals SET telegram_message_id=?,opened_at=COALESCE(?,opened_at) WHERE id=?",
                               (message_id, sent_time, signal_id))
        connection.execute("INSERT OR IGNORE INTO signal_telegram_messages(signal_id,chat_id,message_id) VALUES(?,?,?)",
                           (signal_id, str(chat_id), message_id))
        dispatch = connection.execute("SELECT id FROM telegram_dispatches WHERE trade_idea_id=?", (trade_id,)).fetchone()
        if dispatch:
            connection.execute("""INSERT OR IGNORE INTO telegram_dispatch_event_recipients(event_id,original_recipient_id)
                SELECT e.id,r.id FROM telegram_dispatch_events e
                JOIN telegram_dispatch_recipients r ON r.dispatch_id=e.dispatch_id
                WHERE e.dispatch_id=? AND r.chat_id=? AND r.status='SENT' AND r.telegram_message_id IS NOT NULL
                AND datetime(r.sent_at)<=datetime(e.event_at)
                AND NOT EXISTS(SELECT 1 FROM telegram_dispatch_event_recipients er WHERE er.event_id=e.id AND er.original_recipient_id=r.id)""",
                (dispatch["id"], str(chat_id)))


def sync_signal_outcome(connection, trade_id: int, outcome: dict, batch_id: str) -> None:
    signal_id = ensure_signal(connection, trade_id)
    if signal_id is None:
        return
    trade = dict(connection.execute("SELECT * FROM trade_ideas WHERE id=?", (trade_id,)).fetchone())
    entry = (float(trade["entry_zone_low"]) + float(trade["entry_zone_high"])) / 2
    stop, side = float(trade["stop_loss"]), str(trade["direction"]).upper()
    fills = (outcome.get("tracking_evidence") or {}).get("fills", [])
    aliases = {"RUNNER_STOP": "STOP", "STOP": "STOP", "TIME_EXIT": "EXPIRED"}
    for fill in fills:
        try:
            price, quantity = float(fill["price"]), float(fill["quantity"])
        except (KeyError, TypeError, ValueError):
            continue
        if (not math.isfinite(price) or price <= 0 or not math.isfinite(quantity)
                or quantity <= 0 or quantity > 1):
            continue
        kind = fill.get("kind")
        if not kind:
            continue
        raw_r = r_multiple(entry, stop, price, side)
        event_type = aliases.get(kind, kind)
        connection.execute("""INSERT INTO signal_events(signal_id,event_type,price,r_multiple,banked_r,created_at,batch_id)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(signal_id,event_type) DO UPDATE SET
            price=excluded.price,r_multiple=excluded.r_multiple,banked_r=excluded.banked_r,
            created_at=excluded.created_at,batch_id=COALESCE(signal_events.batch_id,excluded.batch_id)
            WHERE NOT EXISTS(SELECT 1 FROM signal_event_deliveries d WHERE d.event_id=signal_events.id)""", (
            signal_id, event_type, price, raw_r, raw_r * quantity,
            fill.get("candle_close_at") or outcome.get("closed_at") or _now(), batch_id,
        ))
    if outcome.get("status") == "EXPIRED" and outcome.get("result") == "NO_ENTRY":
        expiry_at = outcome.get("expired_at") or outcome.get("outcome_checked_at") or _now()
        connection.execute("""INSERT OR IGNORE INTO signal_events
            (signal_id,event_type,price,r_multiple,banked_r,created_at,batch_id)
            VALUES(?,'EXPIRED',NULL,NULL,0,?,?)""", (signal_id, expiry_at, batch_id))

    events = connection.execute("SELECT event_type,banked_r FROM signal_events WHERE signal_id=?", (signal_id,)).fetchall()
    realized = sum(float(event["banked_r"] or 0) for event in events)
    tps = sum(event["event_type"] in {"TP1", "TP2", "TP3"} for event in events)
    status = str(outcome.get("status") or "")
    no_entry_expired = status == "EXPIRED" and outcome.get("result") == "NO_ENTRY"
    closed = status in {"TP2_HIT", "SL_HIT", "CLOSED_AFTER_TP1", "BREAK_EVEN", "TIME_EXIT"} or no_entry_expired
    if status == "TP2_HIT":
        reason = "TP_FINAL"
    elif status in {"SL_HIT", "CLOSED_AFTER_TP1", "BREAK_EVEN"}:
        reason = "STOP_AFTER_TP" if tps else "STOP"
    elif closed:
        reason = "EXPIRED"
    else:
        reason = None
    closed_at = outcome.get("closed_at") or (outcome.get("expired_at") if no_entry_expired else None)
    connection.execute("""UPDATE signals SET status=?,close_reason=?,closed_at=?,tps_hit=?,realized_r=?
        WHERE id=?""", ("CLOSED" if closed else "OPEN", reason, closed_at, tps, realized, signal_id))


def mark_signal_event_delivered(event_ids: list[int], chat_id: int) -> None:
    if not event_ids:
        return
    with get_connection() as connection:
        connection.executemany("INSERT OR IGNORE INTO signal_event_deliveries(event_id,chat_id,delivered_at) VALUES(?,?,?)",
                               [(event_id, str(chat_id), _now()) for event_id in event_ids])


def _closed_rows(connection, start: datetime, end: datetime) -> list[dict]:
    return [dict(row) for row in connection.execute("""SELECT pair,side,realized_r,closed_at,status FROM signals
        WHERE status='CLOSED' AND julianday(closed_at)>=julianday(?) AND julianday(closed_at)<julianday(?)
        ORDER BY closed_at""", (_iso(start), _iso(end))).fetchall()]


def _metrics(connection, start: datetime, end: datetime) -> dict:
    signals = [dict(row) for row in connection.execute("""SELECT pair,side,status,opened_at,closed_at,realized_r FROM signals
        WHERE julianday(opened_at)>=julianday(?) AND julianday(opened_at)<julianday(?)""",
        (_iso(start), _iso(end))).fetchall()]
    for signal in signals:
        if signal["status"] == "CLOSED" and signal.get("closed_at") and datetime.fromisoformat(signal["closed_at"].replace("Z", "+00:00")) >= end:
            signal["status"] = "OPEN"
    closed = _closed_rows(connection, start, end)
    values = [float(row["realized_r"] or 0) for row in closed]
    wins = sum(value > 0 for value in values)
    losses = sum(value < 0 for value in values)
    streak = longest = 0
    for value in values:
        if value > 0:
            streak += 1
            longest = max(longest, streak)
        else:
            streak = 0
    best = max(closed, key=lambda row: float(row["realized_r"] or 0), default=None)
    return {"signals": len(signals), "wins": wins, "losses": losses,
            "open": sum(row["status"] == "OPEN" for row in signals), "closed": len(closed),
            "win_rate": 100 * wins / len(closed) if closed else 0,
            "net_r": sum(values), "best_call": best, "longest_streak": longest}


def _with_last4(connection, stats: dict, start: datetime, end: datetime, *, preview: bool) -> dict:
    weeks = []
    first = start - timedelta(days=21)
    for index in range(4):
        week_start = first + timedelta(days=7 * index)
        week_end = min(week_start + timedelta(days=7), end) if preview and index == 3 else week_start + timedelta(days=7)
        if index == 3:
            # The newest trend row is the exact same closed-trade window used
            # for the board header. Reuse its computed total to keep the two
            # views reconciled at the Sunday 20:00 board boundary.
            net_r = float(stats["net_r"])
        else:
            closed = _closed_rows(connection, week_start, week_end)
            net_r = sum(float(row["realized_r"] or 0) for row in closed)
        weeks.append({"start": week_start, "net_r": net_r})
    stats["last4"] = weekly_r_bars(weeks)
    stats["period_start"], stats["period_end"] = start, end
    return stats


def this_week_scoreboard(now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    start = latest_board_boundary(local)
    with get_connection() as connection:
        return _with_last4(connection, _metrics(connection, start, local), start, local, preview=True)


def weekly_scoreboard(now: datetime | None = None) -> tuple[str, dict] | None:
    now = now or datetime.now(UTC)
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    end = latest_board_boundary(local)
    on_boundary = local.weekday() == 6 and local >= local.replace(hour=20, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=7)
    with get_connection() as connection:
        previous = connection.execute("SELECT value FROM signal_log_state WHERE key='scoreboard_week'").fetchone()
        if not on_boundary and not previous:
            return None
        if previous:
            posted = datetime.fromisoformat(previous["value"])
            posted = posted.astimezone(LAGOS) if posted.tzinfo else posted.replace(tzinfo=LAGOS)
            if posted >= end:
                return None
        week_key = end.isoformat()
        stats = _with_last4(connection, _metrics(connection, start, end), start, end, preview=False)
        return week_key, stats


def mark_scoreboard_sent(week_key: str) -> None:
    with get_connection() as connection:
        connection.execute("INSERT INTO signal_log_state(key,value) VALUES('scoreboard_week',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (week_key,))


def delivered_board_chats(week_key: str) -> set[str]:
    with get_connection() as connection:
        return {str(row["chat_id"]) for row in connection.execute("SELECT chat_id FROM signal_board_deliveries WHERE week_key=?", (week_key,)).fetchall()}


def claim_board_chat(week_key: str, chat_id: int | str) -> bool:
    """Reserve one board/chat delivery before Telegram send; uncertain sends are not duplicated."""
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute("""INSERT OR IGNORE INTO signal_board_deliveries
            (week_key,chat_id,delivered_at,status) VALUES(?,?,?,'ATTEMPTED')""",
            (week_key, str(chat_id), _now()))
        return cursor.rowcount == 1


def mark_board_chat_delivered(week_key: str, chat_id: int | str) -> None:
    with get_connection() as connection:
        connection.execute("""INSERT INTO signal_board_deliveries(week_key,chat_id,delivered_at,status)
            VALUES(?,?,?,'SENT') ON CONFLICT(week_key,chat_id) DO UPDATE SET
            delivered_at=excluded.delivered_at,status='SENT'""", (week_key, str(chat_id), _now()))
