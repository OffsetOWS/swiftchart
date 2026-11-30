from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

LAGOS = ZoneInfo("Africa/Lagos")
DIVIDER = "━━━━━━━━━━━━━━━"


def r_multiple(entry: float, stop: float, price: float, side: str) -> float:
    risk = abs(float(entry) - float(stop))
    if risk == 0:
        return 0.0
    direction = 1.0 if str(side).upper() == "LONG" else -1.0
    return direction * (float(price) - float(entry)) / risk


def signed_r(value: float) -> str:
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


def duration_text(opened_at: str | datetime, now: str | datetime) -> str:
    def parse(value):
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo else result.replace(tzinfo=UTC)

    minutes = max(0, int((parse(now) - parse(opened_at)).total_seconds() // 60))
    days, remainder = divmod(minutes, 1440)
    hours, minutes = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def progress_bar(tps_hit: int, total_tps: int = 2) -> str:
    total_tps = max(1, int(total_tps))
    filled = min(6, max(0, round(6 * min(total_tps, max(0, tps_hit)) / total_tps)))
    return "▰" * filled + "▱" * (6 - filled)


def _marker(side: str) -> str:
    return "🟢 LONG" if str(side).upper() == "LONG" else "🔴 SHORT"


def format_tp1(event: dict, now: datetime) -> str:
    total_tps = 3 if event.get("tp3") is not None else 2
    return (f"🎯 TP1 HIT · {display_pair(event['pair'])} {_marker(event['side'])}\n{DIVIDER}\n"
            f"💰 {signed_r(event['r_multiple'])} · half closed, {signed_r(event['banked_r'])} banked\n"
            f"⏱ {duration_text(event['opened_at'], now)} in trade\n\n"
            f"{progress_bar(1, total_tps)}  TP2 next → {event['tp2']}\n🛡 SL {event['stop_loss']}")


def format_final_tp(event: dict, week: dict, now: datetime) -> str:
    label = event.get("event_type", "TP2")
    label = "TP3" if label == "TP3" else "TP2"
    return (f"🔥 {label} SMASHED · {display_pair(event['pair'])} {_marker(event['side'])}\n{DIVIDER}\n"
            f"💰 {signed_r(event['r_multiple'])} · total banked {signed_r(event['realized_r'])}\n"
            f"⏱ {duration_text(event['opened_at'], now)} in trade\n\n"
            f"▰▰▰▰▰▰  Trade complete ✅\n"
            f"📊 This week: {week['wins']}W · {week['losses']}L · net {signed_r(week['net_r'])}")


def format_stop(event: dict, now: datetime) -> str:
    result = (f"TP1 banked earlier · net {signed_r(event['realized_r'])}"
              if event.get("tps_hit", 0) else signed_r(event["banked_r"]))
    return (f"🛑 STOPPED · {display_pair(event['pair'])} {_marker(event['side'])}\n{DIVIDER}\n"
            f"{result}\n⏱ {duration_text(event['opened_at'], now)} in trade")


def format_expiry(event: dict, now: datetime) -> str:
    result = ("No entry triggered · 0.0R" if event.get("no_entry")
              else f"Closed at market · net {signed_r(event['realized_r'])}")
    return (f"⌛ CLOSED AT 48H · {display_pair(event['pair'])} {_marker(event['side'])}\n{DIVIDER}\n"
            f"{result}\n⏱ 48h in trade")


def batch_target_message(events: list[dict], week: dict | None = None) -> str:
    grouped: dict[str, list[dict]] = {}
    for event in events:
        grouped.setdefault(display_pair(event["pair"]), []).append(event)
    lines = [f"⚡ {len(grouped)} TARGETS HIT", DIVIDER]
    total = 0.0
    for pair, group in grouped.items():
        group.sort(key=lambda item: int(str(item["event_type"])[2:]))
        target = "+".join(dict.fromkeys(item["event_type"] for item in group))
        pair_r = sum(float(item["banked_r"]) for item in group)
        lines.append(f"🎯 {pair}  {target}  {signed_r(pair_r)}")
        # The footer must reconcile to the rounded pair lines users can see.
        total += float(f"{pair_r:.1f}")
    lines.append(f"\n💰 Session total: {signed_r(total)}")
    if week is not None and any(item["event_type"] in {"TP2", "TP3"} for item in events):
        lines.append(f"📊 This week: {week['wins']}W · {week['losses']}L · net {signed_r(week['net_r'])}")
    return "\n".join(lines)


def latest_board_boundary(now: datetime) -> datetime:
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    days_since_sunday = (local.weekday() + 1) % 7
    boundary = (local - timedelta(days=days_since_sunday)).replace(hour=20, minute=0, second=0, microsecond=0)
    return boundary if local >= boundary else boundary - timedelta(days=7)


def due_board_week(now: datetime, last_posted_week: str | None = None) -> tuple[datetime, datetime] | None:
    local = now.astimezone(LAGOS) if now.tzinfo else now.replace(tzinfo=LAGOS)
    end = latest_board_boundary(local)
    on_boundary = local.weekday() == 6 and local >= local.replace(hour=20, minute=0, second=0, microsecond=0)
    if not last_posted_week and not on_boundary:
        return None
    if last_posted_week:
        posted = datetime.fromisoformat(last_posted_week)
        posted = posted.astimezone(LAGOS) if posted.tzinfo else posted.replace(tzinfo=LAGOS)
        if posted >= end:
            return None
    if not on_boundary and last_posted_week is None:
        return None
    return end - timedelta(days=7), end


def human_date(value: datetime) -> str:
    local = value.astimezone(LAGOS) if value.tzinfo else value.replace(tzinfo=LAGOS)
    return f"{local.strftime('%b')} {local.day:02d}"


def weekly_r_bars(weeks: list[dict]) -> list[dict]:
    largest = max((abs(float(week["net_r"])) for week in weeks), default=0.0)
    result = []
    for week in weeks:
        value = float(week["net_r"])
        filled = max(1, round(6 * abs(value) / largest)) if value and largest else 0
        blocks = ("▼" if value < 0 else "▰") * filled + "▱" * (6 - filled)
        result.append({"start": week["start"], "net_r": value, "bar": blocks})
    return result


def format_weekly_board(start: datetime, end: datetime, stats: dict, bot_link: str) -> str:
    best = stats.get("best_call")
    best_text = (f"{display_pair(best['pair'])} {best['side']} {signed_r(best['realized_r'])}"
                 if best else "—")
    streak = int(stats.get("longest_streak", 0))
    lines = [
        "🏆 SWIFTCHART WEEKLY BOARD",
        f"{human_date(start)} – {human_date(end)}",
        DIVIDER,
        f"📊 Signals: {stats['signals']}",
        f"✅ Wins: {stats['wins']}  ❌ Losses: {stats['losses']}  ⏳ Open: {stats['open']}",
        f"🎯 Win rate: {int(round(stats['win_rate']))}%",
        f"💰 Net: {signed_r(stats['net_r'])}",
    ]
    if stats["closed"] == 0:
        lines.append("No closed signals this week")
    lines.extend([f"\n🥇 Best call: {best_text}", f"🔥 Longest streak: {streak} {'win' if streak == 1 else 'wins'}"])
    lines.append("\n📈 Last 4 weeks")
    for week in stats.get("last4", []):
        lines.append(f"{human_date(week['start'])}  {signed_r(week['net_r'])} {week['bar']}")
    lines.extend([DIVIDER, f"📲 Follow live: {bot_link}"])
    return "\n".join(lines)
