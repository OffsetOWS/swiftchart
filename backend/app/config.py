from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "SwiftChart"
    environment: str = "development"
    supabase_url: str = Field("", validation_alias=AliasChoices("SUPABASE_URL", "VITE_SUPABASE_URL"))
    supabase_anon_key: SecretStr = Field(SecretStr(""), validation_alias=AliasChoices("SUPABASE_ANON_KEY", "VITE_SUPABASE_ANON_KEY"))
    database_url: str = "sqlite:///./swiftchart.db"
    hyperliquid_base_url: str = "https://api.hyperliquid.xyz"
    variational_api_base_url: str = "https://omni-client-api.prod.ap-northeast-1.variational.io"
    variational_api_key: str = ""
    variational_enabled: bool = True
    variational_candles_path: str = "/candles"
    frontend_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174"
    live_trading_enabled: bool = False
    default_exchange: str = "hyperliquid"
    default_timeframe: str = "4h"
    default_account_size: float = 10_000
    default_risk_per_trade: float = Field(default=1.0, ge=0.01, le=20)
    default_min_rr: float = Field(default=2.0, ge=0.1)
    default_max_open_trades: int = Field(default=3, ge=1)
    min_perp_volume_24h: float = Field(default=250_000, ge=0)
    crypto_telegram_dispatch_interval_seconds: int = Field(default=30, ge=5, le=120)
    crypto_max_signals_per_scan: int = Field(default=3, ge=1, le=50)
    crypto_max_signals_per_direction: int = Field(default=2, ge=1, le=50)
    hyperliquid_candle_fetch_attempts: int = Field(default=3, ge=1, le=5)
    hyperliquid_candle_fetch_backoff_seconds: float = Field(default=0.7, ge=0)
    hyperliquid_candle_request_delay_seconds: float = Field(default=0.8, ge=0)
    hyperliquid_weight_per_minute: int = Field(default=600, ge=120, le=1000)
    hyperliquid_budget_path: str = "/tmp/swiftchart_hyperliquid_budget.sqlite3"
    hyperliquid_candle_concurrency: int = Field(default=1, ge=1, le=20)
    api_rate_limit_per_minute: int = Field(default=120, ge=1)
    scanner_rate_limit_per_minute: int = Field(default=20, ge=1)
    signal_max_age_minutes: int = Field(default=1440, ge=5)
    signal_max_entry_deviation_percent: float = Field(default=1.5, ge=0)
    trade_history_expiry_bars: int = Field(default=12, ge=1)
    trade_history_move_stop_to_entry_after_tp1: bool = False
    tracking_cost_bps_per_side: float = Field(default=5.0, ge=0, le=100)
    allow_no_trade_range_softening: bool = False
    crypto_lifecycle_enabled: bool = True
    crypto_lifecycle_interval_seconds: int = Field(default=120, ge=30)
    crypto_lifecycle_startup_delay_seconds: int = Field(default=10, ge=0, le=300)
    execution_autotrade_enabled: bool = False
    execution_signal_webhook_url: str = ""
    execution_webhook_secret: str = ""
    genlayer_enabled: bool = True
    genlayer_mode: str = "mock"
    genlayer_api_base_url: str = ""
    genlayer_api_key: str = ""
    genlayer_validator_services: str = ""
    genlayer_llm_provider: str = ""
    genlayer_intelligent_contract_address: str = ""
    cmc_api_key: str = ""
    cmc_api_base_url: str = "https://pro-api.coinmarketcap.com"
    cmc_cache_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    cmc_request_timeout_seconds: float = Field(default=8.0, ge=1, le=30)
    oanda_api_key: str = ""
    oanda_account_id: str = ""
    oanda_env: str = "practice"
    oanda_base_url: str = "https://api-fxpractice.oanda.com"
    oanda_request_timeout_seconds: float = Field(default=12.0, ge=1, le=30)
    oanda_retry_attempts: int = Field(default=3, ge=1, le=5)
    oanda_retry_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    twelve_data_api_key: str = ""
    internal_api_secret: str = ""
    forex_scanner_enabled: bool = False
    forex_enabled_timeframes: str = "15M,1H,4H,1D"
    forex_candle_close_delay_seconds: int = Field(default=15, ge=0, le=300)
    forex_bootstrap_candle_limit: int = Field(default=500, ge=60, le=5000)
    forex_incremental_candle_limit: int = Field(default=8, ge=2, le=100)
    forex_data_lock_timeout_seconds: int = Field(default=20, ge=1, le=120)
    forex_data_lock_stale_seconds: int = Field(default=90, ge=10, le=600)
    forex_risk_percentage_per_trade: float = Field(default=1.0, gt=0, le=5)
    forex_max_monetary_risk_per_trade: float = Field(default=1000.0, gt=0)
    forex_min_stop_pips: float = Field(default=1.0, gt=0)
    forex_max_stop_pips: float = Field(default=300.0, gt=0)
    forex_min_position_size: float = Field(default=1.0, gt=0)
    forex_max_position_size: float = Field(default=10_000_000.0, gt=0)
    forex_max_total_open_risk_percentage: float = Field(default=3.0, gt=0, le=20)
    forex_max_correlated_exposure: int = Field(default=2, ge=1, le=20)
    forex_scan_interval_seconds: int = Field(default=900, ge=60)
    forex_scan_15m_interval_seconds: int = Field(default=900, ge=60)
    forex_scan_1h_interval_seconds: int = Field(default=3600, ge=60)
    forex_scan_4h_interval_seconds: int = Field(default=14400, ge=60)
    forex_scan_1d_interval_seconds: int = Field(default=86400, ge=60)
    forex_lifecycle_interval_seconds: int = Field(default=60, ge=30)
    forex_worker_startup_delay_seconds: int = Field(default=20, ge=0)
    forex_dxy_context_enabled: bool = True
    forex_oil_context_enabled: bool = True
    forex_cross_market_max_positive_adjustment: float = Field(default=10.0, ge=0, le=20)
    forex_cross_market_max_negative_adjustment: float = Field(default=-10.0, ge=-20, le=0)
    forex_cross_market_stale_multiplier: float = Field(default=2.5, ge=1, le=10)
    forex_liquidity_fvg_limit_enabled: bool = False
    forex_liquidity_fvg_limit_shadow_mode: bool = True
    forex_liquidity_fvg_auto_execution_enabled: bool = False
    forex_fvg_entry_mode: str = "FVG_MIDPOINT"
    forex_fvg_min_gap_atr: float = Field(default=0.10, gt=0, le=2)
    forex_fvg_min_gap_pips: float = Field(default=2.0, gt=0)
    forex_fvg_displacement_atr: float = Field(default=1.0, gt=0, le=5)
    forex_fvg_sweep_lookback: int = Field(default=20, ge=8, le=100)
    forex_fvg_max_candles_after_sweep: int = Field(default=3, ge=1, le=3)
    forex_fvg_expiry_1h_candles: int = Field(default=8, ge=1, le=100)
    forex_fvg_expiry_4h_candles: int = Field(default=6, ge=1, le=100)
    forex_fvg_expiry_1d_candles: int = Field(default=3, ge=1, le=100)
    forex_close_entire_position_at_tp1: bool = False

    crypto_score_archive_enabled: bool = False
    bounce_long_enabled: bool = False
    bounce_long_allow_chop: bool = False
    bounce_long_skip_rsi_filter: bool = False
    bounce_long_market_filter: bool = False
    bounce_long_market_filter_mode: str = "F1"

    openrouter_api_key: SecretStr = Field(default=SecretStr(""))
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "meta/muse-ember-1.1:free"
    openrouter_enabled: bool = True
    openrouter_allow_paid_models: bool = False
    openrouter_data_collection: str = "deny"
    openrouter_site_url: str = "https://swiftchart.xyz"
    openrouter_app_title: str = "SwiftChart"
    openrouter_timeout_seconds: float = Field(default=30.0, ge=2.0, le=90.0)
    openrouter_max_retries: int = Field(default=2, ge=0, le=4)
    openrouter_retry_backoff_seconds: float = Field(default=1.0, ge=0.0, le=10.0)
    openrouter_rate_limit_per_minute: int = Field(default=12, ge=1, le=120)
    openrouter_daily_request_budget: int = Field(default=200, ge=1, le=10_000)
    openrouter_max_output_tokens: int = Field(default=2400, ge=256, le=8000)
    ai_research_database: str = ""
    historical_intelligence_enabled: bool = False
    historical_intelligence_store_path: str = ""
    historical_intelligence_min_filled: int = Field(default=25, ge=5, le=500)
    historical_intelligence_min_independent_blocks: int = Field(default=6, ge=2, le=100)
    historical_intelligence_min_active_days: int = Field(default=8, ge=2, le=365)

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


SUPPORTED_TIMEFRAMES = ["30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"]
DEFAULT_SCAN_LIST = [
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "BNBUSDT",
    "XRPUSDT",
    "DOGEUSDT",
    "AVAXUSDT",
    "LINKUSDT",
    "ARBUSDT",
    "OPUSDT",
]


@lru_cache
def get_settings() -> Settings:
    return Settings()
