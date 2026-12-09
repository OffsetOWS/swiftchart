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
from app.services.scanner import read_cached_top_ideas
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


def _find_confirmed_scan_signal(req: SignalResearchRequest) -> Any | None:
    exchanges = [req.exchange.lower()] if req.exchange and req.exchange.lower() != "all" else ["all", "hyperliquid", "variational"]
    tf = (req.timeframe or "4h").lower()
    target_symbol = (req.symbol or "").strip().upper()
    target_id = (req.signal_id or "").strip()

    for exch in exchanges:
        cached = read_cached_top_ideas(exch, tf)
        for idea in cached.get("ideas") or []:
            idea_dict = idea.model_dump(mode="json") if hasattr(idea, "model_dump") else dict(idea)
            cid = canonical_signal_id(idea_dict, source="scan")
            opp_key = str(idea_dict.get("opportunity_key") or "")
            if target_id and target_id in {cid, opp_key}:
                return idea_dict
            if target_symbol and str(idea_dict.get("symbol") or "").upper() == target_symbol:
                return idea_dict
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
        idea = _find_confirmed_scan_signal(req)
        if idea is None:
            raise HTTPException(
                status_code=404,
                detail="Confirmed READY Scan signal not found; AI research only activates for validated READY setups.",
            )
        envelope = await service.get_or_schedule(idea, source="scan")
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
