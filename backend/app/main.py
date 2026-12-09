from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.middleware.rate_limit import InMemoryRateLimitMiddleware
from app.routes.ai_research import router as ai_research_router
from app.routes.genlayer import router as genlayer_router
from app.routes.market_intelligence import router as market_intelligence_router
from app.routes.markets import router as markets_router
from app.routes.paper_trades import router as paper_trades_router
from app.routes.trade_history import router as trade_history_router
from app.services.crypto_lifecycle import start_crypto_lifecycle_worker
from app.services.scanner import start_background_scanner
from app.utils.database import init_db
from app.utils.secure_logging import install_secure_logging
from app.routes.sentinel import router as sentinel_router
from app.sentinel.service import start_sentinel_worker, stop_sentinel_worker

settings = get_settings()

app = FastAPI(title=settings.app_name)
frontend_origins = [origin.strip() for origin in settings.frontend_origins.split(",") if origin.strip()]

app.add_middleware(InMemoryRateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_credentials="*" not in frontend_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup() -> None:
    install_secure_logging()
    init_db()
    start_background_scanner()
    start_crypto_lifecycle_worker()
    start_sentinel_worker()


@app.on_event("shutdown")
async def shutdown_sentinel() -> None:
    await stop_sentinel_worker()


@app.get("/health")
def health():
    return {
        "status": "ok",
        "environment": settings.environment,
        "live_trading_enabled": settings.live_trading_enabled,
    }


app.include_router(markets_router, prefix="/api", tags=["markets"])
app.include_router(paper_trades_router, prefix="/api", tags=["paper-trades"])
app.include_router(trade_history_router, prefix="/api", tags=["trade-history"])
app.include_router(genlayer_router, prefix="/api", tags=["genlayer-ai"])
app.include_router(market_intelligence_router, prefix="/api", tags=["market-intelligence"])
app.include_router(sentinel_router, prefix="/api", tags=["sentinel"])
app.include_router(ai_research_router, prefix="/api", tags=["ai-research"])

# The private router also rejects proxy headers; nginx blocks /internal/ at ingress.
from app.routes.agent_internal import router as agent_internal_router
app.include_router(agent_internal_router)
