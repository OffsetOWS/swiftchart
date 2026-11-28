import asyncio
import logging
import os
from datetime import UTC, datetime
from time import monotonic

from telegram import Bot
from telegram.error import Forbidden

from app.config import get_settings

from app.models.schemas import TradeIdea
from app.services.alert_dedupe import mark_alert_sent as mark_dedupe_sent
from app.services.alert_dedupe import should_skip_canonical_alert
from app.services.execution_signals import execution_signal_id
from app.services.telegram_dispatch import (
    DISPATCH_SUCCEEDED,
    DISPATCH_PARTIAL_FINAL,
    claim_telegram_dispatches,
    mark_telegram_recipient_failure,
    mark_telegram_recipient_success,
    suppress_telegram_dispatch_for_dedupe,
    permanent_telegram_failure_reason,
    recipient_is_claimed,
)
from bot.formatter import format_trade_alert
from bot.scanner import _btc_context
from bot.keyboards import trade_alert_keyboard
from bot.storage import get_subscribers, save_signal
from app.forex.telegram import dispatch_pending_forex, dispatch_pending_forex_limits
from app.services.signal_alerts import (
    batch_target_message, display_pair, format_expiry, format_final_tp,
    format_stop, format_tp1, format_weekly_board, r_multiple,
)
from app.services.signal_log import (
    claim_board_chat, delivered_board_chats, mark_board_chat_delivered, mark_scoreboard_sent,
    mark_signal_event_delivered, record_signal_delivery, this_week_scoreboard,
    weekly_scoreboard,
)

logger = logging.getLogger(__name__)


def is_limit_order_alertable(idea: TradeIdea) -> bool:
    return bool(
        idea.strategy_version
        and idea.opportunity_key
        and idea.strategy_decision == "TRADE"
        and idea.entry_status == "READY"
        and idea.executable_at is not None
    )


def _crypto_subscribers() -> set[int]:
    """Use production market preferences when present without coupling to Forex code."""
    try:
        return {int(chat_id) for chat_id in get_subscribers("crypto")}
    except TypeError:
        return {int(chat_id) for chat_id in get_subscribers()}


async def dispatch_crypto_outbox(bot: Bot) -> dict[str, int | str]:
    """Drain the existing canonical outbox; never scan markets or poll Forex."""
    subscribers = _crypto_subscribers()
    candidates = claim_telegram_dispatches(subscribers)
    sent = 0
    failed = 0
    skipped_by_dedup = 0
    recipients_pending = sum(len(candidate.recipient_chat_ids) for candidate in candidates)
    for candidate in candidates:
        idea = candidate.idea
        if not is_limit_order_alertable(idea):
            logger.error(
                "canonical_dispatch_rejected trade_idea_id=%s opportunity_key=%s decision=%s entry_status=%s executable_at=%s",
                candidate.trade_idea_id,
                candidate.opportunity_key,
                idea.strategy_decision,
                idea.entry_status,
                idea.executable_at,
            )
            continue
        if candidate.first_attempt and should_skip_canonical_alert(idea, namespace="telegram"):
            skipped_by_dedup += 1
            suppress_telegram_dispatch_for_dedupe(
                candidate.dispatch_id,
                "Canonical opportunity already exists in the legacy Telegram final-safety dedupe state.",
            )
            continue
        message = format_trade_alert(idea)
        signal_id = execution_signal_id(idea)
        entry = sum(idea.entry_zone) / 2
        save_signal(
            signal_id,
            {
                "signal_id": signal_id,
                "pair": idea.symbol.upper(),
                "side": idea.direction.lower(),
                "entry": entry,
                "stop_loss": idea.stop_loss,
                "tp1": idea.take_profit_1,
                "tp2": idea.take_profit_2,
                "exchange": idea.exchange,
                "timeframe": idea.timeframe,
                "analysis": message,
            },
        )
        final_status = None
        for chat_id in candidate.recipient_chat_ids:
            if not recipient_is_claimed(candidate.dispatch_id, chat_id):
                continue
            try:
                response = await bot.send_message(
                    chat_id=chat_id,
                    text=message,
                    reply_markup=trade_alert_keyboard(signal_id),
                )
                sent += 1
                final_status = mark_telegram_recipient_success(
                    candidate.dispatch_id,
                    chat_id,
                    telegram_message_id=getattr(response, "message_id", None),
                    now=getattr(response, "date", None),
                )
                record_signal_delivery(
                    candidate.trade_idea_id,
                    chat_id,
                    int(getattr(response, "message_id", 0) or 0),
                    getattr(response, "date", None),
                )
            except Exception as exc:
                failed += 1
                reason = "FORBIDDEN" if isinstance(exc, Forbidden) else permanent_telegram_failure_reason(f"{type(exc).__name__}: {exc}")
                retry_after = getattr(exc, "retry_after", 0)
                if hasattr(retry_after, "total_seconds"):
                    retry_after = retry_after.total_seconds()
                final_status = mark_telegram_recipient_failure(
                    candidate.dispatch_id, chat_id, f"{type(exc).__name__}: delivery failed",
                    permanent_reason=reason, retry_after_seconds=float(retry_after or 0),
                )
                logger.warning("Canonical crypto delivery failed dispatch_id=%s error_type=%s permanent=%s",
                               candidate.dispatch_id, type(exc).__name__, bool(reason))
        if final_status in (DISPATCH_SUCCEEDED, DISPATCH_PARTIAL_FINAL):
            mark_dedupe_sent(idea, namespace="telegram")

    outcome_summary = await dispatch_crypto_outcomes(bot)
    logger.info(
        (
            "telegram_canonical_dispatch_complete subscribers=%s opportunities=%s recipients_pending=%s "
            "recipient_deliveries=%s failures=%s skipped_by_dedup=%s"
        ),
        len(subscribers),
        len(candidates),
        recipients_pending,
        sent,
        failed,
        skipped_by_dedup,
    )
    return {
        "outcome_events": outcome_summary,
        "status": "ok",
        "source": "canonical_persisted_v2_opportunities",
        "subscribers": len(subscribers),
        "ideas": len(candidates),
        "eligible": len(candidates),
        "recipients_pending": recipients_pending,
        "sent": sent,
        "alerts_sent": sent,
        "failed": failed,
        "skipped_by_dedup": skipped_by_dedup,
    }


