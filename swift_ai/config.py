"""Configuration for the standalone Swift AI Decision Intelligence service.

Offline-first and disabled by default (`SWIFT_AI_ENABLED=false`).
Never loads exchange wallet keys or execution signing secrets.
"""

from __future__ import annotations

from functools import lru_cache
import os
from typing import Literal

from pydantic import BaseModel, Field, SecretStr


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class SwiftAISettings(BaseModel):
    swift_ai_enabled: bool = False
    swift_ai_provider: Literal["gemini", "openrouter", "mock"] = "mock"
    swift_ai_gemini_model: str = "gemini-3.5-flash-lite"
    swift_ai_gemini_allow_paid: bool = False
    swift_ai_openrouter_model: str = "openrouter/free"
    swift_ai_openrouter_base_url: str = "https://openrouter.ai/api/v1"
    swift_ai_openrouter_allow_paid: bool = False
    swift_ai_openrouter_data_collection: str = "deny"
    swift_ai_openrouter_site_url: str = "https://swiftchart.xyz"
    swift_ai_openrouter_app_title: str = "SwiftChart-SwiftAI"
    swift_ai_timeout_seconds: float = Field(default=30.0, ge=2.0, le=120.0)
    swift_ai_max_retries: int = Field(default=1, ge=0, le=3)

    swift_ai_db_path: str = "swift_ai/swift_ai_decisions.db"
    historical_intelligence_store_path: str = ""
    historical_intelligence_min_filled: int = Field(default=25, ge=5, le=500)
    historical_intelligence_min_independent_blocks: int = Field(default=6, ge=2, le=100)
    historical_intelligence_min_active_days: int = Field(default=8, ge=2, le=365)

    tracking_cost_bps_per_side: float = Field(default=5.0, ge=0.0, le=100.0)
    max_allowed_cost_r: float = Field(default=0.20, gt=0.0, le=1.0)
    max_entry_delay_hours: float = Field(default=24.0, gt=0.0, le=168.0)

    gemini_api_key: SecretStr = Field(default=SecretStr(""))
    openrouter_api_key: SecretStr = Field(default=SecretStr(""))

    @classmethod
    def from_env(cls) -> "SwiftAISettings":
        provider = os.getenv("SWIFT_AI_PROVIDER", "mock").strip().lower()
        if provider not in {"gemini", "openrouter", "mock"}:
            provider = "mock"
        return cls(
            swift_ai_enabled=_env_bool("SWIFT_AI_ENABLED", False),
            swift_ai_provider=provider,  # type: ignore[arg-type]
            swift_ai_gemini_model=os.getenv("SWIFT_AI_GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
            swift_ai_gemini_allow_paid=_env_bool("SWIFT_AI_GEMINI_ALLOW_PAID", False),
            swift_ai_openrouter_model=os.getenv("SWIFT_AI_OPENROUTER_MODEL", "openrouter/free").strip(),
            swift_ai_openrouter_base_url=os.getenv("SWIFT_AI_OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").strip(),
            swift_ai_openrouter_allow_paid=_env_bool("SWIFT_AI_OPENROUTER_ALLOW_PAID", False),
            swift_ai_openrouter_data_collection=os.getenv("SWIFT_AI_OPENROUTER_DATA_COLLECTION", "deny").strip(),
            swift_ai_timeout_seconds=float(os.getenv("SWIFT_AI_TIMEOUT_SECONDS", "30.0")),
            swift_ai_max_retries=int(os.getenv("SWIFT_AI_MAX_RETRIES", "1")),
            swift_ai_db_path=os.getenv("SWIFT_AI_DB_PATH", "swift_ai/swift_ai_decisions.db").strip(),
            historical_intelligence_store_path=os.getenv("HISTORICAL_INTELLIGENCE_STORE_PATH", "").strip(),
            historical_intelligence_min_filled=int(os.getenv("HISTORICAL_INTELLIGENCE_MIN_FILLED", "25")),
            historical_intelligence_min_independent_blocks=int(os.getenv("HISTORICAL_INTELLIGENCE_MIN_INDEPENDENT_BLOCKS", "6")),
            historical_intelligence_min_active_days=int(os.getenv("HISTORICAL_INTELLIGENCE_MIN_ACTIVE_DAYS", "8")),
            tracking_cost_bps_per_side=float(os.getenv("TRACKING_COST_BPS_PER_SIDE", "5.0")),
            max_allowed_cost_r=float(os.getenv("SWIFT_AI_MAX_ALLOWED_COST_R", "0.20")),
            max_entry_delay_hours=float(os.getenv("SWIFT_AI_MAX_ENTRY_DELAY_HOURS", "24.0")),
            gemini_api_key=SecretStr(os.getenv("GEMINI_API_KEY", "").strip()),
            openrouter_api_key=SecretStr(os.getenv("OPENROUTER_API_KEY", "").strip()),
        )


@lru_cache
def get_swift_ai_settings() -> SwiftAISettings:
    return SwiftAISettings.from_env()
