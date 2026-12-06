"""Build a SYNTHETIC production-shaped SQLite database and stored 4h candles.

For offline contention reproduction only. Every price, trade and review is
generated from a fixed seed; nothing is copied from production. Row counts meet
the release-gate size thresholds so the real API workers run at full size, but a
synthetic fixture never substitutes for the private production copy in a release
gate (docs/crypto_release_gate.md).
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
FOUR_HOURS = timedelta(hours=4)


def _symbols(count):
    base = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "AVAXUSDT", "LINKUSDT"]
    return base + [f"SYN{i:02d}USDT" for i in range(count - len(base))]


def build_candles(out: Path, symbols, bars, end, rng):
    out.mkdir(parents=True, exist_ok=True)
    closes = {}
    for symbol in symbols:
        price = rng.uniform(0.5, 50000) if symbol not in {"BTCUSDT", "ETHUSDT"} else (95000 if symbol == "BTCUSDT" else 3500)
        drift, vol = rng.uniform(-0.0004, 0.0006), rng.uniform(0.008, 0.03)
        start = end - FOUR_HOURS * bars
        candles, series = [], []
        for i in range(bars):
            t = start + FOUR_HOURS * i
            o = price
            c = max(1e-6, o * math.exp(rng.gauss(drift, vol)))
            h = max(o, c) * (1 + abs(rng.gauss(0, vol / 2)))
            low = min(o, c) * (1 - abs(rng.gauss(0, vol / 2)))
            candles.append({"t": int(t.timestamp() * 1000), "o": f"{o:.8g}", "h": f"{h:.8g}", "l": f"{low:.8g}",
                            "c": f"{c:.8g}", "v": f"{rng.uniform(1e3, 1e6):.2f}"})
            series.append((t, o, h, low, c))
            price = c
        closes[symbol] = series
        (out / f"{symbol}_4h.json").write_text(json.dumps({"symbol": symbol, "candles": candles,
            "requested_end": end.isoformat(), "fetched_at": end.isoformat(), "synthetic": True}))
    return closes


def build_database(path: Path, closes, rng, *, trades, reviews, active_legacy, active_production, pad_mb):
    os.environ["DATABASE_URL"] = "sqlite:///" + str(path)
    sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
    from app.utils.database import init_db
    from app.services.tracking_ledger import ensure_tracking_ledger as ensure_ledger
    init_db()
    c = sqlite3.connect(path)
    ensure_ledger(c)
    c.commit()
    symbols = list(closes)
    now = datetime.now(UTC).replace(microsecond=0)
    canonical = now - timedelta(days=60)
    c.execute("UPDATE telegram_dispatch_config SET canonical_started_at=?, outcome_started_at=? WHERE id=1",
              (canonical.isoformat(), canonical.isoformat()))
    statuses = [("TP2_HIT", "WIN", "closed", 2.0), ("SL_HIT", "LOSS", "closed", -1.0), ("EXPIRED", "EXPIRED", "expired", 0.0),
                ("CLOSED_AFTER_TP1", "WIN", "closed", 0.5), ("BREAK_EVEN", "BREAK_EVEN", "closed", 0.0)]
    columns = ("symbol,timeframe,exchange,direction,entry_zone_low,entry_zone_high,stop_loss,take_profit_1,take_profit_2,"
               "risk_reward,confidence,reason,invalidation,created_at,status,result,lifecycle_status,lifecycle_events,"
               "outcome_checked_at,closed_at,pnl_r_multiple,setup_score,regime_label,signal_fingerprint,expires_at,"
               "strategy_version,strategy_decision,outcome_tracking_mode,entry_status,opportunity_key,executable_at")
    marks = ",".join("?" * len(columns.split(",")))

    def plan(symbol, at_index, direction):
        t, _o, _h, _l, close = closes[symbol][at_index]
        risk = close * rng.uniform(0.01, 0.03)
        if direction == "LONG":
            return t, close * 0.999, close * 1.001, close - risk, close + risk * 1.5, close + risk * 3
        return t, close * 0.999, close * 1.001, close + risk, close - risk * 1.5, close - risk * 3

    rows = []
    closed = trades - active_legacy - active_production
    for i in range(closed):
        symbol = rng.choice(symbols)
        idx = rng.randrange(260, len(closes[symbol]) - 60)
        direction = rng.choice(["LONG", "SHORT"])
        t, lo, hi, sl, tp1, tp2 = plan(symbol, idx, direction)
        status, result, life, r = rng.choice(statuses)
        events = json.dumps([{"event": "ENTRY", "at": t.isoformat()}, {"event": status, "at": (t + FOUR_HOURS * 6).isoformat()}])
        rows.append((symbol, "4h", "hyperliquid", direction, lo, hi, sl, tp1, tp2, 2.0, rng.uniform(55, 90),
                     "Synthetic closed setup " + "x" * rng.randrange(80, 400), "Synthetic invalidation", t.isoformat(),
                     status, result, life, events, (t + FOUR_HOURS * 6).isoformat(), (t + FOUR_HOURS * 6).isoformat(), r,
                     rng.uniform(50, 95), rng.choice(["TRENDING", "RANGING", "VOLATILE"]), f"syn-{i}", None,
                     None, None, None, "READY", None, None))
    for i in range(active_legacy):
        symbol = rng.choice(symbols)
        idx = len(closes[symbol]) - rng.randrange(3, 30)
        direction = rng.choice(["LONG", "SHORT"])
        t, lo, hi, sl, tp1, tp2 = plan(symbol, idx, direction)
        rows.append((symbol, "4h", "hyperliquid", direction, lo, hi, sl, tp1, tp2, 2.0, 70.0, "Synthetic active setup",
                     "Synthetic invalidation", t.isoformat(), rng.choice(["PENDING", "OPEN"]), "OPEN", "active", "[]",
                     None, None, None, 70.0, "TRENDING", f"syn-active-{i}", (t + timedelta(days=5)).isoformat(),
                     None, None, None, "READY", None, None))
    production = []
    for i in range(active_production):
        symbol = symbols[i % len(symbols)]
        idx = len(closes[symbol]) - rng.randrange(3, 12)
        direction = rng.choice(["LONG", "SHORT"])
        t, lo, hi, sl, tp1, tp2 = plan(symbol, idx, direction)
        key = f"synthetic-production-{i}"
        production.append(key)
        rows.append((symbol, "4h", "hyperliquid", direction, lo, hi, sl, tp1, tp2, 2.0, 80.0, "Synthetic production setup",
                     "Synthetic invalidation", t.isoformat(), "OPEN", "OPEN", "active", "[]", None, None, None, 80.0,
                     "TRENDING", key, (now + timedelta(days=3)).isoformat(), "v2", "TRADE", "PRODUCTION", "READY", key, t.isoformat()))
    c.executemany(f"INSERT INTO trade_ideas ({columns}) VALUES ({marks})", rows)
    recipients = [str(1000 + n) for n in range(6)]
    for key in production:
        trade_id, executable_at = c.execute("SELECT id, executable_at FROM trade_ideas WHERE opportunity_key=?", (key,)).fetchone()
        cur = c.execute("""INSERT INTO telegram_dispatches(trade_idea_id,opportunity_key,status,eligible_at,recipients_initialized_at,
            attempt_count,dispatched_at,created_at,updated_at) VALUES(?,?,'SUCCEEDED',?,?,1,?,?,?)""",
            (trade_id, key, executable_at, executable_at, executable_at, executable_at, executable_at))
        for n, chat in enumerate(recipients):
            c.execute("""INSERT INTO telegram_dispatch_recipients(dispatch_id,chat_id,status,attempt_count,sent_at,telegram_message_id,
                created_at,updated_at) VALUES(?,?,'SENT',1,?,?,?,?)""", (cur.lastrowid, chat, executable_at, 5000 + trade_id * 10 + n,
                executable_at, executable_at))
    regimes = ["TRENDING", "RANGING", "VOLATILE"]
    batch = []
    start = now - timedelta(days=200)
    for i in range(reviews):
        at = start + timedelta(seconds=i * 200 * 86400 // reviews)
        batch.append((rng.choice(symbols), "4h", "hyperliquid", rng.choice(["LONG", "SHORT"]), int(rng.random() < 0.04),
                      "Synthetic rejection reason", rng.uniform(20, 90), rng.uniform(20, 90), 0.0, rng.uniform(0, 100),
                      rng.choice(regimes), "ALIGNED", None, at.isoformat(sep=" ")))
        if len(batch) == 50000:
            c.executemany("""INSERT INTO signal_reviews(symbol,timeframe,exchange,direction,accepted,reason,base_score,adjusted_score,
                confidence_adjustment,regime_score,regime_label,trend_alignment,reversal_confirmations,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", batch)
            batch.clear()
    if batch:
        c.executemany("""INSERT INTO signal_reviews(symbol,timeframe,exchange,direction,accepted,reason,base_score,adjusted_score,
            confidence_adjustment,regime_score,regime_label,trend_alignment,reversal_confirmations,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", batch)
    # Append-only archive volume so the file is large like production's (bytes only, no meaning).
    blob = os.urandom(64 * 1024)
    for i in range(pad_mb * 16):
        c.execute("INSERT INTO score_market_snapshots VALUES(?,?,?)", (f"synthetic-pad-{i:08d}", blob, start.isoformat()))
    c.commit()
    c.execute("ANALYZE")
    c.commit()
    mode = c.execute("PRAGMA journal_mode").fetchone()[0]
    c.close()
    return mode


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True, help="New directory OUTSIDE the repository")
    p.add_argument("--markets", type=int, default=50)
    p.add_argument("--bars", type=int, default=1500)
    p.add_argument("--trades", type=int, default=40500)
    p.add_argument("--reviews", type=int, default=1050000)
    p.add_argument("--active-legacy", type=int, default=100)
    p.add_argument("--active-production", type=int, default=20)
    p.add_argument("--pad-mb", type=int, default=3000)
    p.add_argument("--seed", type=int, default=20261206)
    args = p.parse_args()
    out = args.output.resolve()
    if str(out).startswith(str(ROOT) + os.sep) or out.exists():
        raise SystemExit("Use a NEW directory outside the repository")
    out.mkdir(parents=True, mode=0o700)
    rng = random.Random(args.seed)
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    end -= timedelta(hours=end.hour % 4)
    closes = build_candles(out / "candles", _symbols(args.markets), args.bars, end, rng)
    mode = build_database(out / "synthetic.db", closes, rng, trades=args.trades, reviews=args.reviews,
                          active_legacy=args.active_legacy, active_production=args.active_production, pad_mb=args.pad_mb)
    print(json.dumps({"database": str(out / "synthetic.db"), "candles": str(out / "candles"), "journal_mode": mode,
                      "bytes": (out / "synthetic.db").stat().st_size, "synthetic": True}))


if __name__ == "__main__":
    main()
