"""Counterfactual outcome tracking for skipped Swift AI decisions (WAIT, REJECT, ABSTAIN).

Reuses `backend/app/services/tracking_rules.py` (`replay_crypto`, `RULE_VERSION`)
directly for OHLC candle replay, and also supports recording canonically verified
ledger outcomes for historical replays.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from swift_ai._backend_bridge import ensure_backend_importable
from swift_ai.schemas import CounterfactualOutcome, CounterfactualVerdict, DecisionRecord

ensure_backend_importable()

from app.services.tracking_rules import RULE_VERSION, replay_crypto

SKIPPED_ACTIONS = frozenset({"WAIT", "REJECT", "ABSTAIN"})


def _classify_verdict(*, result: str, pnl_r: float | None) -> CounterfactualVerdict:
    res = str(result or "").strip().upper()
    if res in {"NO_ENTRY", "EXPIRED"}:
        return "NO_ENTRY"
    if res == "OPEN":
        return "PENDING"
    if pnl_r is None or res == "UNRESOLVED":
        return "UNRESOLVED"
    if pnl_r > 0.02:
        return "MISSED_WIN"
    if pnl_r < -0.02:
        return "AVOIDED_LOSS"
    return "BREAKEVEN"


def evaluate_counterfactual_replay(
    decision: DecisionRecord,
    candles: list[dict[str, Any]],
    *,
    as_of: str | datetime,
    first_delivery: str | datetime | None = None,
    expiry_bars: int = 12,
    move_to_be: bool = False,
) -> CounterfactualOutcome:
    """Evaluate a skipped decision using SwiftChart's existing `tracking_rules.replay_crypto`."""
    if decision.action not in SKIPPED_ACTIONS:
        raise ValueError(f"Counterfactual replay is intended for skipped actions {sorted(SKIPPED_ACTIONS)}, got {decision.action}.")

    lvl = decision.original_trade_levels
    row = {
        "created_at": decision.decision_at,
        "executable_at": decision.decision_at,
        "timeframe": decision.timeframe,
        "direction": decision.direction,
        "entry_zone_low": lvl.entry_zone_low,
        "entry_zone_high": lvl.entry_zone_high,
        "stop_loss": lvl.stop_loss,
        "take_profit_1": lvl.take_profit_1,
        "take_profit_2": lvl.take_profit_2,
        "lifecycle_events": "[]",
    }
    replay = replay_crypto(
        row,
        candles,
        first_delivery=first_delivery or decision.decision_at,
        as_of=as_of,
        expiry_bars=expiry_bars,
        move_to_be=move_to_be,
    )
    pnl = replay.get("pnl_r_multiple")
    verdict = _classify_verdict(result=str(replay.get("result") or "UNRESOLVED"), pnl_r=pnl)

    return CounterfactualOutcome(
        decision_id=decision.decision_id,
        signal_id=decision.signal_id,
        opportunity_key=decision.opportunity_key,
        decision_action=decision.action,
        evaluated_at=datetime.now(UTC).isoformat(),
        evaluation_source="replay_crypto",
        rule_version=RULE_VERSION,
        status=str(replay.get("status") or "UNRESOLVED"),
        result=str(replay.get("result") or "UNRESOLVED"),
        pnl_r_multiple=float(pnl) if pnl is not None else None,
        net_r=float(pnl) if pnl is not None else None,
        candles_to_resolution=replay.get("candles_to_resolution"),
        counterfactual_verdict=verdict,
        tracking_evidence=dict(replay.get("tracking_evidence") or {}),
    )


def evaluate_counterfactual_from_verified_ledger(
    decision: DecisionRecord,
    *,
    ledger_status: str,
    validated_label: str | None,
    gross_r: float | None,
    net_r: float | None,
    mfe_r: float | None = None,
    mae_r: float | None = None,
    holding_h: float | None = None,
) -> CounterfactualOutcome:
    """Record counterfactual outcome from a canonically verified historical ledger row."""
    if decision.action not in SKIPPED_ACTIONS:
        raise ValueError(f"Counterfactual tracking is intended for skipped actions {sorted(SKIPPED_ACTIONS)}, got {decision.action}.")

    result_label = str(validated_label or ledger_status or "UNRESOLVED").upper()
    pnl_val = float(net_r) if net_r is not None else (float(gross_r) if gross_r is not None else None)
    verdict = _classify_verdict(result=result_label, pnl_r=pnl_val)

    return CounterfactualOutcome(
        decision_id=decision.decision_id,
        signal_id=decision.signal_id,
        opportunity_key=decision.opportunity_key,
        decision_action=decision.action,
        evaluated_at=datetime.now(UTC).isoformat(),
        evaluation_source="verified_ledger_outcome",
        rule_version=f"{RULE_VERSION}:ledger",
        status="CLOSED" if pnl_val is not None or verdict == "NO_ENTRY" else "UNRESOLVED",
        result=result_label,
        pnl_r_multiple=float(gross_r) if gross_r is not None else pnl_val,
        net_r=float(net_r) if net_r is not None else None,
        mfe_r=float(mfe_r) if mfe_r is not None else None,
        mae_r=float(mae_r) if mae_r is not None else None,
        counterfactual_verdict=verdict,
        tracking_evidence={
            "ledger_status": ledger_status,
            "validated_label": validated_label,
            "holding_h": holding_h,
        },
    )