async def dispatch_crypto_outcomes(bot):
    from app.services.outcome_events import claim,recipient_claimed,finish
    from telegram.error import RetryAfter,BadRequest
    result={"sent":0,"failed":0}
    claimed = [item for item in claim() if recipient_claimed(item["recipient_id"])]
    grouped = {}
    for item in claimed:
        grouped.setdefault((item.get("batch_id") or f"event-{item['id']}", str(item["chat_id"])), []).append(item)

    def template_event(item):
        entry = (float(item.get("entry_zone_low") or 0) + float(item.get("entry_zone_high") or 0)) / 2
        side = str(item.get("direction") or "LONG").upper()
        no_entry = item["event_kind"] == "TIME_EXIT" and float(item.get("quantity") or 0) == 0
        raw_r = r_multiple(entry, float(item.get("stop_loss") or 0), float(item.get("price") or 0), side) if not no_entry else 0.0
        event_type = {"STOP_LOSS": "STOP", "TIME_EXIT": "EXPIRED"}.get(item["event_kind"], item["event_kind"])
        event = {
            "signal_id": item.get("signal_id"), "event_type": event_type,
            "pair": display_pair(item["symbol"]), "side": side,
            "opened_at": item.get("opened_at") or item["created_at"],
            "stop_loss": item["stop_loss"], "tp1": item["take_profit_1"],
            "tp2": item["take_profit_2"], "tp3": None,
            "r_multiple": raw_r, "banked_r": raw_r * float(item.get("quantity") or 0),
            "realized_r": float(item.get("log_realized_r") or 0),
            "tps_hit": int(item.get("tps_hit") or 0), "no_entry": no_entry,
        }
        if event_type == "TP1":
            text = format_tp1(event, datetime.now(UTC))
        elif event_type == "TP2":
            text = format_final_tp(event, this_week_scoreboard(), datetime.now(UTC))
        elif event_type == "STOP":
            text = format_stop(event, datetime.now(UTC))
        else:
            text = format_expiry(event, datetime.now(UTC))
        return event, text

    for (_, chat_id), items in grouped.items():
        targets = [item for item in items if item["event_kind"] in {"TP1", "TP2"}]
        exits = [item for item in items if item["event_kind"] not in {"TP1", "TP2"}]
        sends = []
        if len(targets) >= 2:
            rendered = [template_event(item)[0] for item in targets]
            sends.append((targets, batch_target_message(rendered, this_week_scoreboard()), targets[0]))
        else:
            for item in targets:
                _, text = template_event(item)
                sends.append(([item], text, item))
        for item in exits:
            _, text = template_event(item)
            sends.append(([item], text, item))
        for event_items, text, thread_item in sends:
            response = None
            failure = None
            retry_after = None
            try:
                response = await bot.send_message(
                    chat_id=int(chat_id), text=text,
                    reply_to_message_id=thread_item["reply_to_message_id"],
                    allow_sending_without_reply=False,
                )
            except RetryAfter as exc:
                failure = "RATE_LIMIT"
                retry_after = exc.retry_after.total_seconds() if hasattr(exc.retry_after, "total_seconds") else float(exc.retry_after)
            except Forbidden:
                failure = "FORBIDDEN"
            except BadRequest as exc:
                failure = permanent_telegram_failure_reason(str(exc)) or ("REPLY_NOT_FOUND" if "reply" in str(exc).lower() else "REJECTED")
            except Exception:
                failure = "DELIVERY_UNCERTAIN"
                logger.warning("Outcome delivery uncertain event_ids=%s", [item["id"] for item in event_items])
            if response is not None:
                response_reply = getattr(getattr(response, "reply_to_message", None), "message_id", None)
                for item in event_items:
                    finish(item["recipient_id"], message_id=response.message_id,
                           sent_at=getattr(response, "date", None),
                           response_reply_message_id=response_reply,
                           allow_batched_reply=len(event_items) > 1)
                mark_signal_event_delivered([item["signal_event_id"] for item in event_items if item.get("signal_event_id")], chat_id)
                result["sent"] += len(event_items)
            else:
                for item in event_items:
                    finish(item["recipient_id"], failure=failure, retry_after=retry_after)
                result["failed"] += len(event_items)
    return result


