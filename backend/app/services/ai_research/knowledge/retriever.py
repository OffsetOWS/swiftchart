"""Selective, point-in-time sanitized context retrieval from the private SwiftChart Intelligence KB.

Key invariants:
- Invoked strictly post-signal (ONLY after a READY quantitative signal passes all gates).
- Zero look-ahead bias: historical performance context uses ONLY audits/completed outcomes strictly
  earlier than the signal's timestamp (signal_candle_time / history_created_at).
- Never exposes proprietary source code, credentials, or unrestricted database records.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
import json
from pathlib import Path
from typing import Any

from app.strategy.edge_registry import lookup_strategy_edge
from app.utils.opportunities import setup_family_from_regime

_KB_DIR = Path(__file__).resolve().parent
_FORBIDDEN_SUBSTRINGS = (
    "sk-or-v1-",
    "openrouter_api_key",
    "coingecko_api_key",
    "supabase_jwt_secret",
    "def _score_setup",
    "def build_trade_ideas",
    "select * from",
)


def _parse_utc(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


@lru_cache(maxsize=1)
def get_knowledge_manifest() -> dict[str, Any]:
    return json.loads((_KB_DIR / "manifest.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def get_knowledge_documents() -> dict[str, Any]:
    return json.loads((_KB_DIR / "documents.json").read_text(encoding="utf-8"))


def get_knowledge_base_version() -> str:
    return str(get_knowledge_manifest().get("knowledge_base_version") or "swiftchart-kb-v2")


def _select_exemplar(exemplars: list[dict[str, Any]], *, source: str, direction: str, regime: str) -> dict[str, Any] | None:
    if not exemplars:
        return None
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in exemplars:
        score = 0
        if str(item.get("source") or "").lower() == source.lower():
            score += 4
        if str(item.get("direction") or "").lower() == direction.lower():
            score += 2
        if str(item.get("regime") or "").upper() == regime.upper():
            score += 2
        scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored[0][1]


def _historical_performance_context(
    *,
    setup_family: str | None,
    regime: str,
    direction: str,
    timeframe: str,
    signal_as_of: datetime | None,
    docs: dict[str, Any],
    prior_closed_trades: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return strictly point-in-time sanitized historical context (ZERO look-ahead bias).

    Only includes audited registry figures or completed historical records strictly earlier
    than `signal_as_of`. If a historical signal predates an audit, post-signal metrics are omitted.
    """
    family_key = setup_family or setup_family_from_regime(regime)
    if not family_key:
        return None

    notes = (docs.get("historical_performance_notes") or {}).get(family_key)
    edge = lookup_strategy_edge(
        strategy_family=family_key,  # type: ignore[arg-type]
        strategy_version="v1",
        regime=regime,
        direction=direction,
        timeframe=timeframe,
    )

    context: dict[str, Any] = {
        "setup_family_label": family_key.replace("_", " "),
        "point_in_time_guard": "strict_pre_signal_only",
    }

    # Include edge_registry metrics ONLY when evaluated strictly before signal_as_of.
    if edge is not None:
        eval_ts = _parse_utc(edge.last_evaluated_at)
        audit_is_prior = signal_as_of is None or (eval_ts is not None and eval_ts < signal_as_of)
        if audit_is_prior:
            if notes:
                context["audited_status"] = notes.get("audited_status")
                context["framing_note"] = notes.get("framing_note")
            if edge.win_rate is not None:
                context["audited_win_rate_pct"] = round(float(edge.win_rate), 2)
            if edge.expectancy_r is not None:
                context["audited_expectancy_r"] = round(float(edge.expectancy_r), 2)
            if edge.completed_sample_size is not None:
                context["audited_completed_sample"] = int(edge.completed_sample_size)
            context["prior_audit_as_of"] = edge.last_evaluated_at
        else:
            context["prior_audit_available"] = False
            context["framing_note"] = "No prior audited performance statistics existed before this signal timestamp; omit historical win-rate claims."
    elif notes and signal_as_of is None:
        context["audited_status"] = notes.get("audited_status")
        context["framing_note"] = notes.get("framing_note")

    # Optional point-in-time aggregate over strictly prior completed trades (closed_at < signal_as_of).
    if prior_closed_trades and signal_as_of is not None:
        eligible_prior = []
        for row in prior_closed_trades:
            closed_ts = _parse_utc(row.get("closed_at"))
            if closed_ts is None or closed_ts >= signal_as_of:
                continue  # Strict anti-look-ahead filter: exclude concurrent or future outcomes.
            row_family = str(row.get("setup_family") or setup_family_from_regime(str(row.get("market_regime") or "")) or "").lower()
            if row_family and row_family != family_key:
                continue
            r_val = row.get("pnl_r_multiple")
            if r_val is None:
                continue
            try:
                eligible_prior.append(float(r_val))
            except (TypeError, ValueError):
                continue
        if len(eligible_prior) >= 5:
            wins = sum(1 for r in eligible_prior if r > 0)
            context["prior_completed_sample"] = len(eligible_prior)
            context["prior_win_rate_pct"] = round(wins / len(eligible_prior) * 100.0, 1)
            context["prior_avg_r"] = round(sum(eligible_prior) / len(eligible_prior), 2)

    return context


