import asyncio
from datetime import UTC
import logging

from fastapi import APIRouter, HTTPException, Query

from app.config import SUPPORTED_TIMEFRAMES, get_settings
from app.services.crypto_work import run_crypto_work, run_api_read
from app.exchanges.hl_budget import interactive
from app.exchanges.base import MarketDataUnavailable
from app.models.schemas import Candle, Market, RiskSettings
from app.services.alert_dedupe import setup_fingerprint
from app.services.liquidity_filter import skip_low_volume_market
from app.services.market_analysis import (
    MarketAnalysisUnavailable,
    analyze_market_read_only,
    base_asset_symbol as _base_asset_symbol,
    global_regime_score,
    higher_timeframes_for,
    market_for_symbol as _market_for_symbol,
    selected_exchange as _selected_exchange,
    symbol_for_exchange as _symbol_for_exchange,
)
from app.services.market_data import get_candles_cached, get_markets_cached
from app.services.scanner import cached_top_ideas
from app.services.scanner import selected_exchanges as scan_selected_exchanges
from app.services.scanner import trigger_top_ideas_refresh
from app.services.signal_limits import cap_production_cohorts
from app.services.trade_history import list_active_crypto_trades, save_signal_reviews, save_trade_ideas

router = APIRouter()
logger = logging.getLogger(__name__)
async def _interactive_read(request, seconds):
    token = interactive.set(True)
    try:
        async with asyncio.timeout(seconds):
            return await request
    except (TimeoutError, MarketDataUnavailable) as exc:
        raise HTTPException(status_code=503, detail="Fresh market data unavailable. Please retry shortly.",
                            headers={"Retry-After": "3", "Cache-Control": "no-store"}) from exc
    finally:
        interactive.reset(token)


async def _safe_candles(exchange: str, symbol: str, timeframe: str, limit: int):
    return await get_candles_cached(exchange, symbol, timeframe, limit)


async def _skip_low_volume_symbol(exchange: str, symbol: str) -> bool:
    market = await _market_for_symbol(exchange, symbol)
    if market is None:
        logger.info("Skipping %s: perp volume below $100k", symbol.upper())
        return True
    return skip_low_volume_market(market)


def _unique_display_ideas(ideas: list) -> list:
    seen = set()
    unique = []
    for idea in ideas:
        key = setup_fingerprint(idea)
        if key in seen:
            continue
        seen.add(key)
        unique.append(idea)
    return unique


def _tp1_hit_after_signal(idea, candles) -> bool:
    if candles is None or candles.empty or idea.signal_candle_time is None:
        return False
    signal_time = idea.signal_candle_time
    if signal_time.tzinfo is None:
        signal_time = signal_time.replace(tzinfo=UTC)
    relevant = candles[candles["timestamp"] >= signal_time]
    if relevant.empty:
        return False
    target = float(idea.take_profit_1)
    if str(idea.direction).lower() == "long":
        return float(relevant["high"].max()) >= target
    return float(relevant["low"].min()) <= target


async def _exclude_tp1_hits(ideas: list) -> tuple[list, int]:
    async def is_still_active(idea) -> bool:
        try:
            candles = await get_candles_cached(idea.exchange, idea.symbol, idea.timeframe, 3)
            return not _tp1_hit_after_signal(idea, candles)
        except Exception:
            logger.exception(
                "Could not check TP1 lifecycle for %s %s on %s",
                idea.symbol,
                idea.timeframe,
                idea.exchange,
            )
            return True

    active_flags = await asyncio.gather(*(is_still_active(idea) for idea in ideas))
    active = [idea for idea, keep in zip(ideas, active_flags) if keep]
    return active, len(ideas) - len(active)


@router.get("/markets", response_model=list[Market])
async def markets(exchange: str = Query(default="hyperliquid")):
    selected_exchange = _selected_exchange(exchange)
    try:
        if selected_exchange == "all":
            markets = []
            for current_exchange in scan_selected_exchanges("all"):
                markets.extend(await get_markets_cached(current_exchange))
            return markets
        return await get_markets_cached(selected_exchange)
    except MarketDataUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not fetch markets from %s", selected_exchange)
        raise HTTPException(status_code=502, detail=f"Could not fetch markets from {selected_exchange}. Please try again shortly.") from exc


