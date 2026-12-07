from functools import lru_cache

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class TierPolicy(BaseModel):
    market_cap: float = Field(gt=0)
    liquidity: float = Field(gt=0)
    volume: float = Field(gt=0)
    age_days: int = Field(gt=0)


class SentinelSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "backend/.env"), extra="ignore")

    sentinel_enabled: bool = False
    # Remains off until empirical qualification and release gates are reviewed.
    sentinel_admission_enabled: bool = False
    coingecko_api_key: SecretStr = SecretStr("")
    sentinel_database: str = ".runtime/sentinel.db"
    sentinel_interval_seconds: int = Field(3600, ge=900)
    sentinel_stale_seconds: int = Field(7200, ge=900)
    sentinel_catalog_ttl_seconds: int = Field(3600, ge=300)
    sentinel_daily_request_budget: int = Field(5000, ge=1)
    sentinel_monthly_request_budget: int = Field(150000, ge=1)
    sentinel_cycle_request_budget: int = Field(250, ge=1, le=500)
    sentinel_request_spacing_seconds: float = Field(1.2, ge=0)
    sentinel_max_candle_assets: int = Field(10, ge=1, le=50)
    sentinel_candle_freshness_seconds: int = Field(21600, ge=3600)
    sentinel_max_price_divergence: float = Field(0.05, gt=0, le=1)
    sentinel_liquidity_observation_seconds: int = Field(3600, ge=900)
    sentinel_min_volume_usd: float = Field(200_000, gt=0, allow_inf_nan=False)
    sentinel_established: TierPolicy = TierPolicy(market_cap=50_000_000, liquidity=2_000_000, volume=200_000, age_days=180)
    sentinel_emerging: TierPolicy = TierPolicy(market_cap=5_000_000, liquidity=500_000, volume=200_000, age_days=90)
    sentinel_watchlist: TierPolicy = TierPolicy(market_cap=1_000_000, liquidity=100_000, volume=200_000, age_days=30)


@lru_cache
def get_sentinel_settings():
    return SentinelSettings()