def _assert_sanitized(payload: dict[str, Any]) -> None:
    serialized = json.dumps(payload, default=str).lower()
    for forbidden in _FORBIDDEN_SUBSTRINGS:
        if forbidden in serialized:
            raise ValueError(f"Unsanitized knowledge context blocked: contains '{forbidden}'.")


def retrieve_research_context(
    evidence_bundle: dict[str, Any],
    *,
    prior_closed_trades: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Select ONLY the relevant, point-in-time SwiftChart Intelligence KB slices for a confirmed READY signal."""
    manifest = get_knowledge_manifest()
    docs = get_knowledge_documents()

    trade = evidence_bundle.get("quantitative_trade") or {}
    source = str(evidence_bundle.get("source") or trade.get("source") or "scan").lower()
    direction = str(trade.get("direction") or "Long")
    timeframe = str(trade.get("timeframe") or "4H")
    regime = str((evidence_bundle.get("regime_details") or {}).get("regime_type") or trade.get("market_regime") or "").upper()
    setup_family = str(trade.get("setup_family") or setup_family_from_regime(regime) or "").lower()
    signal_as_of = _parse_utc(evidence_bundle.get("signal_timestamp"))

    regimes_map = docs.get("market_regimes") or {}
    setups_map = docs.get("setup_types") or {}

    regime_doc = regimes_map.get(regime) or {
        "label": regime.replace("_", " ").lower() if regime else "structured market",
        "meaning": "Market structure has met SwiftChart's quantitative classification criteria.",
        "playbook": "Align execution with defended structure and strict stop-loss invalidation.",
    }
    setup_doc = setups_map.get(setup_family) or setups_map.get("trend_continuation")

    targets = evidence_bundle.get("profit_targets") or {}
    target_exec = evidence_bundle.get("target_execution") or {}
    exec_mode = str(target_exec.get("execution_mode") or "two_stage_50_50")
    tp1_has_basis = bool((targets.get("tp1") or {}).get("basis"))
    tp2_has_basis = bool((targets.get("tp2") or {}).get("basis"))
    raw_target_doc = docs.get("target_rationale") or {}
    target_guidance = {
        "execution_mode": exec_mode,
        "execution_rule": raw_target_doc.get(exec_mode) or raw_target_doc.get("two_stage_50_50"),
        "basis_discipline": raw_target_doc.get("basis_discipline"),
        "strict_anti_invention": raw_target_doc.get("strict_anti_invention"),
        "retained_basis_present": {"tp1": tp1_has_basis, "tp2": tp2_has_basis},
    }

    context: dict[str, Any] = {
        "knowledge_base_version": manifest.get("knowledge_base_version", "swiftchart-kb-v2"),
        "methodology": docs.get("methodology"),
        "applicable_market_regime": regime_doc,
        "applicable_setup_type": setup_doc,
        "entry_logic": docs.get("entry_logic"),
        "stop_placement": docs.get("stop_placement"),
        "target_rationale": target_guidance,
        "confirmations_and_scoring": docs.get("confirmations_and_scoring"),
        "risk_management": docs.get("risk_management"),
    }

    if source == "sentinel":
        context["sentinel_qualification"] = docs.get("sentinel_qualification")

    hist_perf = _historical_performance_context(
        setup_family=setup_family or None,
        regime=regime,
        direction=direction,
        timeframe=timeframe,
        signal_as_of=signal_as_of,
        docs=docs,
        prior_closed_trades=prior_closed_trades,
    )
    if hist_perf:
        context["historical_performance_context"] = hist_perf

    exemplar = _select_exemplar(
        docs.get("historical_exemplars") or [],
        source=source,
        direction=direction,
        regime=regime,
    )
    if exemplar:
        context["style_guidance"] = exemplar.get("style_reference")

    _assert_sanitized(context)
    return context
