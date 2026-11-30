import asyncio
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from telegram import BotCommand
from telegram.ext import Application, CallbackQueryHandler, CommandHandler

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(ROOT))

from bot.handlers import (  # noqa: E402
    alerts_status,
    analyze,
    board_preview,
    button_handler,
    check_trades,
    help_command,
    history,
    my_trades,
    open_trades,
    signal_analysis,
    start,
    stats_command,
    strategy,
    subscribe,
    top,
    unsubscribe,
)
from bot.alerts import crypto_result_loop, forex_alert_loop  # noqa: E402
from bot.paper_trading import paper_trade_worker  # noqa: E402
from app.utils.database import init_db  # noqa: E402
from app.utils.secure_logging import install_secure_logging  # noqa: E402


async def post_init(application: Application) -> None:
    await application.bot.set_my_commands(
        [
            BotCommand("start", "Open the main menu"),
            BotCommand("analyze", "Analyze a coin and timeframe"),
            BotCommand("analysis", "View latest or selected signal analysis"),
            BotCommand("top", "Show current top trade ideas"),
            BotCommand("subscribe", "Get trade alerts"),
            BotCommand("unsubscribe", "Stop trade alerts"),
            BotCommand("alerts", "Show alert status"),
            BotCommand("history", "Show saved trade ideas"),
            BotCommand("board_preview", "Preview this week's scoreboard"),
            BotCommand("mytrades", "Show your paper trades"),
            BotCommand("open", "Show open paper trades"),
            BotCommand("checktrades", "Update saved outcomes"),
            BotCommand("strategy", "Explain the strategy"),
            BotCommand("help", "Show commands"),
        ]
    )
    asyncio.create_task(crypto_result_loop(application.bot))
    asyncio.create_task(forex_alert_loop(application.bot))
    asyncio.create_task(paper_trade_worker())


def build_application() -> Application:
    load_dotenv(ROOT / ".env")
    load_dotenv(ROOT / "bot" / ".env")
    init_db()
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is required.")

    application = Application.builder().token(token).post_init(post_init).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("analyze", analyze))
    application.add_handler(CommandHandler("analysis", signal_analysis))
    application.add_handler(CommandHandler("top", top))
    application.add_handler(CommandHandler("subscribe", subscribe))
    application.add_handler(CommandHandler("unsubscribe", unsubscribe))
    application.add_handler(CommandHandler("alerts", alerts_status))
    application.add_handler(CommandHandler("history", history))
    application.add_handler(CommandHandler("board_preview", board_preview))
    application.add_handler(CommandHandler("mytrades", my_trades))
    application.add_handler(CommandHandler("open", open_trades))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("checktrades", check_trades))
    application.add_handler(CommandHandler("strategy", strategy))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CallbackQueryHandler(button_handler))
    return application


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s | %(message)s",
    )
    install_secure_logging()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.set_event_loop(asyncio.new_event_loop())
    application = build_application()
    application.run_polling(allowed_updates=["message", "callback_query"], drop_pending_updates=True)


if __name__ == "__main__":
    main()
