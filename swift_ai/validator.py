"""Deterministic post-LLM guardrails, WAIT deadline enforcement, and anti-hallucination validator.

Ensures the LLM can never invent statistics, alter trade levels, increase risk,
issue open-ended WAIT calls without explicit reassessment deadlines, or bypass safety controls.
Any violation fails closed to ABSTAIN and records explicit `validation_failures`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import re
from typing import Any

from swift_ai.schemas import (
    DecisionAction,
    DeterministicEvidencePacket,
    LLMInterpretation,
    SignalInput,
)

# Detects explicit statistical claims in LLM prose (e.g. "78.5%", "+1.42R", "-0.3R")
_STAT_CLAIM_RE = re.compile(r"(?P<val>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>%|R\b)")


def _parse_utc(ts: str) -> datetime | None:
    s = str(ts or "").strip()
    if not s:
        return None
    if " " in s and "T" not in s:
        s = s.replace(" ", "T", 1)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def _collect_grounded_numbers(evidence: DeterministicEvidencePacket) -> set[float]:
    """Collect every numeric value present in the deterministic evidence packet."""
    nums: set[float] = set()

    def _walk(obj: Any) -> None:
        if isinstance(obj, bool) or obj is None:
            return
        if isinstance(obj, (int, float)):
            nums.add(round(float(obj), 4))
            nums.add(round(abs(float(obj)), 4))
            return
        if isinstance(obj, dict):
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, (list, tuple)):
            for v in obj:
                _walk(v)

    _walk(evidence.model_dump(mode="json"))
    # Allow standard descriptive integers like 5d / 24h / 1R / 2R / 3R
    nums.update({0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 24.0, 25.0, 50.0, 75.0, 100.0})
    return nums


def _find_ungrounded_stat_claims(text: str, grounded: set[float]) -> list[str]:
    ungrounded: list[str] = []
    for match in _STAT_CLAIM_RE.finditer(text or ""):
        raw = match.group(0)
        try:
            val = float(match.group("val"))
        except ValueError:
            continue
        if not any(abs(val - g) <= 0.05 or abs(abs(val) - g) <= 0.05 for g in grounded):
            ungrounded.append(raw)
    return ungrounded


def validate_interpretation(
    signal: SignalInput,
    evidence: DeterministicEvidencePacket,
    interpretation: LLMInterpretation,
) -> tuple[DecisionAction, float, str, list[str], list[str], str | None, list[str], str | None]:
    """Validate LLM output against deterministic guardrails.

    Returns:
        (action, size_multiplier, rationale, risk_warnings, reassessment_conditions,
         wait_reassessment_deadline_utc, validation_failures, fail_closed_reason)
    """
    action: DecisionAction = interpretation.action
    size_multiplier = float(interpretation.size_multiplier)
    rationale = interpretation.rationale.strip()
    warnings = list(dict.fromkeys([*evidence.deterministic_warnings, *interpretation.risk_warnings]))
    reassessment = list(dict.fromkeys([c.strip() for c in interpretation.reassessment_conditions if c.strip()]))
    validation_failures: list[str] = []
    wait_deadline_utc: str | None = None

    # 1. Hard sufficiency & geometry gate
    if not evidence.geometry_valid:
        validation_failures.append("invalid_trade_geometry")
        return (
            "ABSTAIN",
            0.0,
            "Fail-closed to ABSTAIN: original trade geometry failed deterministic validation.",
            warnings,
            reassessment or ["Supply a signal with valid entry, stop loss, and take profit geometry."],
            None,
            validation_failures,
            "invalid_trade_geometry",
        )

    if evidence.historical_status != "SUFFICIENT" or evidence.evidence_quality == "INSUFFICIENT":
        validation_failures.append("insufficient_historical_evidence")
        if action in {"ENTER", "REDUCE"}:
            return (
                "ABSTAIN",
                0.0,
                "Fail-closed to ABSTAIN: model proposed execution despite insufficient historical evidence.",
                warnings,
                reassessment or ["Wait for sufficient verified historical observations before entering."],
                None,
                validation_failures,
                "insufficient_historical_evidence",
            )
        return ("ABSTAIN", 0.0, rationale, warnings, reassessment, None, validation_failures, "insufficient_historical_evidence")

    # 2. Signal admission gate
    if action in {"ENTER", "REDUCE"} and (
        signal.entry_status.upper() != "READY" or signal.strategy_decision.upper() != "TRADE"
    ):
        validation_failures.append("signal_not_executable")
        return (
            "ABSTAIN",
            0.0,
            "Fail-closed to ABSTAIN: signal is not READY/TRADE at decision time.",
            warnings,
            reassessment or ["Wait until signal transitions to READY and TRADE."],
            None,
            validation_failures,
            "signal_not_executable",
        )

    # 3. Anti-hallucination check
    grounded = _collect_grounded_numbers(evidence)
    hallucinated = _find_ungrounded_stat_claims(rationale, grounded)
    if hallucinated:
        validation_failures.append(f"ungrounded_statistics:{','.join(hallucinated)}")
        return (
            "ABSTAIN",
            0.0,
            f"Fail-closed to ABSTAIN: model cited ungrounded statistic(s) {', '.join(hallucinated)}.",
            [*warnings, f"Blocked ungrounded LLM statistics: {', '.join(hallucinated)}"],
            reassessment or ["Re-run decision with grounded evidence only."],
            None,
            validation_failures,
            "ungrounded_statistics",
        )

    # 4. WAIT reassessment deadline enforcement (no open-ended WAITs)
    if action == "WAIT":
        deadline_h = interpretation.reassessment_deadline_hours
        dec_dt = _parse_utc(signal.decision_at)
        if deadline_h is None or deadline_h < 1 or deadline_h > 48 or not reassessment or dec_dt is None:
            validation_failures.append("missing_wait_reassessment_deadline")
            return (
                "ABSTAIN",
                0.0,
                "Fail-closed to ABSTAIN: WAIT decision omitted explicit reassessment_deadline_hours (1..48h) or conditions.",
                [*warnings, "WAIT decision rejected due to missing explicit reassessment deadline."],
                reassessment or ["Provide an explicit reassessment deadline (1..48h) for WAIT decisions."],
                None,
                validation_failures,
                "missing_wait_reassessment_deadline",
            )
        wait_deadline_utc = (dec_dt + timedelta(hours=int(deadline_h))).isoformat()

    # 5. Strict risk-multiplier bounds (never > 1.0)
    if action == "ENTER":
        size_multiplier = 1.0
    elif action == "REDUCE":
        size_multiplier = round(max(0.25, min(0.75, size_multiplier if size_multiplier > 0 else 0.5)), 2)
    else:
        size_multiplier = 0.0

    return (
        action,
        size_multiplier,
        rationale,
        warnings,
        reassessment,
        wait_deadline_utc,
        validation_failures,
        None,
    )
