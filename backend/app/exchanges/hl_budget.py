"""Weighted, process-shared admission for Hyperliquid /info on one host."""
import asyncio
from contextlib import asynccontextmanager, closing
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
import logging
import math
import random
import sqlite3
import time
from uuid import uuid4

from app.config import get_settings
from app.exchanges.base import MarketDataUnavailable

tracking = ContextVar("tracking", default=False)
interactive = ContextVar("interactive", default=False)
shared_demand = ContextVar("shared_demand", default=None)
logger = logging.getLogger(__name__)


def weight(payload):
    # Reserve an inclusive upper bound before sending. Funding windows are hourly.
    kind = payload["type"]
    if kind == "candleSnapshot":
        req = payload["req"]
        interval = req["interval"]
        step = int(interval[:-1]) * {"m": 60, "h": 3600, "d": 86400}[interval[-1]] * 1000
        return 20 + math.ceil(((req["endTime"] - req["startTime"]) // step + 1) / 60)
    if kind == "fundingHistory":
        return 20 + math.ceil(((payload["endTime"] - payload["startTime"]) // 3600000 + 1) / 20)
    return 20


def backoff(attempt, retry_after=None, *, floor=1):
    delay = min(30, max(floor, get_settings().hyperliquid_candle_fetch_backoff_seconds) * 2**attempt)
    delay *= random.uniform(0.75, 1)
    if retry_after:
        try:
            seconds = int(retry_after)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(retry_after).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                return delay
        delay = max(delay, seconds)
    return delay


def _schedule(ticket, cost, urgent=False, cooldown=0):
    # Transactions never span a network call or sleep. Expire abandoned waiters.
    settings = get_settings()
    with closing(sqlite3.connect(settings.hyperliquid_budget_path, timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS pace (id INTEGER PRIMARY KEY, ready REAL, streak INTEGER)")
        db.execute("INSERT OR IGNORE INTO pace VALUES (1,0,0)")
        db.execute("CREATE TABLE IF NOT EXISTS queue (ticket TEXT UNIQUE, urgent INTEGER, seen REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS charges (stamp REAL, cost INTEGER, lane INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS pause (id INTEGER PRIMARY KEY, until_at REAL)")
        now = time.time()
        if cooldown:
            db.execute("""INSERT INTO pause VALUES(1,?)
                          ON CONFLICT(id) DO UPDATE SET until_at=max(until_at,excluded.until_at)""",
                       (now + cooldown,))
            return
        db.execute("DELETE FROM queue WHERE seen < ?", (now-30,))
        if not cost:
            db.execute("DELETE FROM queue WHERE ticket=?", (ticket,))
            return
        db.execute("""INSERT INTO queue VALUES (?,?,?)
                      ON CONFLICT(ticket) DO UPDATE SET seen=excluded.seen, urgent=excluded.urgent""", (ticket, urgent, now))
        ready, streak = db.execute("SELECT ready,streak FROM pace").fetchone()
        pause = db.execute("SELECT coalesce(max(until_at),0) FROM pause").fetchone()[0]
        if pause > now:
            return pause - now
        db.execute("DELETE FROM charges WHERE stamp<=?", (now-60,))
        used, reserved_used = db.execute("""SELECT coalesce(sum(cost),0),
            coalesce(sum(cost) FILTER (WHERE lane=2),0) FROM charges""").fetchone()
        last = db.execute("SELECT stamp,lane FROM charges ORDER BY rowid DESC LIMIT 1").fetchone()
        limit = settings.hyperliquid_weight_per_minute
        # Leave room for two 240-bar charts, inside the rolling minute limit.
        reserve = min(50, limit // 6)
        ordinary = db.execute("""SELECT ticket FROM queue WHERE urgent<2
            ORDER BY (urgent=?) DESC,rowid LIMIT 1""", (streak < 3,)).fetchone()
        front = db.execute("SELECT ticket FROM queue WHERE urgent=2 ORDER BY rowid LIMIT 1").fetchone()
        # Let a chart borrow the next slot. Repay its entire cost before bulk work.
        # Only the reserved allowance permits consecutive jumps.
        front_turn = front and (not ordinary or not last or last[1] != 2 or reserved_used < reserve)
        if urgent == 2:
            if not front_turn or ticket != front[0]:
                return 0.1
        elif front_turn or ticket != ordinary[0]:
            return 0.15
        elif ready > now:
            return ready - now
        if used + cost > limit or (urgent != 2 and used - reserved_used + cost > limit - reserve):
            return 0.25
        delay = settings.hyperliquid_candle_request_delay_seconds
        if last and last[0] + delay > now:
            return last[0] + delay - now
        gap = max(delay, cost * 60 / limit)
        db.execute("INSERT INTO charges VALUES (?,?,?)", (now, cost, urgent))
        db.execute("UPDATE pace SET ready=?,streak=?",
                   (max(now, ready) + gap, streak if urgent == 2 else streak+1 if urgent else 0))
        db.execute("DELETE FROM queue WHERE ticket=?", (ticket,))
        return 0


@asynccontextmanager
async def admission(payload):
    loop = asyncio.get_running_loop()
    if not hasattr(loop, "_swiftchart_hl_slots"):
        loop._swiftchart_hl_slots = asyncio.Semaphore(get_settings().hyperliquid_candle_concurrency)
    ticket = uuid4().hex
    cost = weight(payload)
    admitted = False
    try:
        while True:
            async with loop._swiftchart_hl_slots:
                demand = shared_demand.get()
                lane = 2 if interactive.get() or (demand and demand["interactive"]) else int(tracking.get())
                wait = await asyncio.to_thread(_schedule, ticket, cost, lane)
                if not wait:
                    admitted = True
                    yield
                    return
            if wait > 60:
                raise MarketDataUnavailable("Hyperliquid cooldown pending, retry later")
            await asyncio.sleep(min(wait, 0.5 if demand else 5))
    finally:
        if not admitted:
            await asyncio.to_thread(_schedule, ticket, 0)


async def defer(seconds):
    logger.warning("Hyperliquid HTTP 429, pausing shared requests for %.2fs", seconds)
    await asyncio.to_thread(_schedule, None, 0, cooldown=seconds)
