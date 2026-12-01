from __future__ import annotations

import logging
from pathlib import Path
import sys

from dotenv import load_dotenv
from telegram import BotCommand
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, Defaults, MessageHandler, filters


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT))

from app.services.telegram_runtime import ensure_polling, polling_startup
from app.trading_agent.config import TradingAgentSettings  # noqa: E402
from app.trading_agent.service import TradingAgentService  # noqa: E402
from trading_agent_bot.handlers import (  # noqa: E402
    SERVICE_KEY,
    SETTINGS_KEY,
    handle_text,
    reset,
    start,
)
from trading_agent_bot.logging_config import configure_logging  # noqa: E402


async def post_init(application: Application) -> None:
    await polling_startup(application, "agent")
    await application.bot.set_my_commands(
        [
            BotCommand("start", "Describe the read-only trading agent"),
            BotCommand("reset", "Reset this agent conversation"),
        ]
    )


def build_application(
    *,
    settings: TradingAgentSettings | None = None,
    service: TradingAgentService | None = None,
) -> Application:
    ensure_polling("agent")
    selected_settings = settings or TradingAgentSettings.from_env()
    selected_settings.validate_for_bot(require_allowlist=False)
    selected_service = service or TradingAgentService(selected_settings)
    application = (
        Application.builder()
        .token(selected_settings.telegram_bot_token)
        .defaults(Defaults(parse_mode=ParseMode.HTML))
        .post_init(post_init)
        .build()
    )
    application.bot_data[SETTINGS_KEY] = selected_settings
    application.bot_data[SERVICE_KEY] = selected_service
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("reset", reset))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    return application


def main() -> None:
    # The dedicated bot file is authoritative for agent credentials; the root
    # file supplies shared SwiftChart/OANDA settings that are not duplicated.
    load_dotenv(ROOT / "trading_agent_bot" / ".env")
    load_dotenv(ROOT / ".env")
    settings = TradingAgentSettings.from_env()
    settings.validate_for_bot(require_allowlist=False)
    configure_logging(settings)
    logging.getLogger("swiftchart.trading_agent").info(
        "trading_agent_bot_starting bedrock_region=%s bedrock_model=%s",
        settings.aws_region,
        settings.bedrock_model_id,
    )
    application = build_application(settings=settings)
    application.run_polling(allowed_updates=["message"], drop_pending_updates=False)


if __name__ == "__main__":
    main()
