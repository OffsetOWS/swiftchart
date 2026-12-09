"""Strict LLM activation gates, material-change fingerprinting, and sanitized evidence packaging.

SwiftChart finds the trade. AI explains the trade.
The LLM may ONLY run after the quantitative strategy independently validates a genuine READY signal.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from app.services.ai_research.knowledge import get_knowledge_base_version
from app.services.ai_research.schemas import ResearchSource


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def dump_idea(idea: Any) -> dict[str, Any]:
    if hasattr(idea, "model_dump"):
        return idea.model_dump(mode="json")
    return dict(idea) if isinstance(idea, dict) else {}


def canonical_signal_id(idea: dict[str, Any], *, source: ResearchSource, sentinel_asset: dict[str, Any] | None = None) -> str:
    opp_key = str(idea.get("opportunity_key") or "").strip()
    if opp_key:
        return f"{source}:{opp_key}"
    symbol = str((sentinel_asset or {}).get("mint") or idea.get("symbol") or "UNKNOWN").strip()
    exchange = str(idea.get("exchange") or ("coingecko" if source == "sentinel" else "hyperliquid")).strip().lower()
    timeframe = str(idea.get("timeframe") or "4h").strip().lower()
    direction = str(idea.get("direction") or "Long").strip().lower()
    candle_time = str(idea.get("signal_candle_time") or idea.get("history_created_at") or "").strip()
    return f"{source}:{exchange}:{symbol}:{timeframe}:{direction}:{candle_time}"


def valid_trade_geometry(idea: dict[str, Any]) -> bool:
    entry = idea.get("entry_zone")
    if not isinstance(entry, (list, tuple)) or len(entry) != 2:
        return False
    low, high = _num(entry[0]), _num(entry[1])
    stop = _num(idea.get("stop_loss"))
    tp1 = _num(idea.get("take_profit_1"))
    tp2 = _num(idea.get("take_profit_2"))
    if any(v is None or v <= 0 for v in (low, high, stop, tp1, tp2)):
        return False
    direction = str(idea.get("direction") or "").strip().lower()
    if direction == "long":
        return stop < low <= high < tp1 <= tp2
    if direction == "short":
        return tp2 <= tp1 < low <= high < stop
    return False


def is_eligible_for_ai_research(
    idea: Any,
    *,
    source: ResearchSource,
    sentinel_asset: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Strict gate: only independently validated READY quantitative signals may invoke the LLM."""
    data = dump_idea(idea)
    if not data:
        return False, "Missing signal payload."

    direction = str(data.get("direction") or "").strip().lower()
    if direction not in {"long", "short"}:
        return False, "Unsupported or missing trade direction."

    decision = str(data.get("strategy_decision") or "").strip().upper()
    entry_status = str(data.get("entry_status") or "").strip().upper()

    # Reject developing, unconfirmed, shadow, rejected, or non-READY setups unconditionally.
    if entry_status != "READY":
        return False, f"Entry status '{entry_status or 'UNKNOWN'}' is not READY; LLM invocation blocked."
    if decision and decision != "TRADE":
        return False, f"Strategy decision '{decision}' is not TRADE; LLM invocation blocked."
    if not valid_trade_geometry(data):
        return False, "Incomplete or inconsistent trade levels; LLM invocation blocked."

    score = _num(data.get("confidence_score") if data.get("confidence_score") is not None else data.get("setup_score"))
    if score is None or score < 65.0:
        return False, "Setup score below confirmed threshold; LLM invocation blocked."

    if source == "sentinel":
        if direction != "long":
            return False, "Sentinel only permits spot LONG setups."
        if sentinel_asset is not None:
            if sentinel_asset.get("qualified") is not True:
                return False, "Sentinel asset is not qualified; LLM invocation blocked."
            if sentinel_asset.get("stale") is True:
                return False, "Sentinel asset data is stale; LLM invocation blocked."
            if str(sentinel_asset.get("state") or "").upper() not in {"ESTABLISHED", "EMERGING"}:
                return False, f"Sentinel asset state '{sentinel_asset.get('state')}' is not eligible for AI research."

    return True, "Eligible confirmed READY signal."


