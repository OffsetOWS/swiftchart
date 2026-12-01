"""Paid send boundary for every signal delivery (including TP/lifecycle alerts)."""
from contextvars import ContextVar

from app.services.telegram_access import has_access, signal_chat_ids

_recipients = ContextVar("telegram_signal_recipients", default=())


async def prepare_signal_dispatch():
    recipients = await signal_chat_ids()
    _recipients.set(tuple(str(chat) for chat in sorted(recipients)))
    return recipients


class TelegramAccessDenied(PermissionError):
    pass


class PaidSignalBot:
    def __init__(self, bot):
        self.bot = bot

    def __getattr__(self, name):
        return getattr(self.bot, name)

    async def send_message(self, *args, **kwargs):
        chat_id = kwargs.get('chat_id', args[0] if args else None)
        if not await has_access(chat_id, 'signals', delivery=True):
            raise TelegramAccessDenied('Active linked subscription required')
        return await self.bot.send_message(*args, **kwargs)


def paid_signal_bot(bot):
    return bot if isinstance(bot, PaidSignalBot) else PaidSignalBot(bot)


def install_legacy_recipient_adapter():
    """Keep Forex files intact; replace only their injected recipient resolver.

    An async prefetch supplies a task-local snapshot to the sync resolver.
    Existing Forex scanners/outboxes/formatters are unchanged. Their send calls
    receive PaidSignalBot and recheck live access, including queued legacy IDs.
    """
    from app.forex import telegram
    telegram._telegram_subscribers = lambda: list(_recipients.get())