async def run_alert_scan(bot: Bot) -> dict:
    """Keep the existing manual combined entry point; scheduled crypto is separate."""
    forex_dispatch = await dispatch_pending_forex(bot)
    forex_limit_dispatch = await dispatch_pending_forex_limits(bot)
    result = await dispatch_crypto_outbox(bot)
    return {**result,"forex_dispatch":forex_dispatch,"forex_limit_dispatch":forex_limit_dispatch}


async def crypto_result_loop(bot: Bot) -> None:
    interval = get_settings().crypto_telegram_dispatch_interval_seconds
    await asyncio.sleep(int(os.getenv("ALERT_STARTUP_DELAY_SECONDS", "20")))
    while True:
        started = monotonic()
        try:
            result = await dispatch_crypto_outbox(bot)
            await post_weekly_scoreboard(bot)
            logger.info("Canonical Telegram dispatch poll complete: %s", result)
        except Exception:
            logger.exception("Canonical Telegram dispatch poll failed")
        await asyncio.sleep(max(0.1, interval-(monotonic()-started)))


async def forex_alert_loop(bot: Bot) -> None:
    interval = int(os.getenv("FOREX_TELEGRAM_DISPATCH_INTERVAL_SECONDS", "60"))
    await asyncio.sleep(int(os.getenv("FOREX_TELEGRAM_DISPATCH_STARTUP_DELAY_SECONDS", "10")))
    while True:
        try:
            result = await dispatch_pending_forex(bot)
            limit_result = await dispatch_pending_forex_limits(bot)
            logger.info("Forex Telegram dispatch complete: signals=%s limits=%s", result, limit_result)
        except Exception:
            logger.exception("Forex Telegram dispatch failed")
        await asyncio.sleep(max(30, interval))


def weekly_board_text(week_key: str, stats: dict) -> str:
    bot_link = os.getenv("BOT_LINK") or os.getenv("VITE_TELEGRAM_BOT_URL") or "https://t.me/SwiftChartBot"
    return format_weekly_board(stats["period_start"], stats["period_end"], stats, bot_link)


async def post_weekly_scoreboard(bot: Bot) -> bool:
    recipients = _crypto_subscribers()
    if not recipients:
        return False
    board = weekly_scoreboard()
    if board is None:
        return False
    week_key, stats = board
    delivered = delivered_board_chats(week_key)
    for chat_id in sorted(recipients):
        if str(chat_id) in delivered or not claim_board_chat(week_key, chat_id):
            continue
        delivered.add(str(chat_id))
        try:
            await bot.send_message(chat_id=chat_id, text=weekly_board_text(week_key, stats))
            mark_board_chat_delivered(week_key, chat_id)
        except Exception as exc:
            logger.warning("Could not send weekly scoreboard to chat %s: %s", chat_id, type(exc).__name__)
    if all(str(chat_id) in delivered for chat_id in recipients):
        mark_scoreboard_sent(week_key)
        return True
    return False
