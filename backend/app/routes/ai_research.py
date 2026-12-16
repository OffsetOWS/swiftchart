"""Shared AI Research API endpoints for SwiftChart Crypto Scan and Sentinel."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.ai_research import (
    AIResearchEnvelope,
    canonical_signal_id,
    get_ai_research_service,
    is_eligible_for_ai_research,
)
from app.services.crypto_work import run_api_read
from app.services.scanner import read_cached_top_ideas
from app.services.trade_history import find_active_ready_crypto_trade, list_active_crypto_trades
from app.sentinel.config import get_sentinel_settings
from app.sentinel.service import get_sentinel_service

router = APIRouter(prefix="/research")


class SignalResearchRequest(BaseModel):
    source: Literal["scan", "sentinel"]
    signal_id: str | None = None
    symbol: str | None = None
    timeframe: str = "4h"
    exchange: str = "all"
    mint: str | None = None


def _norm_symbol(value: str | None) -> str:
    return "".join(ch for ch in str(value or "").upper() if ch.isalnum())


def _normalize_active_trade_for_research(row: dict[str, Any]) -> dict[str, Any]:
    """Adapt a persisted active READY trade_ideas record to the canonical scan signal shape."""
    normalized = dict(row)
    low = normalized.get("entry_zone_low")
    high = normalized.get("entry_zone_high")
    if normalized.get("entry_zone") is None and low is not None and high is not None:
        normalized["entry_zone"] = [float(low), float(high)]
    if not normalized.get("setup_type") and normalized.get("setup_family"):
        normalized["setup_type"] = normalized["setup_family"]
    if normalized.get("confidence_score") is None:
        if normalized.get("confidence") is not None:
            normalized["confidence_score"] = normalized["confidence"]
        elif normalized.get("setup_score") is not None:
            normalized["confidence_score"] = normalized["setup_score"]
    if not normalized.get("history_created_at") and normalized.get("created_at"):
        normalized["history_created_at"] = normalized["created_at"]
    if normalized.get("take_profit_2") is None and normalized.get("take_profit_1") is not None:
        if str(normalized.get("setup_family") or "").strip().lower() == "bounce_long":
            normalized["take_profit_2"] = normalized["take_profit_1"]
    return normalized


async def _find_confirmed_scan_signal(req: SignalResearchRequest) -> Any | None:
    exchanges = [req.exchange.lower()] if req.exchange and req.exchange.lower() != "all" else ["all", "hyperliquid", "variational"]
    tf = (req.timeframe or "4h").lower()
    target_symbol = _norm_symbol(req.symbol)
    target_id = (req.signal_id or "").strip()

    for exch in exchanges:
        cached = read_cached_top_ideas(exch, tf)
        for idea in cached.get("ideas") or []:
            idea_dict = idea.model_dump(mode="json") if hasattr(idea, "model_dump") else dict(idea)
            cid = canonical_signal_id(idea_dict, source="scan")
            opp_key = str(idea_dict.get("opportunity_key") or "")
            if target_id and target_id in {cid, opp_key}:
                return idea_dict
            if target_symbol and _norm_symbol(idea_dict.get("symbol")) == target_symbol:
                return idea_dict

    # Fallback to persisted canonical active READY crypto trades (e.g., outside the
    # latest 45-market rotating scan window or after API restart). Strictly restricted
    # to active TRADE + READY records so developing/rejected/closed rows never trigger AI.
    query_exchange = req.exchange.lower() if req.exchange and req.exchange.lower() != "all" else "all"
    active_trades = await run_api_read(list_active_crypto_trades, exchange=query_exchange, limit=100)
    for row in active_trades or []:
        if str(row.get("strategy_decision") or "").strip().upper() != "TRADE":
            continue
        if str(row.get("entry_status") or "").strip().upper() != "READY":
            continue
        if str(row.get("lifecycle_status") or "").strip().lower() not in {"active", "tp1_hit"}:
            continue
        candidate = _normalize_active_trade_for_research(row)
        cid = canonical_signal_id(candidate, source="scan")
        opp_key = str(candidate.get("opportunity_key") or "")
        row_id = str(candidate.get("id") or "")
        if target_id and target_id in {cid, opp_key, row_id}:
            return candidate
        if target_symbol and _norm_symbol(candidate.get("symbol")) == target_symbol:
            row_tf = str(candidate.get("timeframe") or "4h").lower()
            if not tf or row_tf == tf:
                return candidate

    # Final fallback: fresh manual `/api/analyze` READY trade persisted in `trade_ideas`
    # prior to Telegram dispatch. Strictly requires active TRADE + READY + OPEN.
    direct_row = await run_api_read(
        find_active_ready_crypto_trade,
        signal_id=target_id or None,
        symbol=req.symbol or None,
        timeframe=tf or None,
        exchange=query_exchange,
    )
    if direct_row is None and target_id and target_symbol:
        direct_row = await run_api_read(
            find_active_ready_crypto_trade,
            signal_id=None,
            symbol=req.symbol,
            timeframe=tf or None,
            exchange=query_exchange,
        )
    if direct_row is not None:
        return _normalize_active_trade_for_research(direct_row)
    return None


async def _find_confirmed_sentinel_signal(req: SignalResearchRequest) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    if not get_sentinel_settings().sentinel_enabled or not req.mint:
        return None, None, None
    service = get_sentinel_service()
    asset = await service.asset(req.mint)
    if not asset or asset.get("qualified") is not True or asset.get("stale"):
        return None, None, None
    tf = (req.timeframe or "4h").lower()
    for row in asset.get("analysis") or []:
        if str(row.get("timeframe") or "").lower() != tf:
            continue
        research_ctx = row.get("research") if isinstance(row.get("research"), dict) else None
        for op in row.get("opportunities") or []:
            eligible, _ = is_eligible_for_ai_research(op, source="sentinel", sentinel_asset=asset)
            if eligible:
                return op, asset, research_ctx
    return None, None, None


@router.get("/usage")
async def research_usage():
    service = get_ai_research_service()
    return await asyncio.to_thread(service.usage_summary)


@router.get("/reports/{signal_id:path}", response_model=AIResearchEnvelope)
async def get_cached_research_report(signal_id: str):
    service = get_ai_research_service()
    report = await asyncio.to_thread(service.get_cached_by_id, signal_id)
    if report is None:
        raise HTTPException(status_code=404, detail="No cached AI research report found for this signal.")
    return report


@router.post("/signal", response_model=AIResearchEnvelope)
async def get_or_schedule_signal_research(req: SignalResearchRequest):
    """Fetch cached AI research or schedule async generation for a verified READY signal only."""
    service = get_ai_research_service()

    if req.signal_id:
        cached = await asyncio.to_thread(service.get_cached_by_id, req.signal_id)
        if cached is not None:
            return cached

    if req.source == "scan":
        idea = await _find_confirmed_scan_signal(req)
        if idea is None:
            raise HTTPException(
                status_code=404,
                detail="Confirmed READY Scan signal not found; AI research only activates for validated READY setups.",
            )
        persisted_ctx = None
        if service.historical_intelligence.enabled:
            def _load_persisted_scan_context():
                try:
                    from app.services.ai_research.gate import canonical_signal_id, dump_idea
                    from app.services.historical_intelligence import load_decision_context
                    from app.utils.database import get_connection
                    idea_data = dump_idea(idea)
                    sig_id = req.signal_id or canonical_signal_id(idea_data, source="scan")
                    with get_connection() as conn:
                        return load_decision_context(
                            conn,
                            signal_id=sig_id,
                            opportunity_key=idea_data.get("opportunity_key"),
                            trade_idea_id=idea_data.get("id") or idea_data.get("trade_idea_id"),
                        )
                except Exception:
                    return None
            persisted_ctx = await asyncio.to_thread(_load_persisted_scan_context)
        envelope = await service.get_or_schedule(idea, source="scan", analysis_context=persisted_ctx)
    else:
        idea, asset, research_ctx = await _find_confirmed_sentinel_signal(req)
        if idea is None or asset is None:
            raise HTTPException(
                status_code=404,
                detail="Confirmed READY Sentinel signal not found; AI research only activates for qualified READY spot setups.",
            )
        envelope = await service.get_or_schedule(
            idea,
            source="sentinel",
            sentinel_asset=asset,
            analysis_context=research_ctx,
        )

    if envelope is None:
        raise HTTPException(
            status_code=422,
            detail="Signal is not eligible for AI research (must be a confirmed READY signal).",
        )
    return envelope