@router.get("/candles", response_model=list[Candle])
async def candles(
    exchange: str = Query(default="hyperliquid"),
    symbol: str = Query(default="SOLUSDT"),
    timeframe: str = Query(default="4h"),
    limit: int = Query(default=240, ge=50, le=1000),
):
    if timeframe.lower() not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unsupported timeframe. Use one of: {', '.join(SUPPORTED_TIMEFRAMES)}")
    selected_exchange = _selected_exchange(exchange)
    try:
        candle_exchange = "hyperliquid" if selected_exchange == "all" else selected_exchange
        candle_symbol = _symbol_for_exchange(candle_exchange, symbol)
        df = await _interactive_read(_safe_candles(candle_exchange, candle_symbol, timeframe, limit), 7)
        return df.to_dict("records")
    except HTTPException:
        raise
    except MarketDataUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Could not fetch candles for %s %s on %s", symbol, timeframe, selected_exchange)
        raise HTTPException(status_code=502, detail="Could not fetch candles. Please try again shortly.") from exc


@router.get("/analyze")
async def analyze(
    exchange: str = Query(default="hyperliquid"),
    symbol: str = Query(default="SOLUSDT"),
    timeframe: str = Query(default="4h"),
    account_size: float | None = None,
    risk_per_trade_pct: float | None = None,
    min_rr: float | None = None,
    max_open_trades: int | None = None,
):
    if timeframe.lower() not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unsupported timeframe. Use one of: {', '.join(SUPPORTED_TIMEFRAMES)}")
    settings = get_settings()
    risk = RiskSettings(
        account_size=account_size or settings.default_account_size,
        risk_per_trade_pct=risk_per_trade_pct or settings.default_risk_per_trade,
        min_rr=min_rr or settings.default_min_rr,
        max_open_trades=max_open_trades or settings.default_max_open_trades,
        preferred_timeframe=timeframe,
    )
    try:
        try:
            analysis = await _interactive_read(analyze_market_read_only(
                exchange=exchange,
                symbol=symbol,
                timeframe=timeframe,
                risk=risk,
            ), 28)
        except MarketAnalysisUnavailable as unavailable:
            if not unavailable.found_market:
                base_asset = _base_asset_symbol(symbol)
                raise HTTPException(
                    status_code=422,
                    detail=f"{base_asset or 'This asset'} is not currently available for analysis. Try BTC, ETH, SOL, BNB, or another listed Hyperliquid market.",
                )
            if isinstance(unavailable.last_error, MarketDataUnavailable):
                raise HTTPException(status_code=503, detail=str(unavailable.last_error))
            base_asset = _base_asset_symbol(symbol)
            raise HTTPException(
                status_code=422,
                detail=f"{base_asset or 'This asset'} is not currently available for analysis. Try BTC, ETH, SOL, BNB, or another listed Hyperliquid market.",
            )
        from app.strategy.geometry import check_plan
        analysis.trade_ideas = cap_production_cohorts([i for i in analysis.trade_ideas if check_plan(i).valid])
        diagnostics = []
        saved_ids = await run_crypto_work(save_trade_ideas, analysis.trade_ideas, diagnostics=diagnostics)
        failures = {r.get("opportunity_key") for r in diagnostics if r["decision"] == "ADMISSION_FAILED"}
        excluded = failures | {r.get("opportunity_key") for r in diagnostics
                               if r["decision"] in {"INVALID_GEOMETRY", "HISTORICAL"}}
        if excluded:
            analysis.trade_ideas = [i for i in analysis.trade_ideas if i.opportunity_key not in excluded]
            if failures and not analysis.trade_ideas:
                raise HTTPException(status_code=503, detail="Signal admission failed. Retry the scan.")
        saved_reviews = await run_crypto_work(save_signal_reviews, analysis.rejected_signals)
        if analysis.trade_ideas:
            try:
                from app.services.ai_research import get_ai_research_service
                get_ai_research_service().schedule_batch(analysis.trade_ideas, source="scan")
            except Exception:
                logger.warning("Post-signal AI research scheduling failed after manual scan", exc_info=True)
        logger.info("Analysis generated %s ideas, rejected %s, and saved %s ideas/%s reviews for %s %s on %s", len(analysis.trade_ideas), len(analysis.rejected_signals), len(saved_ids), saved_reviews, symbol, timeframe, analysis.exchange)
        return analysis
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Could not analyze %s %s on %s", symbol, timeframe, exchange)
        raise HTTPException(status_code=502, detail="Could not analyze symbol. Please try again shortly.") from exc


