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


def display_pair(pair: str) -> str:
    value = str(pair).upper().split(":", 1)[0].replace(".P", "")
    value = value.replace("-", "").replace("_", "")
    if "/" in value:
        base, quote = value.split("/", 1)
        return f"{base}/{quote}"
    for quote in ("USDT", "USDC", "BUSD", "USD", "BTC", "ETH", "EUR", "GBP"):
        if value.endswith(quote) and len(value) > len(quote):
            return f"{value[:-len(quote)]}/{quote}"
    return value


def format_tp1(event: dict, now: datetime) -> str:
    marker = "🟢 LONG" if event["side"] == "LONG" else "🔴 SHORT"
    duration = duration_text(event["opened_at"], now)
    total_tps = 3 if event.get("tp3") is not None else 2
    bar = progress_bar(1, total_tps)
    return (f"🎯 TP1 HIT · {display_pair(event['pair'])} {marker}\n{DIVIDER}\n"
            f"💰 {_signed_r(event['r_multiple'])} · half closed, {_signed_r(event['banked_r'])} banked\n"
            f"⏱ {duration} in trade\n\n{bar}  TP2 next → {event['tp2']}\n🛡 SL {event['stop_loss']}")


def format_final_tp(event: dict, week: dict, now: datetime) -> str:
    marker = "🟢 LONG" if event["side"] == "LONG" else "🔴 SHORT"
    duration = duration_text(event["opened_at"], now)
    tp_label = "TP3" if event["event_type"] == "TP3" else "TP2"
    return (f"🔥 {tp_label} SMASHED · {display_pair(event['pair'])} {marker}\n{DIVIDER}\n"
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
    return f"🛑 STOPPED · {display_pair(event['pair'])} {marker}\n{DIVIDER}\n{result}\n⏱ {duration} in trade"


def format_expiry(event: dict, now: datetime) -> str:
    marker = "🟢 LONG" if event["side"] == "LONG" else "🔴 SHORT"
    result = ("No entry triggered · 0.0R" if event.get("r_multiple") is None
              else f"Closed at market · net {_signed_r(event['realized_r'])}")
    return (f"⌛ CLOSED AT 48H · {display_pair(event['pair'])} {marker}\n{DIVIDER}\n"
            f"{result}\n⏱ 48h in trade")


def batch_target_message(events: list[dict], week: dict | None = None) -> str:
    """Render one line per pair; each line is banked R for that evaluator run."""
    by_pair: dict[str, list[dict]] = {}
    for event in events:
        by_pair.setdefault(display_pair(event["pair"]), []).append(event)
    lines = [f"⚡ {len(by_pair)} TARGETS HIT", DIVIDER]
    total_banked = 0.0
    for pair, group in by_pair.items():
        group.sort(key=lambda event: int(event["event_type"][2:]))
        target = "+".join(dict.fromkeys(item["event_type"] for item in group))
        pair_banked = sum(float(item["banked_r"]) for item in group)
        lines.append(f"🎯 {pair}  {target}  {_signed_r(pair_banked)}")
        total_banked += pair_banked
    lines.append(f"\n💰 Session total: {_signed_r(total_banked)}")
    if week is not None and any(event["event_type"] in {"TP2", "TP3"} for event in events):
        lines.append(f"📊 This week: {week['wins']}W · {week['losses']}L · net {_signed_r(week['net_r'])}")
    return "\n".join(lines)


def latest_board_boundary(now: datetime) -> datetime:
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    days_since_sunday = (local.weekday() + 1) % 7
    boundary = (local - timedelta(days=days_since_sunday)).replace(hour=20, minute=0, second=0, microsecond=0)
    if local < boundary:
        boundary -= timedelta(days=7)
    return boundary


def week_bounds(now: datetime) -> tuple[datetime, datetime, datetime]:
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    start = latest_board_boundary(local)
    end = start + timedelta(days=7)
    return start, min(local, end), end


def due_board_week(now: datetime, last_posted_week: str | None = None) -> tuple[datetime, datetime] | None:
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    end = latest_board_boundary(local)
    scheduled_today = local.replace(hour=20, minute=0, second=0, microsecond=0)
    at_scheduled_boundary = local.weekday() == 6 and local >= scheduled_today
    if not last_posted_week and not at_scheduled_boundary:
        return None
    if last_posted_week:
        posted = datetime.fromisoformat(last_posted_week)
        posted = posted.astimezone(LAGOS) if posted.tzinfo else posted.replace(tzinfo=LAGOS)
        if posted >= end:
            return None
    if not at_scheduled_boundary and not last_posted_week:
        return None
    return end - timedelta(days=7), end


def week_score(rows: list[dict]) -> dict:
    closed = [row for row in rows if row.get("status", "CLOSED") == "CLOSED"]
    values = [float(row["realized_r"] or 0) for row in closed]
    return {"wins": sum(value > 0 for value in values), "losses": sum(value < 0 for value in values), "net_r": sum(values)}


def weekly_metrics(signals: list[dict], closed: list[dict]) -> dict:
    values = [float(row["realized_r"] or 0) for row in closed if row.get("status", "CLOSED") == "CLOSED"]
    ordered = sorted(closed, key=lambda row: str(row.get("closed_at") or ""))
    longest = streak = 0
    for row in ordered:
        if float(row.get("realized_r") or 0) > 0:
            streak += 1
            longest = max(longest, streak)
        else:
            streak = 0
    wins = sum(value > 0 for value in values)
    losses = sum(value < 0 for value in values)
    best = max(closed, key=lambda row: float(row.get("realized_r") or 0), default=None)
    return {
        "signals": len(signals),
        "wins": wins,
        "losses": losses,
        "open": sum(row.get("status") == "OPEN" for row in signals),
        "closed": len(values),
        "win_rate": round(100 * wins / len(values), 1) if values else 0.0,
        "net_r": sum(values),
        "best_call": best,
        "longest_streak": longest,
    }


def weekly_r_bars(weeks: list[dict]) -> list[dict]:
    largest = max((abs(float(week["net_r"])) for week in weeks), default=0.0)
    result = []
    for index, week in enumerate(weeks, start=1):
        value = float(week["net_r"])
        filled = max(1, round(6 * abs(value) / largest)) if value and largest else 0
        result.append({"label": f"W{index}", "net_r": value,
                       "bar": "▰" * filled + "▱" * (6 - filled)})
    return result


def human_date(value: datetime) -> str:
    local = value.astimezone(LAGOS) if value.tzinfo else value.replace(tzinfo=LAGOS)
    return f"{local.strftime('%b')} {local.day}"


def format_weekly_board(start: datetime, end: datetime, stats: dict, bot_link: str) -> str:
    best = stats.get("best_call")
    best_text = (f"{display_pair(best['pair'])} {best['side']} {_signed_r(best['realized_r'])}"
                 if best else "—")
    lines = [
        "🏆 SWIFTCHART WEEKLY BOARD",
        f"{human_date(start)} – {human_date(end)}",
        DIVIDER,
        f"📊 Signals: {stats['signals']}",
        f"✅ Wins: {stats['wins']}  ❌ Losses: {stats['losses']}  ⏳ Open: {stats['open']}",
        f"🎯 Win rate: {stats['win_rate']:.1f}%",
        f"💰 Net: {_signed_r(stats['net_r'])}",
    ]
    if stats["closed"] == 0:
        lines.append("No closed signals this week")
    lines.extend([f"\n🥇 Best call: {best_text}", f"🔥 Longest streak: {stats['longest_streak']} wins"])
    lines.append("\n📈 Last 4 weeks")
    for week in stats.get("last4", []):
        lines.append(f"{week['label']} {_signed_r(week['net_r'])} {week['bar']}")
    lines.extend([DIVIDER, f"📲 Follow live: {bot_link}"])
    return "\n".join(lines)

