from fastapi import Depends, FastAPI
from app.services.entitlements import PlanRequired, plan_required_response, require_plan
from fastapi.middleware.cors import CORSMiddleware
from app.routes.payments import router as payments_router
from app.routes.public_outcomes import router as public_outcomes_router

from app.config import get_settings
from app.middleware.rate_limit import InMemoryRateLimitMiddleware
from app.routes.genlayer import router as genlayer_router
from app.routes.market_intelligence import router as market_intelligence_router
from app.routes.markets import router as markets_router
from app.routes.paper_trades import router as paper_trades_router
from app.routes.trade_history import router as trade_history_router
from app.routes.forex import router as forex_router
from app.forex.scheduler import start_forex_worker
from app.forex.oanda import verify_oanda_startup
from app.forex.storage import ensure_forex_schema
from app.forex.limit_storage import ensure_limit_opportunity_schema
from app.services.crypto_lifecycle import start_crypto_lifecycle_worker
from app.services.scanner import start_background_scanner
from app.utils.database import init_db
from app.utils.secure_logging import install_secure_logging

settings = get_settings()

app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, openapi_url=None)
app.add_exception_handler(PlanRequired, plan_required_response)
frontend_origins = [origin.strip() for origin in settings.frontend_origins.split(",") if origin.strip()]

app.add_middleware(InMemoryRateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_credentials="*" not in frontend_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def private_api_responses(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'private, no-store, max-age=0'
        response.headers.append('Vary', 'Authorization')
    return response


@app.on_event("startup")
async def startup() -> None:
    install_secure_logging()
    init_db()
    ensure_forex_schema()
    ensure_limit_opportunity_schema()
    start_background_scanner()
    start_crypto_lifecycle_worker()
    await verify_oanda_startup()
    start_forex_worker()


@app.get("/health")
def health():
    return {
        "status": "ok",
        "environment": settings.environment,
        "live_trading_enabled": settings.live_trading_enabled,
    }


app.include_router(markets_router, dependencies=[Depends(require_plan("app"))], prefix="/api", tags=["markets"])
app.include_router(paper_trades_router, dependencies=[Depends(require_plan("app"))], prefix="/api", tags=["paper-trades"])
app.include_router(trade_history_router, dependencies=[Depends(require_plan("app"))], prefix="/api", tags=["trade-history"])
app.include_router(genlayer_router, dependencies=[Depends(require_plan("app"))], prefix="/api", tags=["genlayer-ai"])
app.include_router(market_intelligence_router, dependencies=[Depends(require_plan("app"))], prefix="/api", tags=["market-intelligence"])
app.include_router(forex_router, dependencies=[Depends(require_plan("app"))], prefix="/api", tags=["forex"])
app.include_router(payments_router, prefix="/api", tags=["payments"])
# Closed results only (no entries, stops or open signals) for the public welcome page.
app.include_router(public_outcomes_router, prefix="/api", tags=["public"])

# The private router also rejects proxy headers; nginx blocks /internal/ at ingress.
from app.routes.agent_internal import router as agent_internal_router
app.include_router(agent_internal_router)
