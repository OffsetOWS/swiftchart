from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from telegram import Bot

from app.forex.config import SUPPORTED_FOREX_PAIRS
from app.forex.models import ForexSignal
from app.forex.providers import ForexDataProvider, get_forex_provider
from app.forex.scanner import scan_forex
from app.services.alert_dedupe import forex_alert_dedupe_key, mark_forex_alert_sent, should_skip_forex_alert
from bot.formatter import format_forex_alert, format_forex_result
from bot.keyboards import forex_alert_keyboard
from bot.storage import (
    get_subscribers,
    list_active_forex_alerts,
    save_forex_alert,
    save_signal,
    update_forex_alert,
)

logger = logging.getLogger(__name__)
FOREX_MIN_SCORE = 70.0


def forex_signal_id(signal: ForexSignal | dict[str, Any]) -> str:
    digest = hashlib.sha256(forex_alert_dedupe_key(signal).encode("utf-8")).hexdigest()[:20]
    return f"swiftchart-fx-{digest}"


def _payload(signal: ForexSignal) -> dict[str, Any]:
    payload = signal.model_dump(mode="json")
    payload["signal_id"] = forex_signal_id(signal)
    return payload


def forex_skip_reason(signal: ForexSignal) -> str | None:
    if signal.status != "active" or signal.direction == "WAIT":
        return "not_active"
    if signal.score < FOREX_MIN_SCORE:
        return "below_eligibility_score"
    if any(value is None for value in (signal.entry, signal.stopLoss, signal.tp1, signal.tp2, signal.rr)):
        return "missing_trade_levels"
    return None


def _telegram_response(response: Any) -> str:
    if response is None:
        return "none"
    message_id = getattr(response, "message_id", None)
    return f"message_id={message_id}" if message_id is not None else str(response)


def log_forex_notification_attempt(
    *,
    signal_id: str,
    pair: str,
    status: str,
    response: str,
    skip_reason: str | None,
    chat_id: int | str = "-",
    kind: str = "signal",
) -> None:
    logger.info(
        "forex_notification_attempt signal_id=%s pair=%s chat_id=%s kind=%s telegram_response=%s status=%s skip_reason=%s",
        signal_id,
        pair,
        chat_id,
        kind,
        response,
        status,
        skip_reason or "-",
    )


def evaluate_forex_result(alert: dict[str, Any], *, high: float, low: float) -> str | None:
    direction = str(alert.get("direction") or "").upper()
    status = str(alert.get("result_status") or "open").lower()
    stop = float(alert["stop_loss"])
    tp1 = float(alert["tp1"])
    tp2 = float(alert["tp2"])
    if direction in {"LONG", "BUY"}:
        if low <= stop:
            return "sl_hit"
        if high >= tp2:
            return "tp2_hit"
        if status == "open" and high >= tp1:
            return "tp1_hit"
    else:
        if high >= stop:
            return "sl_hit"
        if low <= tp2:
            return "tp2_hit"
        if status == "open" and low <= tp1:
            return "tp1_hit"
    return None


async def check_forex_alert_results(bot: Bot, provider: ForexDataProvider | None = None) -> dict[str, int]:
    active_alerts = list_active_forex_alerts()
    if not active_alerts:
        return {"checked": 0, "updated": 0, "sent": 0}
    selected_provider = provider or get_forex_provider()
    forex_subscribers = get_subscribers("forex")
    checked = updated = sent = 0
    for alert in active_alerts:
        checked += 1
        signal_id = str(alert["signal_id"])
        pair_name = str(alert["pair"]).upper().replace("/", "")
        pair = SUPPORTED_FOREX_PAIRS.get(pair_name)
        if pair is None:
            log_forex_notification_attempt(
                signal_id=signal_id,
                pair=pair_name,
                status="skipped",
                response="none",
                skip_reason="unsupported_pair",
                kind="result",
            )
            continue
        try:
            candles = await selected_provider.candles(pair, str(alert.get("timeframe") or "15m"), 100)
            if candles.empty:
                continue
            notified_at = datetime.fromisoformat(str(alert["notified_at"]).replace("Z", "+00:00"))
            if notified_at.tzinfo is None:
                notified_at = notified_at.replace(tzinfo=UTC)
            eligible = candles[candles["timestamp"] >= notified_at]
            for _, candle in eligible.iterrows():
                result_status = evaluate_forex_result(alert, high=float(candle["high"]), low=float(candle["low"]))
                if result_status is None:
                    continue
                update_forex_alert(
                    signal_id,
                    {
                        "result_status": result_status,
                        "result_updated_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
                    },
                )
                alert["result_status"] = result_status
                updated += 1
                message = format_forex_result(alert, result_status)
                recipients = {int(value) for value in alert.get("chat_ids", [])} & forex_subscribers
                for chat_id in recipients:
                    try:
                        response = await bot.send_message(chat_id=chat_id, text=message)
                        sent += 1
                        log_forex_notification_attempt(
                            signal_id=signal_id,
                            pair=pair_name,
                            chat_id=chat_id,
                            status="sent",
                            response=_telegram_response(response),
                            skip_reason=None,
                            kind="result",
                        )
                    except Exception as exc:
                        log_forex_notification_attempt(
                            signal_id=signal_id,
                            pair=pair_name,
                            chat_id=chat_id,
                            status="skipped",
                            response=repr(exc),
                            skip_reason="telegram_error",
                            kind="result",
                        )
                if result_status in {"tp2_hit", "sl_hit"}:
                    break
        except Exception as exc:
            logger.exception("Forex result check failed signal_id=%s pair=%s", signal_id, pair_name)
            log_forex_notification_attempt(
                signal_id=signal_id,
                pair=pair_name,
                status="skipped",
                response=repr(exc),
                skip_reason="result_check_error",
                kind="result",
            )
    return {"checked": checked, "updated": updated, "sent": sent}