def quantitative_snapshot(idea: dict[str, Any], *, source: ResearchSource, sentinel_asset: dict[str, Any] | None = None) -> dict[str, Any]:
    """Immutable read-only snapshot of quantitative outputs (AI may never alter these)."""
    entry = list(idea.get("entry_zone") or [])
    low, high = (_num(entry[0]), _num(entry[1])) if len(entry) == 2 else (None, None)
    stop = _num(idea.get("stop_loss"))
    tp1 = _num(idea.get("take_profit_1"))
    tp2 = _num(idea.get("take_profit_2"))
    mid = (low + high) / 2.0 if low is not None and high is not None else None
    direction = "Short" if str(idea.get("direction") or "").lower() == "short" else "Long"
    rr1 = None
    rr2 = None
    if mid is not None and stop is not None and abs(mid - stop) > 0:
        risk = abs(mid - stop)
        if tp1 is not None:
            rr1 = round(max(0.0, (tp1 - mid if direction == "Long" else mid - tp1) / risk), 2)
        if tp2 is not None:
            rr2 = round(max(0.0, (tp2 - mid if direction == "Long" else mid - tp2) / risk), 2)

    symbol = str((sentinel_asset or {}).get("symbol") or idea.get("symbol") or "").upper()
    return {
        "source": source,
        "symbol": symbol,
        "mint": (sentinel_asset or {}).get("mint") if source == "sentinel" else None,
        "exchange": idea.get("exchange") or ("coingecko" if source == "sentinel" else "hyperliquid"),
        "timeframe": str(idea.get("timeframe") or "4h").upper(),
        "direction": direction,
        "market_type": "spot" if source == "sentinel" else "perpetual",
        "entry_zone": [low, high] if low is not None and high is not None else [],
        "entry_midpoint": round(mid, 6) if mid is not None else None,
        "stop_loss": stop,
        "take_profit_1": tp1,
        "take_profit_2": tp2,
        "rr1": rr1,
        "rr2": rr2 if rr2 is not None else _num(idea.get("risk_reward_ratio")),
        "setup_score": _num(idea.get("setup_score") if idea.get("setup_score") is not None else idea.get("confidence_score")),
        "confidence_score": _num(idea.get("confidence_score") if idea.get("confidence_score") is not None else idea.get("setup_score")),
        "setup_grade": idea.get("setup_grade"),
        "setup_family": idea.get("setup_family"),
        "market_regime": idea.get("market_regime") or idea.get("regime_type"),
        "higher_timeframe_bias": idea.get("higher_timeframe_bias"),
        "trend_alignment": idea.get("trend_alignment"),
        "entry_status": idea.get("entry_status"),
        "invalid_condition": idea.get("invalid_condition"),
    }


def _sentinel_onchain_evidence(sentinel_asset: dict[str, Any] | None) -> dict[str, Any] | None:
    if not sentinel_asset:
        return None
    market = sentinel_asset.get("market_research") or {}
    primary = next(
        (p for p in (market.get("pools") or []) if p.get("address") == sentinel_asset.get("pool_address")),
        (market.get("pools") or [None])[0],
    )
    tx24 = (primary or {}).get("transactions", {}).get("h24") or {}
    security = sentinel_asset.get("security") or {}
    return {
        "symbol": sentinel_asset.get("symbol"),
        "name": sentinel_asset.get("name"),
        "tier": sentinel_asset.get("state"),
        "price_usd": _num(sentinel_asset.get("price_usd")),
        "price_change_24h_pct": _num(sentinel_asset.get("price_change_24h")),
        "market_cap_usd": _num(sentinel_asset.get("market_cap_usd")),
        "fdv_usd": _num(sentinel_asset.get("fdv_usd")),
        "primary_pool_liquidity_usd": _num(sentinel_asset.get("liquidity_usd")),
        "primary_pool_volume_24h_usd": _num(sentinel_asset.get("volume_24h_usd")),
        "pool_age_days": _num(sentinel_asset.get("pool_age_days")),
        "transactions_24h": _num(sentinel_asset.get("transactions_24h")),
        "primary_pool": {
            "dex": (primary or {}).get("dex"),
            "pair": (primary or {}).get("name"),
            "buys_24h": tx24.get("buys"),
            "sells_24h": tx24.get("sells"),
            "unique_traders_24h": tx24.get("unique_traders"),
        } if primary else None,
        "security": {
            "status": security.get("status", "unverified"),
            "honeypot": security.get("honeypot"),
            "mint_authority_revoked": security.get("mint_authority_revoked"),
            "freeze_authority_revoked": security.get("freeze_authority_revoked"),
            "holder_count": security.get("holder_count"),
            "top_10_percentage": _num(security.get("top_10_percentage")),
        },
    }


