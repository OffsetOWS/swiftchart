"""Deterministic quantitative evidence builder reusing SwiftChart Historical Intelligence.

All calculations run in Python before any LLM invocation. Strictly enforces
point-in-time causality (`outcome_known_at < cutoff` and `decision_at < cutoff`)
and preserves the December 10, 2026 holdout (`RESEARCH_HOLDOUT_UTC`).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import statistics
from typing import Any

from swift_ai._backend_bridge import ensure_backend_importable
from swift_ai.config import SwiftAISettings
from swift_ai.schemas import (
    ComparableSetupSummary,
    DeterministicEvidencePacket,
    EvidenceQuality,
    ExecutionCostProfile,
    SignalInput,
    TradeLevels,
)

ensure_backend_importable()

from app.services.historical_intelligence.live_context import extract_live_decision_context
from app.services.historical_intelligence.matcher import HistoricalMatcher, RESEARCH_HOLDOUT_UTC
from app.services.historical_intelligence.service import HistoricalIntelligenceService
from app.strategy.geometry import check_plan


def _effective_cutoff(decision_at: str) -> str:
    ts = str(decision_at or "").strip()
    if " " in ts and "T" not in ts:
        ts = ts.replace(" ", "T", 1)
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    elif "+" not in ts and ts:
        ts = ts + "+00:00"
    return min(ts, RESEARCH_HOLDOUT_UTC) if ts else RESEARCH_HOLDOUT_UTC


def _compute_trade_levels(signal: SignalInput) -> tuple[TradeLevels, bool, list[str]]:
    lo = min(signal.entry_zone_low, signal.entry_zone_high)
    hi = max(signal.entry_zone_low, signal.entry_zone_high)
    mid = (lo + hi) / 2.0
    plan_check = check_plan(
        {
            "direction": signal.direction,
            "entry_zone": [lo, hi],
            "stop_loss": signal.stop_loss,
            "take_profit_1": signal.take_profit_1,
            "take_profit_2": signal.take_profit_2,
        }
    )
    side = 1.0 if signal.direction == "LONG" else -1.0
    risk = side * (mid - signal.stop_loss)
    rr1 = round(side * (signal.take_profit_1 - mid) / risk, 2) if risk > 0 else None
    rr2 = round(side * (signal.take_profit_2 - mid) / risk, 2) if risk > 0 else None
    levels = TradeLevels(
        entry_zone_low=lo,
        entry_zone_high=hi,
        entry_midpoint=round(mid, 8),
        stop_loss=signal.stop_loss,
        take_profit_1=signal.take_profit_1,
        take_profit_2=signal.take_profit_2,
        rr1=rr1,
        rr2=rr2,
    )
    issues = list(getattr(plan_check, "reasons", []) or [])
    if not plan_check.valid and not issues:
        issues.append("Trade geometry failed deterministic check_plan validation.")
    return levels, bool(plan_check.valid), issues


def _query_comparable_setups(
    store_path: Path | None,
    *,
    cohort: str,
    cutoff_utc: str,
    applied_filters: dict[str, Any],
    strategy_version: str | None = None,
) -> ComparableSetupSummary:
    """Query strictly point-in-time winning and losing comparable setups from the historical store."""
    if not store_path or not store_path.is_file():
        return ComparableSetupSummary()

    clauses = ["cohort = ?", "outcome_known_at < ?", "decision_at < ?"]
    params: list[Any] = [cohort, cutoff_utc, cutoff_utc]
    if strategy_version:
        clauses.append("strategy_version = ?")
        params.append(strategy_version)
    allowed_cols = {
        "setup_family",
        "direction",
        "timeframe",
        "market_regime",
        "btc_5d_aligned",
        "btc_transition",
        "breadth_band",
        "vol_band",
    }
    for col, val in applied_filters.items():
        if col in allowed_cols and val is not None:
            clauses.append(f"{col} = ?")
            params.append(val)

    sql = (
        "SELECT obs_id, filled, net_r, win, hold_h "
        f"FROM historical_observations WHERE {' AND '.join(clauses)} "
        "ORDER BY decision_at DESC, obs_id DESC"
    )
    conn = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()

    filled = [r for r in rows if int(r.get("filled") or 0) == 1]
    wins = [r for r in filled if float(r.get("net_r") or 0.0) > 0.0]
    losses = [r for r in filled if float(r.get("net_r") or 0.0) < 0.0]

    win_rs = [float(r["net_r"]) for r in wins]
    loss_rs = [float(r["net_r"]) for r in losses]
    win_holds = [float(r["hold_h"]) for r in wins if r.get("hold_h") is not None]
    loss_holds = [float(r["hold_h"]) for r in losses if r.get("hold_h") is not None]

    return ComparableSetupSummary(
        total_matched=len(rows),
        filled_count=len(filled),
        unfilled_count=len(rows) - len(filled),
        winning_count=len(wins),
        losing_count=len(losses),
        avg_winning_net_r=round(sum(win_rs) / len(win_rs), 3) if win_rs else None,
        avg_losing_net_r=round(sum(loss_rs) / len(loss_rs), 3) if loss_rs else None,
        best_net_r=round(max(win_rs), 3) if win_rs else None,
        worst_net_r=round(min(loss_rs), 3) if loss_rs else None,
        median_win_hold_h=round(statistics.median(win_holds), 1) if win_holds else None,
        median_loss_hold_h=round(statistics.median(loss_holds), 1) if loss_holds else None,
        sample_winning_ids=[int(r["obs_id"]) for r in wins[:5]],
        sample_losing_ids=[int(r["obs_id"]) for r in losses[:5]],
    )


def _classify_evidence_quality(
    *,
    geometry_valid: bool,
    historical_status: str,
    matched_level: int | None,
    filled_trades: int,
    market_context: dict[str, Any],
) -> EvidenceQuality:
    if not geometry_valid or historical_status != "SUFFICIENT":
        return "INSUFFICIENT"
    btc_known = market_context.get("btc_5d_alignment") in {"ALIGNED", "OPPOSED"}
    if matched_level is not None and matched_level <= 3 and filled_trades >= 50 and btc_known:
        return "HIGH"
    if matched_level is not None and matched_level <= 4 and filled_trades >= 25:
        return "MEDIUM"
    return "LOW"


def build_evidence_packet(
    signal: SignalInput,
    *,
    settings: SwiftAISettings,
    historical_service: HistoricalIntelligenceService | None = None,
    symbol_df: Any = None,
    btc_df: Any = None,
    active_trades: list[dict[str, Any]] | None = None,
    recent_signals_24h: list[dict[str, Any]] | None = None,
) -> DeterministicEvidencePacket:
    """Build a strictly causal, point-in-time deterministic evidence packet."""
    levels, geometry_valid, geometry_issues = _compute_trade_levels(signal)
    cutoff_utc = _effective_cutoff(signal.decision_at)

    # Extract decision-time context from closed bars when provided; fall back to signal fields.
    live_ctx: dict[str, Any] = {}
    if symbol_df is not None or btc_df is not None or active_trades is not None:
        live_ctx = extract_live_decision_context(
            idea=signal.model_dump(mode="json"),
            symbol_df=symbol_df,
            btc_df=btc_df,
            active_trades=active_trades,
            recent_signals_24h=recent_signals_24h,
            decision_at=signal.decision_at,
        )

    btc_5d_return = live_ctx.get("btc_5d_return") if live_ctx.get("btc_5d_return") is not None else signal.btc_5d_return
    btc_24h_return = live_ctx.get("btc_24h_return") if live_ctx.get("btc_24h_return") is not None else signal.btc_24h_return
    atr_percentile = live_ctx.get("atr_percentile") if live_ctx.get("atr_percentile") is not None else signal.atr_percentile
    same_dir_24h = (
        live_ctx.get("same_direction_24h_signals")
        if live_ctx.get("same_direction_24h_signals") is not None
        else signal.same_direction_24h_signals
    )
    same_dir_open = (
        live_ctx.get("same_direction_open_exposure")
        if live_ctx.get("same_direction_open_exposure") is not None
        else signal.same_direction_open_exposure
    )
    btc_corr = (
        live_ctx.get("btc_correlation_30bar")
        if live_ctx.get("btc_correlation_30bar") is not None
        else signal.btc_correlation_30bar
    )

    store_path = (
        historical_service.store_path
        if historical_service is not None
        else (Path(settings.historical_intelligence_store_path) if settings.historical_intelligence_store_path else None)
    )
    hi_service = historical_service or HistoricalIntelligenceService(
        enabled=True,
        store_path=str(store_path) if store_path else "",
        min_filled=settings.historical_intelligence_min_filled,
        min_independent_blocks=settings.historical_intelligence_min_independent_blocks,
        min_active_days=settings.historical_intelligence_min_active_days,
    )

    hist_out = hi_service.evaluate_signal(
        direction=signal.direction,
        timeframe=signal.timeframe,
        setup_family=signal.setup_family,
        market_regime=signal.market_regime,
        query_timestamp_utc=signal.decision_at,
        strategy_version=signal.strategy_version,
        btc_5d_return=btc_5d_return,
        btc_24h_return=btc_24h_return,
        atr_percentile=atr_percentile,
        same_direction_24h_signals=same_dir_24h,
        same_direction_open_exposure=same_dir_open,
        btc_correlation_30bar=btc_corr,
        include_modeled_research=False,
        strict_cohort=False,
    ) or {}

    market_ctx = dict(hist_out.get("market_intelligence") or {})
    if signal.market_regime:
        market_ctx["market_regime"] = signal.market_regime.upper()

    rec = hist_out.get("recorded_production_a1") or {}
    summary = rec.get("summary") or {}
    historical_status = "SUFFICIENT" if summary.get("status") == "SUFFICIENT" else "INSUFFICIENT_EVIDENCE"
    denominators = dict(summary.get("denominators") or {"total_opportunities": 0, "filled_trades": 0, "unfilled_opportunities": 0})
    metrics = summary.get("metrics") if isinstance(summary.get("metrics"), dict) else None
    limitations = list(summary.get("limitations") or [])
    if summary.get("insufficiency_reason"):
        limitations.append(str(summary["insufficiency_reason"]))

    matched_cohort = str(rec.get("cohort") or "verified_a1_wider")
    applied_filters = dict(rec.get("applied_filters") or {})
    ver_filter = rec.get("strategy_version_filter") if rec.get("version_match_mode") == "exact_version" else None
    comparable = _query_comparable_setups(
        store_path,
        cohort=matched_cohort,
        cutoff_utc=cutoff_utc,
        applied_filters=applied_filters,
        strategy_version=ver_filter,
    )

    # Entry timing & execution cost profile
    risk_distance_pct = (
        round(abs(levels.entry_midpoint - levels.stop_loss) / levels.entry_midpoint * 100.0, 4)
        if levels.entry_midpoint > 0
        else None
    )
    roundtrip_bps = round(settings.tracking_cost_bps_per_side * 2.0, 2)
    estimated_cost_r = (
        round((roundtrip_bps / 10_000.0) / (risk_distance_pct / 100.0), 4)
        if risk_distance_pct and risk_distance_pct > 0
        else None
    )
    cost_warning = None
    if estimated_cost_r is not None and estimated_cost_r > settings.max_allowed_cost_r:
        cost_warning = (
            f"Estimated round-trip cost ({estimated_cost_r:.3f}R at {roundtrip_bps:.1f} bps) "
            f"exceeds threshold ({settings.max_allowed_cost_r:.2f}R)."
        )
    timing_warning = None
    if signal.entry_status.upper() != "READY":
        timing_warning = f"Entry status is {signal.entry_status.upper()} (not READY)."
    elif signal.entry_delay_h is not None and signal.entry_delay_h > settings.max_entry_delay_hours:
        timing_warning = f"Entry delay ({signal.entry_delay_h:.1f}h) exceeds {settings.max_entry_delay_hours:.1f}h freshness limit."

    exec_profile = ExecutionCostProfile(
        entry_status=signal.entry_status.upper(),
        entry_delay_h=signal.entry_delay_h,
        risk_distance_pct=risk_distance_pct,
        roundtrip_cost_bps=roundtrip_bps,
        estimated_cost_r=estimated_cost_r,
        cost_drag_warning=cost_warning,
        timing_warning=timing_warning,
    )

    # Build deterministic supporting / contradicting factors & warnings
    supporting: list[str] = []
    contradicting: list[str] = []
    warnings: list[str] = list(market_ctx.get("warnings") or [])

    if not geometry_valid:
        contradicting.extend(geometry_issues)
        warnings.extend(geometry_issues)
    elif levels.rr2 is not None and levels.rr2 >= 2.0:
        supporting.append(f"Valid geometry with RR1={levels.rr1}R and RR2={levels.rr2}R.")

    if metrics:
        exp_filled = metrics.get("avg_modeled_net_r_per_filled")
        win_rate = metrics.get("positive_outcome_frequency_pct")
        pf = metrics.get("profit_factor")
        n_filled = denominators.get("filled_trades", 0)
        if exp_filled is not None:
            if exp_filled > 0:
                supporting.append(
                    f"Positive historical expectancy ({exp_filled:+.3f}R over {n_filled} filled trades, "
                    f"positive outcome frequency {win_rate}%, PF {pf})."
                )
            else:
                contradicting.append(
                    f"Negative or flat historical expectancy ({exp_filled:+.3f}R over {n_filled} filled trades, "
                    f"positive outcome frequency {win_rate}%, PF {pf})."
                )
    else:
        contradicting.append("Historical sample is below minimum sufficiency thresholds.")

    btc_5d_align = market_ctx.get("btc_5d_alignment")
    if btc_5d_align == "ALIGNED":
        supporting.append(f"BTC 5-day trend aligns with {signal.direction} direction.")
    elif btc_5d_align == "OPPOSED":
        contradicting.append(f"BTC 5-day trend opposes {signal.direction} direction.")

    if market_ctx.get("trend_transition_status") == "TRANSITION":
        contradicting.append("BTC 24h momentum opposes 5-day trend (regime transition).")
    if market_ctx.get("volatility_context") == "HIGH_Q4":
        contradicting.append("Asset volatility is in the top historical quartile (HIGH_Q4).")
    if cost_warning:
        contradicting.append(cost_warning)
        warnings.append(cost_warning)
    if timing_warning:
        contradicting.append(timing_warning)
        warnings.append(timing_warning)

    evidence_quality = _classify_evidence_quality(
        geometry_valid=geometry_valid,
        historical_status=historical_status,
        matched_level=rec.get("matched_level"),
        filled_trades=int(denominators.get("filled_trades") or 0),
        market_context=market_ctx,
    )

    fp_payload = {
        "signal_id": signal.signal_id,
        "decision_at": signal.decision_at,
        "cutoff": cutoff_utc,
        "levels": levels.model_dump(mode="json"),
        "historical_status": historical_status,
        "matched_level": rec.get("matched_level"),
        "denominators": denominators,
        "metrics": metrics,
        "market_ctx": market_ctx,
        "cost_r": estimated_cost_r,
    }
    fingerprint = hashlib.sha256(
        json.dumps(fp_payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()[:24]

    return DeterministicEvidencePacket(
        signal_id=signal.signal_id,
        opportunity_key=signal.opportunity_key,
        symbol=signal.symbol,
        timeframe=signal.timeframe,
        direction=signal.direction,
        strategy_version=signal.strategy_version,
        decision_at=signal.decision_at,
        effective_cutoff_utc=cutoff_utc,
        geometry_valid=geometry_valid,
        geometry_issues=geometry_issues,
        trade_levels=levels,
        historical_status=historical_status,
        matched_cohort=matched_cohort,
        matched_level=rec.get("matched_level"),
        matched_level_name=rec.get("matched_level_name"),
        denominators=denominators,
        historical_metrics=metrics,
        historical_limitations=limitations,
        comparable_setups=comparable,
        market_context=market_ctx,
        execution_profile=exec_profile,
        supporting_evidence=supporting,
        contradicting_evidence=contradicting,
        deterministic_warnings=warnings,
        evidence_quality=evidence_quality,
        evidence_fingerprint=fingerprint,
    )
