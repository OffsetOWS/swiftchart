"""Offline only. Project decision geometry from the frozen QR-02 SQLite file."""
import argparse
from collections import Counter
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory


def run(path, baseline):
    from app.models.schemas import TradeIdea
    from app.services.trade_history import save_trade_ideas
    from app.services.telegram_dispatch import claim_telegram_dispatches
    from app.utils.database import get_connection
    from app.config import get_settings
    if not baseline:
        from app.strategy.geometry import validate
    get_settings.cache_clear()
    plans = []
    outcomes = Counter()
    changes = {}
    clock = datetime.now(UTC).replace(microsecond=0)
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as c:
        # Includes only decision metadata. No market history, exits or outcomes.
        for i, side, tf, family, lo, hi, sl, t1, t2, rr in c.execute("""
            SELECT source_id,direction,timeframe,setup_family,entry_zone_low,
              entry_zone_high,stop_loss,take_profit_1,take_profit_2,risk_reward
            FROM crypto_ideas WHERE generated ORDER BY source_id"""):
            key = f"FIXTURE{i}USDT"
            idea = TradeIdea(symbol=key, timeframe=tf, exchange="hyperliquid", direction=side.title(),
                             entry_zone=(lo,hi), stop_loss=sl, take_profit_1=t1, take_profit_2=t2,
                             risk_reward_ratio=rr, reason="offline", invalid_condition="fixture",
                             confidence_score=80, strategy_version="v1", setup_family=family,
                             entry_status="READY", strategy_decision="TRADE", outcome_tracking_mode="PRODUCTION",
                             signal_candle_time=clock)
            if not baseline:
                verdict = validate(side,lo,hi,sl,t1,t2,family=family,min_rr=2)
                if not verdict.valid:
                    outcomes[verdict.reason] += 1
                    changes[i] = verdict.reason
                    continue
            plans.append(idea)
    saved = save_trade_ideas(plans)
    assert len(saved) == len(plans)
    expected = {p.symbol:(*p.entry_zone,p.stop_loss,p.take_profit_1,p.take_profit_2,p.risk_reward_ratio) for p in plans}
    with get_connection() as c:
        got = {s:tuple(v) for s,*v in c.execute("""SELECT symbol,entry_zone_low,entry_zone_high,
                stop_loss,take_profit_1,take_profit_2,risk_reward FROM trade_ideas
                WHERE strategy_decision='TRADE' AND entry_status='READY' AND lifecycle_status='active'""")}
    assert expected == got
    claimed = set()
    while batch := claim_telegram_dispatches([1001],limit=250):
        assert not claimed.intersection(x.idea.symbol for x in batch)
        claimed.update(x.idea.symbol for x in batch)
    assert claimed == set(expected)
    return dict(admitted=len(saved),active=len(got),claims=len(claimed),price_or_rr_changes=0,
                quarantined=outcomes,changed_ids=changes)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("file", type=Path)
    p.add_argument("--baseline",action="store_true")
    args = p.parse_args()
    os.umask(0o077)
    with TemporaryDirectory() as temp:
        os.environ.update(DATABASE_URL="sqlite:///"+temp+"/test.db",CRYPTO_SCORE_ARCHIVE_ENABLED="false",
                          EXECUTION_AUTOTRADE_ENABLED="false")
        print(json.dumps(run(args.file,args.baseline),indent=2))
