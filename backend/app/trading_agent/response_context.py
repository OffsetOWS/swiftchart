from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any, Callable

from pydantic import BaseModel

from app.forex.config import SUPPORTED_FOREX_PAIRS
from app.forex.market_data import forex_market_is_open
from app.trading_agent.grok import GrokContext
from app.trading_agent.scope import ALLOWED_CRYPTO_ASSETS
from app.trading_agent.tools import SwiftChartReadOnlyTools


FULL_ANALYSIS_PATTERN = re.compile(
    r"\b(?:(full|detailed|comprehensive|deep)\s+(analysis|report|breakdown)|show everything|all details)\b",
    re.I,
)
VALID_SIGNAL_STATUSES = frozenset({"PENDING_ENTRY", "OPEN", "TP1_HIT_TP2_RUNNING"})
NO_ENTRY_DECISIONS = frozenset({"WAIT", "WAIT_FOR_RETEST", "WAIT_FOR_REJECTION", "NO_TRADE"})
INACTIVE_ZONE_STATES = frozenset({"INVALIDATED", "EXPIRED", "BROKEN"})
BUY_REQUEST_PATTERN = re.compile(r"\b(?:buy|long|bullish)\b", re.I)
SELL_REQUEST_PATTERN = re.compile(r"\b(?:sell|short|bearish)\b", re.I)


