"""Service-role Telegram access. All paid decisions use one Postgres predicate.

No JSON/env allowlist grants access. Database/config failures fail closed.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import re

from app.services.telegram_admin_alerts import report_access_outage

import httpx

from app.services.payment_config import get_payment_settings
from app.services.payment_store import PaymentStore
from app.services.supabase_headers import service_headers

logger = logging.getLogger(__name__)


def checkout_url() -> str:
    return get_payment_settings().app_base_url.rstrip('/') + '/app/upgrade'


def service_client_options() -> dict:
    settings = get_payment_settings()
    key = settings.supabase_service_role_key.get_secret_value()
    if not settings.supabase_url.startswith('https://') or not key or key == 'YOUR_KEY':
        raise ValueError('Telegram service-role configuration is missing')
    return {'base_url': settings.supabase_url.rstrip('/') + '/rest/v1/',
            'headers': service_headers(key),
            'timeout': settings.payments_request_timeout_seconds}


@asynccontextmanager
async def telegram_store():
    async with httpx.AsyncClient(**service_client_options()) as client:
        yield PaymentStore(client)


async def rpc(name: str, payload: dict):
    async with telegram_store() as store:
        return await store.rpc(name, payload)


async def has_access(chat_id: int | str | None, feature: str, *, delivery: bool = False) -> bool:
    if chat_id is None or feature not in {'signals', 'agent'} or not str(chat_id).isdigit() or int(chat_id) <= 0:
        return False
    try:
        result = await rpc('telegram_can_deliver' if delivery else 'telegram_has_access',
                           {'p_chat_id': str(chat_id), 'p_feature': feature})
        if not isinstance(result, bool):
            raise ValueError("Invalid entitlement response")
        return result
    except (httpx.HTTPError, ValueError, TypeError):
        logger.error('telegram_access_denied reason=service_unavailable feature=%s chat_id=%s', feature, chat_id)
        await report_access_outage('telegram_has_access')
        return False


async def signal_chat_ids() -> set[int]:
    try:
        rows = await rpc('telegram_signal_recipients', {})
        return {int(row['chat_id']) for row in rows if int(row['chat_id']) > 0}
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        logger.error('telegram_recipients_unavailable; alerts paused')
        await report_access_outage('telegram_signal_recipients')
        return set()


async def require_access(update, feature: str) -> bool:
    chat = update.effective_chat
    # A linked private chat cannot be used as a group entitlement.
    if chat and chat.type == 'private' and await has_access(chat.id, feature):
        return True
    if update.effective_message:
        text = 'Agent Swift requires an active Pro plan.' if feature == 'agent' else 'Get a plan and connect Telegram to receive signals.'
        await update.effective_message.reply_text(f'{text} {checkout_url()}')
    return False


async def handle_link_start(update, context) -> bool:
    args = getattr(context, 'args', []) or []
    if not args or not args[0].startswith('link_'):
        return False
    chat = update.effective_chat
    code = args[0][5:]
    if not chat or chat.type != 'private' or not re.fullmatch(r'[0-9a-f]{32}', code):
        await update.effective_message.reply_text('Open your account’s Connect Telegram link in a private chat with this bot.')
        return True
    try:
        result = await rpc('consume_telegram_link_code', {'p_code': code, 'p_chat_id': str(chat.id)})
        status = result.get('status')
        if status == 'linked':
            from datetime import UTC, datetime
            expiry = datetime.fromisoformat(result['expires_at'].replace('Z', '+00:00')).astimezone(UTC).strftime('%d %b %Y, %H:%M UTC')
            text = f"Connected. Your {result['plan'].title()} plan is active until {expiry}."
        else:
            text = {
                'chat_in_use': 'This Telegram chat is already linked to another account. Unlink it from that account first.',
                'already_linked': 'Your account is already linked to another chat. Unlink Telegram in Account first.',
                'inactive_plan': f'Your plan is inactive. Renew before connecting Telegram: {checkout_url()}',
            }.get(status, 'This link has expired or was already used. Create a new link from Account.')
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        logger.error('telegram_link_failed reason=service_unavailable chat_id=%s', chat.id)
        text = 'Telegram linking is temporarily unavailable. Try the same link again shortly.'
    await update.effective_message.reply_text(text)
    return True


async def set_alerts(update, enabled: bool) -> None:
    if not await require_access(update, 'signals'):
        return
    try:
        accepted = await rpc('set_telegram_alerts', {'p_chat_id': str(update.effective_chat.id), 'p_enabled': enabled})
        text = ('Alerts enabled.' if enabled else 'Alerts disabled for this chat.') if accepted is True else f'Your plan is inactive. {checkout_url()}'
    except (httpx.HTTPError, ValueError, TypeError):
        logger.error('telegram_preference_failed chat_id=%s', update.effective_chat.id)
        text = 'Could not update alerts. Try again shortly.'
    await update.effective_message.reply_text(text)