async def run_forex_alert_scan(bot: Bot, provider: ForexDataProvider | None = None) -> dict[str, Any]:
    selected_provider = provider or get_forex_provider()
    result_notifications = await check_forex_alert_results(bot, selected_provider)
    scan = await scan_forex(selected_provider, save=True)
    all_subscribers = get_subscribers()
    forex_subscribers = get_subscribers("forex")
    sent = skipped = eligible = 0

    for signal in scan.signals:
        payload = _payload(signal)
        signal_id = payload["signal_id"]
        pair = signal.pair.upper()
        skip_reason = forex_skip_reason(signal)
        if skip_reason:
            skipped += 1
            log_forex_notification_attempt(
                signal_id=signal_id,
                pair=pair,
                status="skipped",
                response="none",
                skip_reason=skip_reason,
            )
            continue
        eligible += 1
        if should_skip_forex_alert(signal):
            skipped += 1
            log_forex_notification_attempt(
                signal_id=signal_id,
                pair=pair,
                status="skipped",
                response="none",
                skip_reason="duplicate",
            )
            continue
        if not all_subscribers:
            skipped += 1
            log_forex_notification_attempt(
                signal_id=signal_id,
                pair=pair,
                status="skipped",
                response="none",
                skip_reason="no_subscribers",
            )
            continue

        message = format_forex_alert(payload)
        sent_to: list[int] = []
        for chat_id in all_subscribers:
            if chat_id not in forex_subscribers:
                log_forex_notification_attempt(
                    signal_id=signal_id,
                    pair=pair,
                    chat_id=chat_id,
                    status="skipped",
                    response="none",
                    skip_reason="market_preference",
                )
                continue
            try:
                response = await bot.send_message(
                    chat_id=chat_id,
                    text=message,
                    reply_markup=forex_alert_keyboard(signal_id),
                )
                sent += 1
                sent_to.append(chat_id)
                log_forex_notification_attempt(
                    signal_id=signal_id,
                    pair=pair,
                    chat_id=chat_id,
                    status="sent",
                    response=_telegram_response(response),
                    skip_reason=None,
                )
            except Exception as exc:
                log_forex_notification_attempt(
                    signal_id=signal_id,
                    pair=pair,
                    chat_id=chat_id,
                    status="skipped",
                    response=repr(exc),
                    skip_reason="telegram_error",
                )
        if not sent_to:
            skipped += 1
            continue

        save_signal(
            signal_id,
            {
                **payload,
                "side": "buy" if signal.direction == "LONG" else "sell",
                "stop_loss": signal.stopLoss,
                "analysis": message,
            },
        )
        save_forex_alert(
            signal_id,
            {
                "pair": pair,
                "direction": signal.direction,
                "timeframe": signal.timeframe,
                "entry": signal.entry,
                "stop_loss": signal.stopLoss,
                "tp1": signal.tp1,
                "tp2": signal.tp2,
                "chat_ids": sent_to,
                "provider": scan.provider,
            },
        )
        mark_forex_alert_sent(signal)

    summary = {
        "status": "ok",
        "configured": scan.configured,
        "provider": scan.provider,
        "signals": len(scan.signals),
        "eligible": eligible,
        "sent": sent,
        "skipped": skipped,
        "result_notifications": result_notifications,
        "errors": scan.errors,
    }
    logger.info("forex_alert_scan_complete %s", summary)
    return summary