@router.get("/top-ideas")
async def top_ideas(
    exchange: str = Query(default="hyperliquid"),
    timeframe: str = Query(default="4h"),
    symbols: str | None = Query(default=None, description="Comma-separated symbols"),
):
    if timeframe.lower() not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unsupported timeframe. Use one of: {', '.join(SUPPORTED_TIMEFRAMES)}")
    selected_exchange = _selected_exchange(exchange)
    result = await cached_top_ideas(selected_exchange, timeframe)
    ideas = _unique_display_ideas(result.get("ideas", []))
    ideas, tp1_removed = await _interactive_read(_exclude_tp1_hits(ideas), 7)
    pending_setups = result.get("pending_setups", [])
    if symbols:
        selected_symbols = {item.strip().upper() for item in symbols.split(",") if item.strip()}
        ideas = [idea for idea in ideas if getattr(idea, "symbol", "").upper() in selected_symbols]
        pending_setups = [setup for setup in pending_setups if getattr(setup, "symbol", "").upper() in selected_symbols]
    research_reports: dict = {}
    try:
        from app.services.ai_research import get_ai_research_service
        ai_service = get_ai_research_service()
        for idea in ideas:
            cached = await run_api_read(ai_service.get_cached, idea, source="scan")
            if cached is not None:
                key = getattr(idea, "opportunity_key", None) or cached.signal_id
                research_reports[key] = cached.model_dump(mode="json")
    except Exception:
        pass
    return {
        **result,
        "ideas": ideas,
        "pending_setups": pending_setups,
        "tp1_removed": tp1_removed,
        "research_reports": research_reports,
    }


@router.post("/top-ideas/refresh")
async def refresh_top_ideas(
    exchange: str = Query(default="hyperliquid"),
    timeframe: str = Query(default="4h"),
):
    if timeframe.lower() not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unsupported timeframe. Use one of: {', '.join(SUPPORTED_TIMEFRAMES)}")
    return trigger_top_ideas_refresh(_selected_exchange(exchange), timeframe)


@router.get("/active-crypto-trades")
async def active_crypto_trades(
    exchange: str = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=100),
    symbol: str | None = None,
):
    trades = await run_api_read(list_active_crypto_trades, exchange=exchange, limit=limit, symbol=symbol)
    if trades:
        from app.services.ai_research import canonical_signal_id, get_ai_research_service

        research_service = get_ai_research_service()

        def _attach_cached(rows: list[dict]) -> list[dict]:
            enriched = []
            for row in rows:
                item = dict(row)
                cid = canonical_signal_id(item, source="scan")
                cached = research_service.get_cached_by_id(cid)
                if cached is not None:
                    item["ai_research"] = cached.model_dump(mode="json")
                enriched.append(item)
            return enriched

        trades = await run_api_read(_attach_cached, trades)
    return {"trades": trades, "count": len(trades), "source": "telegram-canonical"}


@router.get("/top-ideas/refresh")
async def refresh_top_ideas_get(
    exchange: str = Query(default="hyperliquid"),
    timeframe: str = Query(default="4h"),
):
    if timeframe.lower() not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"Unsupported timeframe. Use one of: {', '.join(SUPPORTED_TIMEFRAMES)}")
    return trigger_top_ideas_refresh(_selected_exchange(exchange), timeframe)
