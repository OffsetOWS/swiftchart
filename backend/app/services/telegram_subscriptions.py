"""Daily expiry sweeps and durable once-per-term reminder claims."""
import asyncio
import logging

from app.services.telegram_access import checkout_url, rpc

logger = logging.getLogger(__name__)


async def run_daily_job(bot) -> dict:
    await rpc('sweep_expired_subscriptions', {})
    await rpc('sweep_expired_payment_intents', {})
    notifications = await rpc('claim_subscription_notifications', {})
    sent = failed = 0
    for item in notifications:
        target = await rpc('subscription_notification_target', {'p_id': item['id']})
        if not target:
            await rpc('finish_subscription_notification', {'p_id': item['id'], 'p_error': 'term_or_link_changed'})
            continue
        text = ('Your plan ends within 3 days. Renew to keep your signals.' if item['kind'] == 'renewal'
                else 'Your plan ended, signals are paused.') + ' ' + checkout_url()
        error = None
        try:
            # Control messages intentionally bypass the *signal* gate: the
            # expiry notice must reach a linked user whose access just ended.
            await bot.send_message(chat_id=int(target), text=text)
            sent += 1
        except Exception as exc:
            # Do not record exception text: Telegram URLs can include the token.
            error = type(exc).__name__
            failed += 1
            logger.error('subscription_notification_failed id=%s error_type=%s', item['id'], error)
        await rpc('finish_subscription_notification', {'p_id': item['id'], 'p_error': error})
    return {'sent': sent, 'failed': failed}


async def daily_subscription_loop(bot):
    while True:
        try:
            logger.info('subscription_daily_job result=%s', await run_daily_job(bot))
        except Exception as exc:
            logger.error('subscription_daily_job_failed error_type=%s', type(exc).__name__)
        await asyncio.sleep(86400)
