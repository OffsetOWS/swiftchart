"""Phase 4B runtime configuration (isolated, disabled by default, testnet-only)."""

from __future__ import annotations

import os
from typing import Literal

from pydantic import BaseModel, Field, SecretStr


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    return int(raw)


class DiscordChannelsConfig(BaseModel):
    agent_status: int | None = None
    incoming_signals: int | None = None
    ai_decisions: int | None = None
    trade_execution: int | None = None
    open_positions: int | None = None
    closed_trades: int | None = None
    rejected_trades: int | None = None
    portfolio: int | None = None
    performance: int | None = None
    risk_alerts: int | None = None
    ask_swift: int | None = None


class Phase4BSettings(BaseModel):
    # Master kill/enable switch — strictly disabled by default
    autonomous_enabled: bool = False
    execution_network: Literal["testnet"] = "testnet"
    execution_hyperliquid_base_url: str = "https://api.hyperliquid-testnet.xyz"
    execution_mode: Literal["paper", "live"] = "paper"
    execution_live_confirm: bool = False

    # Isolated SQLite databases (never touch production swiftchart.db / execution_bot.db)
    runtime_db_path: str = "swift_ai/swift_ai_runtime.db"
    decisions_db_path: str = "swift_ai/swift_ai_decisions.db"
    execution_db_path: str = "swift_ai/execution_bot_testnet.db"
    historical_intelligence_store_path: str = ""

    # Phase 4B mandatory risk management caps
    starting_balance_usd: float = Field(default=9000.0, gt=0)
    max_risk_per_trade_percent: float = Field(default=0.5, gt=0, le=0.5)
    max_combined_open_risk_percent: float = Field(default=3.0, gt=0, le=3.0)
    max_daily_loss_percent: float = Field(default=3.0, gt=0, le=3.0)
    max_weekly_loss_percent: float = Field(default=7.0, gt=0, le=7.0)
    max_drawdown_percent: float = Field(default=15.0, gt=0, le=15.0)
    max_leverage: float = Field(default=3.0, ge=1.0, le=3.0)

    # Single funded Hyperliquid Testnet wallet (NEVER passed to LLM layer)
    testnet_wallet_address: str = ""
    testnet_api_private_key: SecretStr = Field(default=SecretStr(""))

    # Private Discord bot settings
    discord_enabled: bool = False
    discord_bot_token: SecretStr = Field(default=SecretStr(""))
    discord_guild_id: int | None = None
    discord_owner_user_id: int | None = None
    discord_timeout_seconds: float = Field(default=8.0, ge=1.0, le=30.0)
    channels: DiscordChannelsConfig = Field(default_factory=DiscordChannelsConfig)

    @classmethod
    def from_env(cls) -> "Phase4BSettings":
        return cls(
            autonomous_enabled=_env_bool("SWIFT_AI_AUTONOMOUS_ENABLED", False),
            execution_network="testnet",
            execution_hyperliquid_base_url=os.getenv(
                "EXECUTION_HYPERLIQUID_BASE_URL", "https://api.hyperliquid-testnet.xyz"
            ).strip(),
            execution_mode="live" if os.getenv("EXECUTION_MODE", "paper").strip().lower() == "live" else "paper",
            execution_live_confirm=_env_bool("EXECUTION_LIVE_CONFIRM", False),
            runtime_db_path=os.getenv("SWIFT_AI_RUNTIME_DB_PATH", "swift_ai/swift_ai_runtime.db").strip(),
            decisions_db_path=os.getenv("SWIFT_AI_DB_PATH", "swift_ai/swift_ai_decisions.db").strip(),
            execution_db_path=os.getenv("EXPERIMENTAL_DATABASE_URL", "sqlite:///./swift_ai/execution_bot_testnet.db")
            .replace("sqlite:///", "", 1)
            .strip(),
            historical_intelligence_store_path=os.getenv("HISTORICAL_INTELLIGENCE_STORE_PATH", "").strip(),
            starting_balance_usd=float(os.getenv("SWIFT_AI_STARTING_BALANCE_USD", "9000.0")),
            max_risk_per_trade_percent=min(0.5, float(os.getenv("SWIFT_AI_MAX_RISK_PER_TRADE_PERCENT", "0.5"))),
            max_combined_open_risk_percent=min(3.0, float(os.getenv("SWIFT_AI_MAX_COMBINED_OPEN_RISK_PERCENT", "3.0"))),
            max_daily_loss_percent=min(3.0, float(os.getenv("SWIFT_AI_MAX_DAILY_LOSS_PERCENT", "3.0"))),
            max_weekly_loss_percent=min(7.0, float(os.getenv("SWIFT_AI_MAX_WEEKLY_LOSS_PERCENT", "7.0"))),
            max_drawdown_percent=min(15.0, float(os.getenv("SWIFT_AI_MAX_DRAWDOWN_PERCENT", "15.0"))),
            max_leverage=min(3.0, float(os.getenv("SWIFT_AI_MAX_LEVERAGE", "3.0"))),
            testnet_wallet_address=os.getenv("HL_TESTNET_WALLET_ADDRESS", "").strip(),
            testnet_api_private_key=SecretStr(os.getenv("HL_TESTNET_API_PRIVATE_KEY", "").strip()),
            discord_enabled=_env_bool("DISCORD_ENABLED", False),
            discord_bot_token=SecretStr(os.getenv("DISCORD_BOT_TOKEN", "").strip()),
            discord_guild_id=_env_int("DISCORD_GUILD_ID"),
            discord_owner_user_id=_env_int("DISCORD_OWNER_USER_ID"),
            channels=DiscordChannelsConfig(
                agent_status=_env_int("DISCORD_CHANNEL_AGENT_STATUS"),
                incoming_signals=_env_int("DISCORD_CHANNEL_INCOMING_SIGNALS"),
                ai_decisions=_env_int("DISCORD_CHANNEL_AI_DECISIONS"),
                trade_execution=_env_int("DISCORD_CHANNEL_TRADE_EXECUTION"),
                open_positions=_env_int("DISCORD_CHANNEL_OPEN_POSITIONS"),
                closed_trades=_env_int("DISCORD_CHANNEL_CLOSED_TRADES"),
                rejected_trades=_env_int("DISCORD_CHANNEL_REJECTED_TRADES"),
                portfolio=_env_int("DISCORD_CHANNEL_PORTFOLIO"),
                performance=_env_int("DISCORD_CHANNEL_PERFORMANCE"),
                risk_alerts=_env_int("DISCORD_CHANNEL_RISK_ALERTS"),
                ask_swift=_env_int("DISCORD_CHANNEL_ASK_SWIFT"),
            ),
        )
