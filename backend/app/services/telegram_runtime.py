"""Exactly one supported delivery mode per bot: polling, with webhooks removed."""
import logging
import os

logger=logging.getLogger(__name__)


def ensure_polling(kind):
    key='TELEGRAM_DELIVERY_MODE' if kind=='signals' else 'TRADING_AGENT_TELEGRAM_DELIVERY_MODE'
    if os.getenv(key,'polling').strip().lower()!='polling':
        raise RuntimeError(f'{key} must be polling; webhook mode is retired')


async def polling_startup(application,kind):
    ensure_polling(kind)
    await application.bot.delete_webhook(drop_pending_updates=False)
    info=await application.bot.get_webhook_info()
    if info.url:
        raise RuntimeError('A webhook is still configured; refusing conflicting delivery modes')
    logger.info('telegram_delivery_mode=polling bot=%s webhook=cleared',kind)