def build_verified_evidence_bundle(
    idea: Any,
    *,
    source: ResearchSource,
    sentinel_asset: dict[str, Any] | None = None,
    analysis_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble strictly verified, secret-free quantitative + on-chain evidence for LLM or fallback."""
    data = dump_idea(idea)
    snap = quantitative_snapshot(data, source=source, sentinel_asset=sentinel_asset)
    qe = data.get("quantitative_evidence") if isinstance(data.get("quantitative_evidence"), dict) else {}
    ctx = analysis_context or {}

    support_zones = ctx.get("support_zones") or []
    resistance_zones = ctx.get("resistance_zones") or []
    sweeps = ctx.get("liquidity_sweeps") or []

    tp1_val = snap["take_profit_1"]
    tp2_val = snap["take_profit_2"]
    is_single_target = (
        tp1_val is not None
        and tp2_val is not None
        and abs(float(tp1_val) - float(tp2_val)) < 1e-12
    )
    target_execution = {
        "execution_mode": "single_target_full_exit" if is_single_target else "two_stage_50_50",
        "tp1_allocation_pct": 100 if is_single_target else 50,
        "tp2_allocation_pct": 0 if is_single_target else 50,
        "runner_stop_policy": "full_exit_at_single_target" if is_single_target else "remains_at_original_stop_unless_managed",
    }
    signal_timestamp = data.get("signal_candle_time") or data.get("history_created_at") or data.get("executable_at")

    bundle: dict[str, Any] = {
        "source": source,
        "signal_timestamp": str(signal_timestamp) if signal_timestamp else None,
        "quantitative_trade": snap,
        "target_execution": target_execution,
        "recorded_reason": data.get("reason") or "",
        "invalidation_condition": data.get("invalid_condition") or "",
        "regime_details": qe.get("market_regime") or {
            "regime_type": data.get("regime_type") or data.get("market_regime"),
            "label": data.get("regime_label"),
            "score": _num(data.get("regime_score")),
            "confidence_score": _num(data.get("regime_confidence_score") or data.get("regime_confidence")),
            "structure": data.get("regime_structure") or ctx.get("structure"),
            "bias": data.get("regime_bias"),
            "is_transition": bool(data.get("is_regime_transition")),
            "explanation": data.get("regime_explanation"),
        },
        "higher_timeframe_bias": qe.get("higher_timeframe_bias") or {
            "bias": data.get("higher_timeframe_bias"),
            "trend_alignment": data.get("trend_alignment"),
        },
        "support_resistance": qe.get("support_resistance") or {
            "nearest_support": support_zones[0] if support_zones else None,
            "nearest_resistance": resistance_zones[0] if resistance_zones else None,
        },
        "liquidity_sweep": qe.get("liquidity_sweep") or (sweeps[-1] if sweeps else None),
        "trigger_and_retest": qe.get("trigger_and_retest") or {
            "trigger_summary": data.get("reason"),
            "entry_status": data.get("entry_status"),
            "entry_quality_reason": data.get("entry_quality_reason"),
        },
        "entry_selection": qe.get("entry_selection") or {
            "entry_zone": snap["entry_zone"],
            "midpoint": snap["entry_midpoint"],
            "basis": None,
        },
        "stop_loss_placement": qe.get("stop_loss_placement") or {
            "stop_loss": snap["stop_loss"],
            "anchor_level": None,
            "basis": None,
        },
        "profit_targets": qe.get("profit_targets") or {
            "tp1": {"price": snap["take_profit_1"], "rr": snap["rr1"], "basis": None},
            "tp2": {"price": snap["take_profit_2"], "rr": snap["rr2"], "basis": None},
            "rr_basis": "Entry-zone midpoint; price distance before fees and slippage.",
        },
        "volume_and_momentum": qe.get("volume_and_momentum") or {
            "move_maturity": data.get("move_maturity"),
            "exhaustion_risk": data.get("exhaustion_risk"),
        },
        "setup_scoring": qe.get("setup_scoring") or {
            "final_score": snap["setup_score"],
            "setup_grade": snap["setup_grade"],
            "confirmations": list(data.get("reversal_confirmations") or []),
            "downgraded_reasons": list(data.get("downgraded_reasons") or []),
        },
        "market_volume_24h": _num(data.get("market_volume_24h")),
    }
    if source == "sentinel":
        bundle["onchain_context"] = _sentinel_onchain_evidence(sentinel_asset)
    return bundle


def signal_material_fingerprint(
    idea: Any,
    *,
    source: ResearchSource,
    sentinel_asset: dict[str, Any] | None = None,
    knowledge_base_version: str | None = None,
) -> str:
    """Stable hash of material quantitative signal parameters plus Knowledge Base version.

    Changes ONLY when the quantitative engine confirms a material change to the valid signal
    or when the SwiftChart Intelligence Knowledge Base version is updated.
    Routine market refreshes or minor price ticks do NOT change the fingerprint.
    """
    data = dump_idea(idea)
    snap = quantitative_snapshot(data, source=source, sentinel_asset=sentinel_asset)
    kb_version = knowledge_base_version or get_knowledge_base_version()
    material = {
        "knowledge_base_version": kb_version,
        "source": source,
        "symbol": snap["symbol"],
        "mint": snap["mint"],
        "timeframe": snap["timeframe"],
        "direction": snap["direction"],
        "entry_zone": snap["entry_zone"],
        "stop_loss": snap["stop_loss"],
        "take_profit_1": snap["take_profit_1"],
        "take_profit_2": snap["take_profit_2"],
        "setup_score": snap["setup_score"],
        "market_regime": snap["market_regime"],
        "higher_timeframe_bias": snap["higher_timeframe_bias"],
        "setup_family": snap["setup_family"],
        "invalid_condition": snap["invalid_condition"],
        "reason": data.get("reason") or "",
    }
    if source == "sentinel" and sentinel_asset:
        # Bucket liquidity/volume broadly so routine refresh noise does not regenerate reports.
        liq = _num(sentinel_asset.get("liquidity_usd")) or 0.0
        vol = _num(sentinel_asset.get("volume_24h_usd")) or 0.0
        sec = sentinel_asset.get("security") or {}
        material["sentinel_material"] = {
            "tier": sentinel_asset.get("state"),
            "pool_address": sentinel_asset.get("pool_address"),
            "liq_bucket": round(liq / 250_000),
            "vol_bucket": round(vol / 250_000),
            "honeypot": sec.get("honeypot"),
        }
    encoded = json.dumps(material, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]
