"""Concurrent production-bot SQLite writer for the offline soak; delivery is disabled.

Runs the bot's real scheduled dispatch loops (crypto outbox + outcome events and
Forex dispatch) from a separate code root -- normally the exact production bot
source -- against the soak's private database copy, in its own process exactly
like pm2 runs the bot beside the API. Telegram is replaced by a recorder that
never opens a socket, all external connections are blocked, and every failed
loop iteration is counted (never suppressed) in bot-writer.json.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import socket
import sys
import time
from types import SimpleNamespace

ROOT = Path(os.environ["BOT_WRITER_CODE_ROOT"]).resolve()
OUTPUT = Path(os.environ["SOAK_OUTPUT"]).resolve()
HARNESS = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
sys.dont_write_bytecode = True
_connect = socket.socket.connect


def _local_only(self, address):
    if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Offline bot writer prohibits external connections")
    return _connect(self, address)


socket.socket.connect = _local_only
import importlib.util  # noqa: E402

# Load the tracer by path: the bot's own code root has an unrelated scripts package.
_spec = importlib.util.spec_from_file_location("soak_sqlite_lock_trace", HARNESS / "sqlite_lock_trace.py")
sqlite_lock_trace = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sqlite_lock_trace)

sqlite_lock_trace.install(OUTPUT / "sqlite-locks.jsonl", "bot")
STATS = {"started_at": time.time(), "deliveries_recorded": 0, "loop_failures": 0, "lock_failures": 0,
         "crypto_polls": 0, "forex_polls": 0, "max_event_loop_lag_seconds": 0.0, "failure_messages": []}


class CountingHandler(logging.Handler):
    def emit(self, record):
        if record.levelno < logging.ERROR:
            return
        STATS["loop_failures"] += 1
        text = record.getMessage() + (" " + repr(record.exc_info[1]) if record.exc_info else "")
        if "locked" in text:
            STATS["lock_failures"] += 1
        if len(STATS["failure_messages"]) < 20:
            STATS["failure_messages"].append({"at": time.time(), "logger": record.name, "message": text[:300]})


class PollCounter(logging.Handler):
    def emit(self, record):
        message = record.getMessage()
        if "Canonical Telegram dispatch poll complete" in message:
            STATS["crypto_polls"] += 1
        elif "Forex Telegram dispatch complete" in message:
            STATS["forex_polls"] += 1


class RecordingBot:
    """Delivery disabled: records a message id; never contacts Telegram."""

    def __init__(self):
        self.next_id = 900_000

    async def send_message(self, chat_id, text, **kwargs):
        await asyncio.sleep(0.05)  # Comparable to a fast Telegram round trip.
        self.next_id += 1
        STATS["deliveries_recorded"] += 1
        return SimpleNamespace(message_id=self.next_id, date=None, reply_to_message=None, chat_id=chat_id)


async def lag_monitor():
    previous = time.monotonic()
    last_write = 0.0
    while True:
        await asyncio.sleep(0.05)
        now = time.monotonic()
        STATS["max_event_loop_lag_seconds"] = max(STATS["max_event_loop_lag_seconds"], now - previous - 0.05)
        previous = now
        if now - last_write >= 1:
            STATS["sqlite"] = dict(sqlite_lock_trace.SUMMARY)
            (OUTPUT / "bot-writer.json").write_text(json.dumps(STATS, indent=2))
            last_write = now


async def main():
    from app.utils.database import init_db
    from app.forex.storage import ensure_forex_schema
    from bot.alerts import alert_loop, forex_alert_loop
    init_db()  # The production bot runs init_db at every start, as here.
    ensure_forex_schema()
    bot = RecordingBot()
    await asyncio.gather(lag_monitor(), alert_loop(bot), forex_alert_loop(bot))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger().addHandler(CountingHandler())
    logging.getLogger().addHandler(PollCounter())
    logging.getLogger("httpx").setLevel(logging.WARNING)
    os.environ.setdefault("ALERT_STARTUP_DELAY_SECONDS", "0")
    os.environ.setdefault("FOREX_TELEGRAM_DISPATCH_STARTUP_DELAY_SECONDS", "0")
    try:
        asyncio.run(main())
    finally:
        STATS["sqlite"] = dict(sqlite_lock_trace.SUMMARY)
        (OUTPUT / "bot-writer.json").write_text(json.dumps(STATS, indent=2))
