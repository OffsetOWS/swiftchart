from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

LAGOS = ZoneInfo("Africa/Lagos")
DIVIDER = "━━━━━━━━━━━━━━━"


def r_multiple(entry: float, stop: float, price: float, side: str) -> float:
    risk = abs(float(entry) - float(stop))
    if not risk:
        return 0.0
    direction = 1.0 if str(side).upper() == "LONG" else -1.0
    return direction * (float(price) - float(entry)) / risk


def realized_r_from_fills(fills: list[dict]) -> float:
    return sum(banked_r(f["entry"], f["stop"], f["price"], f["side"], f["quantity"]) for f in fills)


def banked_r(entry: float, stop: float, price: float, side: str, quantity: float) -> float:
    return r_multiple(entry, stop, price, side) * float(quantity)


def duration_text(opened_at: str | datetime, now: str | datetime) -> str:
    def parse(value):
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo else result.replace(tzinfo=UTC)
    total = max(0, int((parse(now) - parse(opened_at)).total_seconds() // 60))
    days, rem = divmod(total, 1440)
    hours, minutes = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def progress_bar(tps_hit: int, total_tps: int = 2) -> str:
    total_tps = max(1, int(total_tps))
    filled = min(6, max(0, round(6 * min(total_tps, max(0, tps_hit)) / total_tps)))
    return "▰" * filled + "▱" * (6 - filled)


def _signed_r(value: float) -> str:
    return f"{float(value):+.1f}R".replace("-", "−")


def format_tp1(event: dict, now: datetime) -> str:
    marker = "🟢 LONG" if event["side"] == "LONG" else "🔴 SHORT"
    duration = duration_text(event["opened_at"], now)
    total_tps = 3 if event.get("tp3") is not None else 2
    bar = progress_bar(1, total_tps)
    return (f"🎯 TP1 HIT · {event['pair']} {marker}\n{DIVIDER}\n"
            f"💰 {_signed_r(event['r_multiple'])} · half closed, {_signed_r(event['banked_r'])} banked\n"
            f"⏱ {duration} in trade\n\n{bar}  TP2 next → {event['tp2']}\n🛡 SL {event['stop_loss']}")


def format_final_tp(event: dict, week: dict, now: datetime) -> str:
    marker = "🟢 LONG" if event["side"] == "LONG" else "🔴 SHORT"
    duration = duration_text(event["opened_at"], now)
    tp_label = "TP3" if event["event_type"] == "TP3" else "TP2"
    return (f"🔥 {tp_label} SMASHED · {event['pair']} {marker}\n{DIVIDER}\n"
            f"💰 {_signed_r(event['r_multiple'])} · total banked {_signed_r(event['realized_r'])}\n"
            f"⏱ {duration} in trade\n\n▰▰▰▰▰▰  Trade complete ✅\n"
            f"📊 This week: {week['wins']}W · {week['losses']}L · net {_signed_r(week['net_r'])}")


def format_stop(event: dict, now: datetime) -> str:
    marker = "🟢 LONG" if event["side"] == "LONG" else "🔴 SHORT"
    duration = duration_text(event["opened_at"], now)
    if event.get("tps_hit", 0):
        result = f"TP1 banked earlier · net {_signed_r(event['realized_r'])}"
    else:
        result = _signed_r(event["banked_r"])
    return f"🛑 STOPPED · {event['pair']} {marker}\n{DIVIDER}\n{result}\n⏱ {duration} in trade"


def format_expiry(event: dict, now: datetime) -> str:
    marker = "🟢 LONG" if event["side"] == "LONG" else "🔴 SHORT"
    duration = duration_text(event["opened_at"], now)
    result = ("No entry triggered · 0.0R" if event.get("r_multiple") is None
              else f"Closed at market · net {_signed_r(event['realized_r'])}")
    return (f"⌛ CLOSED AT 48H · {event['pair']} {marker}\n{DIVIDER}\n"
            f"{result}\n⏱ {duration} in trade")


def batch_target_message(events: list[dict], week: dict | None = None) -> str:
    """Render TP events from one evaluator run; collapse multiple targets per signal."""
    by_signal: dict[int, list[dict]] = {}
    for event in events:
        by_signal.setdefault(int(event["signal_id"]), []).append(event)
    lines = [f"⚡ {len(events)} TARGETS HIT", DIVIDER]
    total_banked = 0.0
    for signal_id, group in by_signal.items():
        group.sort(key=lambda event: int(event["event_type"][2:]))
        last = group[-1]
        target = "+".join(item["event_type"] for item in group)
        lines.append(f"🎯 {last['pair']}  {target}  {_signed_r(last['r_multiple'])}")
        total_banked += sum(float(item["banked_r"]) for item in group)
    lines.append(f"\n💰 Session total: {_signed_r(total_banked)}")
    if week is not None and any(event["event_type"] in {"TP2", "TP3"} for event in events):
        lines.append(f"📊 This week: {week['wins']}W · {week['losses']}L · net {_signed_r(week['net_r'])}")
    return "\n".join(lines)


def week_bounds(now: datetime) -> tuple[datetime, datetime, datetime]:
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    cutoff = monday + timedelta(days=6, hours=20)
    return monday, min(local, cutoff), cutoff


def due_board_week(now: datetime, last_posted_week: str | None = None) -> tuple[datetime, datetime] | None:
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    this_cutoff = monday + timedelta(days=6, hours=20)
    if local >= this_cutoff:
        start = monday
    elif last_posted_week:
        previous = datetime.fromisoformat(last_posted_week)
        previous = previous.astimezone(LAGOS) if previous.tzinfo else previous.replace(tzinfo=LAGOS)
        start = previous + timedelta(days=7)
        if start + timedelta(days=6, hours=20) > local:
            return None
    else:
        return None
    return (start, start + timedelta(days=6, hours=20))


def week_score(rows: list[dict]) -> dict:
    values = [float(row["realized_r"] or 0) for row in rows]
    return {"wins": sum(value > 0 for value in values), "losses": sum(value < 0 for value in values), "net_r": sum(values)}