def _dict(value: Any) -> dict[str, Any]:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _number(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def _price(value: Any, symbol: str | None = None) -> str:
    number = _number(value)
    if number is None:
        return "unavailable"
    if symbol == "XAUUSD":
        return f"{number:.2f}"
    return f"{number:.8f}".rstrip("0").rstrip(".")


def _requested_side(message: str) -> str | None:
    buy = bool(BUY_REQUEST_PATTERN.search(message or ""))
    sell = bool(SELL_REQUEST_PATTERN.search(message or ""))
    if buy == sell:
        return None
    return "BUY" if buy else "SELL"


def _zone_distance(price: float, low: float, high: float) -> float:
    if low <= price <= high:
        return 0.0
    return low - price if price < low else price - high


def _zone_location(price: float, low: float, high: float, *, near_percent: float) -> str:
    if low <= price <= high:
        return "inside"
    threshold = price * near_percent
    if _zone_distance(price, low, high) <= threshold:
        return "near"
    return "above" if low > price else "below"


def _active_zones(snapshot: dict[str, Any], key: str) -> list[tuple[dict[str, Any], float, float]]:
    result: list[tuple[dict[str, Any], float, float]] = []
    for raw in _list(snapshot.get(key)):
        zone = _dict(raw)
        low, high = _number(zone.get("low")), _number(zone.get("high"))
        state = str(zone.get("state") or "ACTIVE").upper()
        if low and high and low <= high and state not in INACTIVE_ZONE_STATES:
            result.append((zone, low, high))
    return result


def detect_market(message: str) -> tuple[str, str] | None:
    if re.search(r"\b(gold|xau(?:usd)?)\b", (message or "").lower()) and "XAUUSD" in SUPPORTED_FOREX_PAIRS:
        return "forex", "XAUUSD"
    compact = re.sub(r"[^A-Z0-9]", "", (message or "").upper())
    for symbol in sorted(SUPPORTED_FOREX_PAIRS, key=len, reverse=True):
        if symbol in compact:
            return "forex", symbol
    for asset in sorted(ALLOWED_CRYPTO_ASSETS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(asset)}(?:USDT|USD)?\b", (message or "").upper()):
            return "crypto", asset
    return None


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def _signal_dicts(payload: dict[str, Any], market_type: str) -> list[dict[str, Any]]:
    keys = ("signals",) if market_type == "forex" else ("ideas", "pending_setups")
    result: list[dict[str, Any]] = []
    for key in keys:
        for item in _list(payload.get(key)):
            normalized = _dict(item)
            if normalized:
                result.append(normalized)
    return result


def _signal_levels(signal: dict[str, Any]) -> dict[str, Any]:
    zone = signal.get("entry_zone")
    if isinstance(zone, (list, tuple)) and len(zone) >= 2:
        entry_low, entry_high = zone[0], zone[1]
    else:
        entry_low = signal.get("entry_low") or signal.get("entry_zone_low")
        entry_high = signal.get("entry_high") or signal.get("entry_zone_high")
    return {
        "entry_low": _number(entry_low),
        "entry_high": _number(entry_high),
        "stop_loss": _number(signal.get("stop_loss") or signal.get("sl")),
        "tp1": _number(signal.get("take_profit_1") or signal.get("tp1")),
        "tp2": _number(signal.get("take_profit_2") or signal.get("tp2")),
    }


def _order_type(signal: dict[str, Any], snapshot: dict[str, Any]) -> str | None:
    explicit = str(signal.get("order_type") or signal.get("entry_type") or "").upper().replace(" ", "_")
    if explicit in {"BUY_LIMIT", "SELL_LIMIT", "MARKET"}:
        return explicit.replace("_", " ")
    levels = _signal_levels(signal)
    current = _number(snapshot.get("current_price") or signal.get("latest_price"))
    direction = str(signal.get("direction") or "").upper()
    if current is None or levels["entry_low"] is None or levels["entry_high"] is None:
        return None
    if direction in {"LONG", "BUY"} and current > levels["entry_high"]:
        return "BUY LIMIT"
    if direction in {"SHORT", "SELL"} and current < levels["entry_low"]:
        return "SELL LIMIT"
    return None


def _valid_plan(signal: dict[str, Any], snapshot: dict[str, Any], *, market_open: bool) -> bool:
    if not market_open:
        return False
    direction = str(signal.get("direction") or "").upper()
    status = str(signal.get("status") or signal.get("opportunity_status") or "PENDING_ENTRY").upper()
    decision = str(snapshot.get("decision") or signal.get("regime_trade_decision") or direction).upper()
    levels = _signal_levels(signal)
    expected = "LONG" if direction in {"LONG", "BUY"} else "SHORT" if direction in {"SHORT", "SELL"} else ""
    return bool(
        expected
        and status in VALID_SIGNAL_STATUSES
        and decision not in NO_ENTRY_DECISIONS
        and (decision in {expected, "TRADE_ALLOWED"} or not snapshot.get("decision"))
        and _order_type(signal, snapshot)
        and all(levels.values())
    )


def _watch_plan(
    snapshot: dict[str, Any],
    *,
    symbol: str,
    requested_side: str | None,
    near_percent: float,
) -> dict[str, Any] | None:
    """Build a non-executable opportunity only from existing SwiftChart zones and levels."""
    bias = str(snapshot.get("bias") or "").upper()
    htf = str(snapshot.get("htf_context") or "").upper()
    if requested_side is None and (
        bias not in {"BULLISH", "BEARISH"}
        or (htf in {"BULLISH", "BEARISH"} and htf != bias)
    ):
        return None
    side = requested_side or ("BUY" if bias == "BULLISH" else "SELL")
    candidates = _active_zones(snapshot, "buy_zones" if side == "BUY" else "sell_zones")
    if not candidates:
        return None
    price = _number(snapshot.get("current_price"))
    if price is None:
        return None
    # Demand should be at/below price and supply at/above price. Reject stale zones
    # sitting on the contradictory side unless they are within the configured near band.
    threshold = price * near_percent
    candidates = [
        item for item in candidates
        if (side == "BUY" and item[1] <= price + threshold)
        or (side == "SELL" and item[2] >= price - threshold)
    ]
    if not candidates:
        return None
    zone, low, high = min(candidates, key=lambda item: _zone_distance(price, item[1], item[2]))
    levels = _dict(snapshot.get("levels"))
    confirmation = _number(levels.get("confirmation"))
    invalidation = _number(levels.get("invalidation"))
    if side == "BUY":
        coherent = bool(confirmation and confirmation > low and invalidation and invalidation < low)
    else:
        coherent = bool(confirmation and confirmation < high and invalidation and invalidation > high)
    if not coherent:
        return None
    reference = max(high, confirmation) if side == "BUY" else min(low, confirmation)
    raw_tp1 = _number(levels.get("target_1") or levels.get("tp1"))
    raw_tp2 = _number(levels.get("target_2") or levels.get("tp2"))
    tp1 = raw_tp1 if raw_tp1 and ((side == "BUY" and raw_tp1 > reference) or (side == "SELL" and raw_tp1 < reference)) else None
    tp2 = raw_tp2 if raw_tp2 and ((side == "BUY" and raw_tp2 > (tp1 or reference)) or (side == "SELL" and raw_tp2 < (tp1 or reference))) else None
    if side == "BUY":
        condition = (
            f"Price must pull back into demand, hold it, and reclaim {_price(confirmation, symbol)}"
            if price > high
            else f"Demand must hold and price reclaim {_price(confirmation, symbol)}"
        )
    else:
        condition = (
            f"Price must pull back into supply, reject it, and close below {_price(confirmation, symbol)}"
            if price < low
            else f"Supply must hold and price reject below {_price(confirmation, symbol)}"
        )
    return {
        "side": side,
        "bias": bias,
        "low": low,
        "high": high,
        "confirmation": confirmation,
        "invalidation": invalidation,
        "tp1": tp1,
        "tp2": tp2,
        "condition": condition,
        "location": _zone_location(price, low, high, near_percent=near_percent),
        "zone_state": str(zone.get("state") or "active").replace("_", " ").lower(),
    }


def _wait_condition(
    snapshot: dict[str, Any],
    signals: list[dict[str, Any]],
    *,
    market_open: bool,
    symbol: str,
    requested_side: str | None,
) -> str:
    decision = str(snapshot.get("decision") or "NO_TRADE").upper()
    levels = _dict(snapshot.get("levels"))
    if not market_open:
        return "Wait for market reopen and entry revalidation."
    if requested_side == "BUY":
        confirmation = _number(levels.get("confirmation"))
        if _active_zones(snapshot, "buy_zones") and confirmation:
            return f"Demand must hold, followed by a bullish reclaim above {_price(confirmation, symbol)}."
        return "An active demand/support area must form or hold, followed by a bullish structure reclaim."
    if requested_side == "SELL":
        confirmation = _number(levels.get("confirmation"))
        if _active_zones(snapshot, "sell_zones") and confirmation:
            return f"Supply must hold, followed by a bearish rejection below {_price(confirmation, symbol)}."
        return "An active supply/resistance area must form or hold, followed by a bearish structure rejection."
    if decision == "WAIT_FOR_RETEST" and _number(levels.get("retest")):
        return f"Price must retest {_price(levels['retest'], symbol)} and SwiftChart must confirm the retest."
    if decision == "WAIT_FOR_REJECTION" and _number(levels.get("confirmation")):
        return f"Price must reject the active zone and confirm beyond {_price(levels['confirmation'], symbol)}."
    if decision == "NO_TRADE":
        return "No clean entry condition is available at the current location."
    if not signals:
        return "No clean entry condition is available yet."
    return "The pending setup has not reached its entry condition yet."


def _strength_scores(payload: dict[str, Any]) -> dict[str, float]:
    scores: dict[str, float] = {}
    for item in _list(payload.get("ranking")):
        row = _dict(item)
        currency = str(row.get("currency") or "").upper()
        score = _number(row.get("normalized_score"))
        if currency and score is not None:
            scores[currency] = score
    # Retain compatibility with already-cached/older response shapes.
    for currency, value in _dict(payload.get("strength")).items():
        score = _number(value)
        if score is not None:
            scores[str(currency).upper()] = score
    return scores


def _specific_reasons(
    *,
    symbol: str,
    snapshot: dict[str, Any],
    signal: dict[str, Any],
    strength: dict[str, Any],
    volume_profile: dict[str, Any],
    has_valid_plan: bool,
    near_percent: float,
    requested_side: str | None,
) -> list[str]:
    """Return the strongest facts from this request's read-only tool payloads."""
    reasons: list[tuple[int, str]] = []
    price = _number(snapshot.get("current_price") or signal.get("latest_price"))
    bias = str(snapshot.get("bias") or signal.get("bias") or "").upper()
    htf = str(snapshot.get("htf_context") or signal.get("htf_bias") or "").upper()
    bias_reason = str(snapshot.get("bias_reason") or "").strip()
    if bias_reason:
        reasons.append((95, bias_reason.rstrip(".")))
    if bias in {"BULLISH", "BEARISH"} and htf in {"BULLISH", "BEARISH"}:
        if bias == htf:
            if not bias_reason:
                reasons.append((82, f"The {bias.lower()} local structure agrees with the {htf.lower()} HTF context"))
        else:
            if not bias_reason:
                reasons.append((98, f"Local structure is {bias.lower()} against a {htf.lower()} HTF backdrop"))

    zones = [
        ("DEMAND", *item)
        for item in _active_zones(snapshot, "buy_zones")
    ] + [
        ("SUPPLY", *item)
        for item in _active_zones(snapshot, "sell_zones")
    ]
    if requested_side == "BUY":
        zones = [item for item in zones if item[0] == "DEMAND"]
    elif requested_side == "SELL":
        zones = [item for item in zones if item[0] == "SUPPLY"]
    if zones and price:
        default_side, zone, low, high = min(
            zones, key=lambda item: _zone_distance(price, item[2], item[3])
        )
        side = str(zone.get("side") or default_side)
        state = str(zone.get("state") or "active").replace("_", " ").lower()
        location = _zone_location(price, low, high, near_percent=near_percent)
        zone_range = f"{_price(low, symbol)}–{_price(high, symbol)}"
        if location in {"inside", "near"}:
            detail = f"Price is {location} {state} {side.lower()} at {zone_range}"
            reasons.append((92 if location == "inside" else 76, detail))
        else:
            reasons.append((70, f"{state.title()} {side.lower()} at {zone_range} is {location} current price"))

    scores = _strength_scores(strength)
    if len(symbol) >= 6 and symbol[:3] in scores and symbol[3:6] in scores:
        base, quote = symbol[:3], symbol[3:6]
        gap = scores[base] - scores[quote]
        if abs(gap) < 10:
            reasons.append((88, f"{base} and {quote} strength are nearly even ({scores[base]:g} vs {scores[quote]:g}), so momentum has little currency edge"))
        else:
            leader, laggard = (base, quote) if gap > 0 else (quote, base)
            reasons.append((90, f"{leader} leads {laggard} by {abs(gap):g} strength points ({scores[leader]:g} vs {scores[laggard]:g})"))

    vah = _number(volume_profile.get("value_area_high"))
    val = _number(volume_profile.get("value_area_low"))
    poc = _number(volume_profile.get("poc"))
    if price and vah and price > vah:
        reasons.append((91, f"Price is above volume value-area high {_price(vah, symbol)}, an extended/premium location"))
    elif price and val and price < val:
        reasons.append((91, f"Price is below volume value-area low {_price(val, symbol)}, an extended/discount location"))
    elif price and poc and abs(price - poc) / price <= 0.002:
        reasons.append((78, f"Price is sitting close to volume POC {_price(poc, symbol)}, where acceptance is highest"))

    status = str(signal.get("status") or signal.get("opportunity_status") or "").replace("_", " ").lower()
    score = _number(signal.get("setup_score") or signal.get("final_score"))
    if signal and status:
        detail = f"The SwiftChart signal is {status}"
        if score is not None:
            detail += f" with score {score:g}"
        reasons.append((84 if has_valid_plan else 89, detail))
    selected: list[str] = []
    for _, reason in sorted(reasons, key=lambda item: item[0], reverse=True):
        normalized = reason.casefold()
        if normalized in {item.casefold() for item in selected}:
            continue
        selected.append(reason)
        if len(selected) == 4:
            break
    return selected


def _changes(previous: dict[str, Any] | None, current: dict[str, Any]) -> list[str]:
    if not previous:
        return []
    labels = {
        "market_open": "Market open/closed state changed",
        "signal": "Signal or active-trade state changed",
        "decision": "SwiftChart decision changed",
        "structure": "Bias, BOS/structure, or HTF context changed",
        "zones": "A tracked zone changed state or touch status",
        "strength": "Currency-strength context changed",
        "volume_profile": "Volume-profile context changed",
        "news": "New macro/news context is available",
    }
    return [label for key, label in labels.items() if previous.get(key) != current.get(key)]


@dataclass(frozen=True)
class SmartResponseContext:
    market_type: str
    symbol: str
    prompt_block: str
    state: dict[str, Any]
    changes: tuple[str, ...]

    @property
    def compact_reply(self) -> str:
        source = self.prompt_block.splitlines()

        def value(prefix: str) -> str | None:
            return next((line[len(prefix):] for line in source if line.startswith(prefix)), None)

        header = value("Header: ") or self.symbol
        market = (value("Market: ") or "unknown").lower()
        last = value("Last: ") or "unavailable"
        bias = value("Bias: ")
        output = [header, "", f"Market {market} | Last: {last}"]
        if bias:
            output.append(f"Bias: {bias}")

        valid_order = next((line for line in source if line in {"BUY LIMIT", "SELL LIMIT", "MARKET"}), None)
        entry = value("Entry zone: ")
        buy_zone = value("Buy zone: ")
        sell_zone = value("Sell zone: ")
        confirmation = value("Confirmation: ")
        buy_condition = value("Buy condition: ")
        sell_condition = value("Sell condition: ")
        entry_status = value("Entry status: ")
        sl = value("SL: ")
        tp1 = value("TP1: ")
        tp2 = value("TP2: ")
        invalidation = value("Invalidation: ")
        no_entry = "NO ENTRY YET" in source
        output.append("")
        if entry_status:
            output.append(entry_status)
        if entry:
            label = f"Entry ({valid_order}):" if valid_order else "Entry:"
            output.append(f"{label} {entry.replace(' - ', '–')}")
        elif buy_zone:
            output.append(f"Buy zone: {buy_zone.replace(' - ', '–')}")
        elif sell_zone:
            output.append(f"Sell zone: {sell_zone.replace(' - ', '–')}")
        elif no_entry:
            output.append("NO ENTRY YET")
        if confirmation:
            output.append(f"Confirmation: {confirmation}")
        if buy_condition:
            output.extend(["", "Buy condition:", buy_condition])
        if sell_condition:
            output.extend(["", "Sell condition:", sell_condition])
        if sl:
            output.append(f"SL: {sl}")
        if tp1:
            output.append(f"TP1: {tp1}")
        if tp2:
            output.append(f"TP2: {tp2}")
        if invalidation:
            output.append(f"Invalidation: {invalidation}")
        trigger = value("What would change it: ")
        if trigger:
            output.append(trigger)

        reason_heading = "Why this setup:" if "Why this setup:" in source else "Why it is weak:"
        if reason_heading in source:
            start = source.index(reason_heading) + 1
            reasons = []
            for line in source[start:]:
                if not line.startswith("- "):
                    break
                reasons.append(line[2:])
            if reasons:
                output.extend(["", "Why:", *reasons[:3]])

        swiftchart = value("SwiftChart: ")
        if swiftchart:
            output.extend(["", f"SwiftChart: {swiftchart}"])
        opportunity_note = value("Opportunity note: ")
        if opportunity_note:
            output.extend(["", opportunity_note])
        return "\n".join(output)


class SmartResponseContextBuilder:
    def __init__(
        self,
        tools: SwiftChartReadOnlyTools,
        *,
        forex_open: Callable[[], bool] = forex_market_is_open,
        zone_near_percent: float = 0.003,
    ) -> None:
        self.tools = tools
        self.forex_open = forex_open
        self.zone_near_percent = zone_near_percent

    async def build(
        self,
        message: str,
        *,
        previous: dict[str, Any] | None = None,
        current_context: GrokContext | None = None,
        tool_payloads: dict[str, dict[str, Any]] | None = None,
    ) -> SmartResponseContext | None:
        detected = detect_market(message)
        if detected is None:
            return None
        market_type, symbol = detected
        common = {"market_type": market_type, "symbol": symbol, "timeframe": "1H"}
        if tool_payloads is not None:
            payloads = [
                tool_payloads.get("get_market_snapshot", {}),
                tool_payloads.get("scan_forex" if market_type == "forex" else "scan_crypto", {}),
                tool_payloads.get("get_active_trades", {}),
                tool_payloads.get("get_currency_strength", {}),
                tool_payloads.get("get_volume_profile", {}),
            ]
        elif market_type == "forex":
            calls = (
                self.tools.get_market_snapshot(common),
                self.tools.scan_forex({"symbol": symbol, "limit": 10}),
                self.tools.get_active_trades({"market_type": "forex", "symbol": symbol, "limit": 10}),
                self.tools.get_currency_strength({"horizon": "24H"}),
                self.tools.get_volume_profile(common),
            )
            raw = await asyncio.gather(*calls, return_exceptions=True)
            payloads = [item if isinstance(item, dict) else {} for item in raw]
        else:
            calls = (
                self.tools.get_market_snapshot(common),
                self.tools.scan_crypto(common),
                self.tools.get_active_trades({"market_type": "crypto", "symbol": symbol, "limit": 10}),
                asyncio.sleep(0, result={}),
                self.tools.get_volume_profile(common),
            )
            raw = await asyncio.gather(*calls, return_exceptions=True)
            payloads = [item if isinstance(item, dict) else {} for item in raw]
        snapshot = _dict(payloads[0].get("snapshot")) if market_type == "forex" else payloads[0]
        signals = _signal_dicts(payloads[1], market_type)
        active = payloads[2]
        strength = payloads[3]
        volume_profile = payloads[4]
        market_open = self.forex_open() if market_type == "forex" else True
        signal = signals[0] if signals else {}
        technical_confidence = signal.get("setup_score") or signal.get("final_score")
        if technical_confidence is None and snapshot.get("bias_confidence") is not None:
            technical_confidence = round(float(snapshot["bias_confidence"]) * 100, 1)
        zones = [
            (zone.get("id") or zone.get("zone_id"), zone.get("state"), zone.get("touch_count"))
            for key in ("buy_zones", "sell_zones")
            for zone in _list(snapshot.get(key))
            if isinstance(zone, dict)
        ]
        state = {
            "market_open": market_open,
            "signal": _fingerprint({
                "id": signal.get("id"),
                "status": signal.get("status") or signal.get("opportunity_status"),
                "active": active,
            }),
            "decision": snapshot.get("decision") or signal.get("regime_trade_decision"),
            "technical_confidence": technical_confidence,
            "structure": _fingerprint({
                "bias": snapshot.get("bias"),
                "bias_reason": snapshot.get("bias_reason"),
                "htf": snapshot.get("htf_context"),
                "regime": snapshot.get("regime"),
            }),
            "zones": _fingerprint(zones),
            "strength": _fingerprint(strength),
            "volume_profile": _fingerprint({
                key: volume_profile.get(key)
                for key in ("poc", "value_area_high", "value_area_low", "delta_percentage")
            }),
            "news": _fingerprint(current_context.text) if current_context else None,
        }
        changes = _changes(previous, state)
        requested_side = _requested_side(message)
        decision = str(snapshot.get("decision") or signal.get("regime_trade_decision") or "NO_TRADE").upper()
        bias = str(snapshot.get("bias") or signal.get("bias") or "UNAVAILABLE").replace("_", " ")
        htf = str(snapshot.get("htf_context") or signal.get("htf_bias") or "UNAVAILABLE").replace("_", " ")
        signal_direction = str(signal.get("direction") or "").upper()
        signal_side = "BUY" if signal_direction in {"BUY", "LONG"} else "SELL" if signal_direction in {"SELL", "SHORT"} else None
        has_valid_plan = _valid_plan(signal, snapshot, market_open=market_open) and (
            requested_side is None or requested_side == signal_side
        )
        watch = None if has_valid_plan else _watch_plan(
            snapshot,
            symbol=symbol,
            requested_side=requested_side,
            near_percent=self.zone_near_percent,
        )
        conflicting = (
            bias.upper() in {"BULLISH", "BEARISH"}
            and htf.upper() in {"BULLISH", "BEARISH"}
            and bias.upper() != htf.upper()
        )
        if has_valid_plan:
            priority = "BUY" if decision == "LONG" else "SELL" if decision == "SHORT" else decision.replace("_", " ")
            classification = "TRADE"
        elif watch:
            if watch["side"] == "BUY" and bias.upper() == "BEARISH":
                priority = "COUNTERTREND BUY WATCH"
            elif watch["side"] == "BUY" and bias.upper() == "BULLISH":
                priority = "BULLISH WATCH"
            elif watch["side"] == "BUY":
                priority = "REVERSAL WATCH"
            elif watch["side"] == "SELL" and bias.upper() == "BULLISH":
                priority = "COUNTERTREND SELL WATCH"
            else:
                priority = "BEARISH WATCH"
            classification = "WATCH"
        elif requested_side is not None:
            priority = "WAIT"
            classification = "WAIT"
        elif conflicting or bias.upper() not in {"BULLISH", "BEARISH"}:
            priority = "NO TRADE"
            classification = "NO TRADE"
        else:
            priority = "WAIT"
            classification = "WAIT"
        lines = [
            "[VERIFIED SWIFTCHART RESPONSE CONTEXT — use these values exactly; do not invent levels]",
            f"Response mode: {'FULL ANALYSIS' if FULL_ANALYSIS_PATTERN.search(message) else 'CONCISE'}",
            f"Header: {symbol} — {priority}",
            f"Priority: {priority}",
            f"Market: {'OPEN' if market_open else 'CLOSED'}",
            f"Last: {_price(snapshot.get('current_price') or signal.get('latest_price'), symbol)}",
            f"Bias: {bias.title()} | HTF: {htf.title()}",
            f"Current SwiftChart decision: {decision.replace('_', ' ')}",
            f"Response classification: {classification}",
            "Plan:",
        ]
        reasons = _specific_reasons(
            symbol=symbol,
            snapshot=snapshot,
            signal=signal,
            strength=strength,
            volume_profile=volume_profile,
            has_valid_plan=has_valid_plan,
            near_percent=self.zone_near_percent,
            requested_side=requested_side,
        )
        if has_valid_plan:
            levels = _signal_levels(signal)
            direction = str(signal.get("direction") or "").upper()
            confidence = signal.get("setup_score") or signal.get("final_score") or snapshot.get("bias_confidence")
            context = snapshot.get("htf_context") or signal.get("market_regime") or signal.get("regime_label")
            lines.extend([
                f"{_order_type(signal, snapshot)}",
                f"Entry zone: {_price(levels['entry_low'], symbol)} - {_price(levels['entry_high'], symbol)}",
                f"SL: {_price(levels['stop_loss'], symbol)}",
                f"TP1: {_price(levels['tp1'], symbol)}",
                f"TP2: {_price(levels['tp2'], symbol)}",
                f"Invalidation: price reaches the validated SL at {_price(levels['stop_loss'], symbol)}",
                f"Confidence/context: {confidence if confidence is not None else 'validated'}; {context or direction}",
            ])
        elif watch:
            side = "Buy" if watch["side"] == "BUY" else "Sell"
            lines.extend([
                f"Entry status: No confirmed {side.lower()} yet.",
                f"{side} zone: {_price(watch['low'], symbol)} - {_price(watch['high'], symbol)}",
                f"{side} condition: {watch['condition']}",
                f"Invalidation: {_price(watch['invalidation'], symbol)}",
            ])
            if watch["tp1"]:
                lines.append(f"TP1: {_price(watch['tp1'], symbol)}")
            if watch["tp2"]:
                lines.append(f"TP2: {_price(watch['tp2'], symbol)}")
            lines.append(f"SwiftChart: No validated {side.lower()} yet.")
            if watch["side"] == "BUY" and bias.upper() == "BEARISH":
                lines.append("Opportunity note: This is a countertrend opportunity until bearish structure is broken.")
            elif watch["side"] == "SELL" and bias.upper() == "BULLISH":
                lines.append("Opportunity note: This is a countertrend opportunity until bullish structure is broken.")
        else:
            wait_reason = _wait_condition(
                snapshot,
                signals,
                market_open=market_open,
                symbol=symbol,
                requested_side=requested_side,
            )
            if requested_side:
                side = requested_side.title()
                lines.extend([
                    "NO ENTRY YET",
                    f"Entry status: No confirmed {side.lower()} yet.",
                    f"{side} condition: {wait_reason}",
                ])
            else:
                invalidation = _dict(snapshot.get("levels")).get("invalidation")
                lines.extend([
                    "NO ENTRY YET",
                    f"Invalidation: {_price(invalidation, symbol) if invalidation else 'no validated invalidation level is available yet'}",
                ])
        if reasons:
            lines.append("Why this setup:" if has_valid_plan or watch else "Why it is weak:")
            lines.extend(f"- {reason}" for reason in reasons)
        if not has_valid_plan and not watch and not requested_side:
            lines.append(f"What would change it: {wait_reason}")
        lines.extend([
            "Response rules: In CONCISE mode, use this mobile order: Header, Market/Last/Bias, Plan, "
            "the 2–4 supplied setup-specific reasons, What would change it (only when no entry), and News "
            "(only one relevant current item). Keep headings plain text, use no table, and do not repeat prior analysis. "
            "Lead the explanation with the most unusual or dominant supplied factor. Vary the structure to fit "
            "the question; never replace these facts with generic confirmation/risk boilerplate. "
            "In FULL ANALYSIS mode, details may be longer. Reproduce validated levels faithfully; news may "
            "add context but cannot change the SwiftChart decision. Never expose tool state, cache state, provider "
            "timeouts, raw errors, or other implementation details.",
            "[END VERIFIED CONTEXT]",
        ])
        return SmartResponseContext(market_type, symbol, "\n".join(lines), state, tuple(changes))

    def with_news_context(
        self,
        context: SmartResponseContext | None,
        *,
        previous: dict[str, Any] | None,
        current_context: GrokContext | None,
    ) -> SmartResponseContext | None:
        if context is None:
            return None
        state = dict(context.state)
        state["news"] = _fingerprint(current_context.text) if current_context else None
        if not previous or current_context is None or previous.get("news") == state["news"]:
            return SmartResponseContext(
                context.market_type, context.symbol, context.prompt_block, state, context.changes
            )
        changes = (*context.changes, "New macro/news context is available")
        return SmartResponseContext(
            context.market_type, context.symbol, context.prompt_block, state, changes
        )
