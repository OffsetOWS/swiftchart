"""Frozen C2 delayed-entry + 3R invalidation rules and conservative virtual bar resolution.

Matches QR-06B / QR-08 C2 semantics identically with zero threshold drift:
- Wait 1 full closed 4h bar (`bar0`, opening >= decision_at).
- If `bar0` breaches `stop_loss`, invalidate (`INVALIDATED_SL`).
- If `bar1_open` gaps past `stop_loss`, invalidate (`INVALIDATED_GAP`).
- Otherwise trigger at `bar1_open` with single 100% exit at `3.0R` and original `stop_loss`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class C2BarEvaluation:
    status: Literal["TRIGGERED", "INVALIDATED_SL", "INVALIDATED_GAP"]
    reason: str
    entry_price: float | None = None
    tp_3r: float | None = None
    risk_distance: float | None = None


def evaluate_c2_bar0_and_entry(
    *,
    direction: str,
    stop_loss: float,
    bar0_high: float,
    bar0_low: float,
    bar1_open: float,
) -> C2BarEvaluation:
    """Apply frozen C2 bar-0 survival and bar-1 open entry rules."""
    d_str = str(direction).strip().upper()
    if d_str not in {"LONG", "SHORT"}:
        raise ValueError(f"Unsupported direction: {direction!r}")
    d = 1.0 if d_str == "LONG" else -1.0

    adverse_0 = float(bar0_low) if d > 0 else float(bar0_high)
    if d * (adverse_0 - float(stop_loss)) <= 0.0:
        return C2BarEvaluation(status="INVALIDATED_SL", reason="sl_hit_during_delay")

    o1 = float(bar1_open)
    risk = d * (o1 - float(stop_loss))
    if risk <= 0.0:
        return C2BarEvaluation(status="INVALIDATED_GAP", reason="gapped_past_sl")

    tp_3r = o1 + d * 3.0 * risk
    return C2BarEvaluation(
        status="TRIGGERED",
        reason="bar0_survived_c2_entry",
        entry_price=round(o1, 8),
        tp_3r=round(tp_3r, 8),
        risk_distance=round(risk, 8),
    )


def evaluate_virtual_trade_bar(
    trade: dict,
    *,
    bar_high: float,
    bar_low: float,
    cost_bps_per_side: float = 5.0,
) -> tuple[bool, float | None, float | None, str | None]:
    """Conservative intrabar resolution for virtual benchmarks (SL evaluated before TP on ambiguity).

    Returns (closed, exit_price, net_r, exit_reason).
    """
    direction = str(trade["direction"]).upper()
    d = 1.0 if direction == "LONG" else -1.0
    entry = float(trade["entry_price"])
    sl = float(trade["stop_loss"])
    tp2 = float(trade["tp2"])
    mult = float(trade.get("size_multiplier", 1.0))
    risk = d * (entry - sl)
    if risk <= 0:
        return False, None, None, None

    adverse = float(bar_low) if d > 0 else float(bar_high)
    favorable = float(bar_high) if d > 0 else float(bar_low)

    hit_sl = d * (adverse - sl) <= 0.0
    hit_tp = d * (favorable - tp2) >= 0.0

    def _fee_r(exit_px: float) -> float:
        return (cost_bps_per_side / 10_000.0) * (entry + exit_px) / risk

    if hit_sl:
        net_r = mult * (-1.0 - _fee_r(sl))
        return True, sl, round(net_r, 4), "sl"
    if hit_tp:
        gross_r = d * (tp2 - entry) / risk
        net_r = mult * (gross_r - _fee_r(tp2))
        return True, tp2, round(net_r, 4), "tp"
    return False, None, None, None
