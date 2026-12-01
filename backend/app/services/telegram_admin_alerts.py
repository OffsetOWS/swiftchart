"""Outage reporting independent of the unavailable entitlement database."""
import asyncio
import fcntl
import hashlib
import logging
import os
from pathlib import Path
import tempfile
import time

import httpx

from app.services.payment_config import get_payment_settings

logger = logging.getLogger(__name__)
THROTTLE_SECONDS = 15 * 60
STATE_DIRECTORY = Path(tempfile.gettempdir()) / 'swiftchart-telegram-admin-alerts'


def _claim_slot(identity: str, now: float) -> bool:
    # Operational throttle only; no billing or entitlement state lives here.
    # flock + fsync coordinate concurrent bot processes and survive restarts.
    STATE_DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = STATE_DIRECTORY / (hashlib.sha256(identity.encode()).hexdigest() + '.state')
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'r+') as state:
        fcntl.flock(state, fcntl.LOCK_EX)
        raw = state.read().strip()
        if raw and now < float(raw):
            return False
        state.seek(0)
        state.write(str(now + THROTTLE_SECONDS))
        state.truncate()
        state.flush()
        os.fsync(state.fileno())
    return True


class _TokenFilter(logging.Filter):
    def __init__(self, token):
        super().__init__()
        self.token = token

    def filter(self, record):
        record.msg = record.getMessage().replace(self.token, '[REDACTED]')
        record.args = ()
        return True


async def report_access_outage(source: str) -> None:
    try:
        settings = get_payment_settings()
        chat_id = settings.admin_telegram_chat_id.strip()
        token = (settings.telegram_bot_token.get_secret_value() or
                 settings.trading_agent_telegram_bot_token.get_secret_value())
        if not chat_id or not token or token.startswith('YOUR_'):
            logger.error('telegram_admin_alert_not_configured source=%s', source)
            return
        # Keep the local failure alert independent of the failed database. The
        # file claim runs off-thread and covers both RPCs and failed sends.
        identity = settings.supabase_url + ':' + chat_id
        if not await asyncio.to_thread(_claim_slot, identity, time.time()):
            logger.warning('telegram_admin_alert_throttled source=%s', source)
            return
        redactor = _TokenFilter(token)
        logs = [logging.getLogger(name) for name in ('httpx', 'httpcore', 'httpcore.connection',
                'httpcore.http11', 'httpcore.http2', 'httpcore.proxy')]
        for log in logs:
            log.addFilter(redactor)
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                result = await client.post(f'https://api.telegram.org/bot{token}/sendMessage', json={
                    'chat_id': chat_id,
                    'text': 'SwiftChart Telegram access service is unavailable. Paid signal and Agent access fail closed. Check Supabase connectivity and bot logs.'})
                result.raise_for_status()
                if result.json().get('ok') is not True:
                    raise ValueError('Telegram rejected the alert')
            logger.error('telegram_admin_alert_sent source=%s', source)
        finally:
            for log in logs:
                log.removeFilter(redactor)
    except Exception as exc:
        # Never log exception messages/URLs, which can contain the bot token.
        logger.error('telegram_admin_alert_failed source=%s error_type=%s', source, type(exc).__name__)
