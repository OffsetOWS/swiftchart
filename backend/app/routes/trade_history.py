from fastapi import APIRouter, HTTPException, Query
from app.services.crypto_work import run_crypto_work, run_api_read

from app.models.schemas import TradeHistoryPage, TradeHistoryRecord, TradeIdea, TradeStats
from app.services.strategy_experiments import strict_trend_short_shadow_report
from app.services.strategy_v2_analytics import strategy_edge_registry_report, strategy_v2_performance_report
from app.services.trade_history import check_trade_outcomes, get_trade_history, query_trade_history, replay_trade_outcomes, save_trade_ideas, stats

router = APIRouter()


@router.get("/trade-history", response_model=TradeHistoryPage)
async def trade_history(
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    exchange: str | None = Query(default=None),
    direction: str | None = Query(default=None),
    status: str | None = Query(default=None),
    result: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=250),
    sort: str = Query(default="desc", pattern="^(asc|desc)$"),
):
    return await run_api_read(query_trade_history,
        {
            "symbol": symbol,
            "timeframe": timeframe,
            "exchange": None if exchange == "all" else exchange,
            "direction": direction,
            "status": status,
            "result": result,
            "date_from": date_from,
            "date_to": date_to,
        },
        page=page,
        limit=limit,
        sort=sort,
    )


@router.post("/trade-history")
async def trade_history_save(idea: TradeIdea):
    from app.config import get_settings
    from app.strategy.geometry import validate
    check = validate(idea.direction, *idea.entry_zone, idea.stop_loss, idea.take_profit_1,
                     idea.take_profit_2, family=idea.setup_family, decimals=idea.price_decimals,
                     min_rr=1.5 if idea.setup_family == "bounce_long" else get_settings().default_min_rr)
    if not check.valid:
        raise HTTPException(status_code=422, detail=check.reason)
    ids = await run_crypto_work(save_trade_ideas, [idea])
    return {"saved": len(ids), "ids": ids}


@router.get("/trade-history/{trade_id}", response_model=TradeHistoryRecord)
async def trade_history_detail(trade_id: int):
    record = await run_api_read(get_trade_history, trade_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Trade idea not found.")
    return record


@router.post("/trade-history/check")
async def trade_history_check():
    return await check_trade_outcomes()


@router.post("/trade-history/replay")
async def trade_history_replay(days: int = Query(default=30, ge=1, le=365)):
    return await replay_trade_outcomes(days=days)


@router.get("/trade-stats", response_model=TradeStats)
async def trade_stats():
    return await run_crypto_work(stats)


@router.get("/trade-stats/experiments/strict-trend-short")
async def strict_trend_short_experiment():
    return await run_crypto_work(strict_trend_short_shadow_report)


@router.get("/trade-stats/v2/edge-registry")
async def v2_edge_registry():
    return await run_crypto_work(strategy_edge_registry_report)


@router.get("/trade-stats/v2/strategy-performance")
async def v2_strategy_performance():
    return await run_crypto_work(strategy_v2_performance_report)
