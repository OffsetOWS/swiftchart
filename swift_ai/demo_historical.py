"""Point-in-time 10-signal historical demonstration for Swift AI Decision Intelligence MVP.

Reads genuine SwiftChart signals from `qr02.sqlite` strictly BEFORE the frozen
December 10, 2026 holdout (`RESEARCH_HOLDOUT_UTC = 2026-12-10T00:00:00+00:00`),
builds a temporary point-in-time Historical Intelligence store, evaluates 10 diverse
historical signals with zero future leakage, persists all decisions in isolated SQLite
storage, and runs counterfactual evaluation on skipped signals.

Uses `MockDecisionProvider` (`is_mocked=True`) by default when no live credentials are
configured, and clearly distinguishes mocked from genuine model decisions.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from swift_ai.config import SwiftAISettings
from swift_ai.counterfactual import SKIPPED_ACTIONS, evaluate_counterfactual_from_verified_ledger
from swift_ai.providers import MockDecisionProvider
from swift_ai.schemas import SignalInput
from swift_ai.service import SwiftAIDecisionService
from swift_ai.storage import DecisionStore

HOLDOUT_UTC = "2026-12-10T00:00:00+00:00"
DEFAULT_QR02_PATH = (
    Path(__file__).resolve().parents[3] / "checked" / "data" / "qr02.sqlite"
)

HI_SCHEMA = """
CREATE TABLE historical_observations (
    obs_id INTEGER NOT NULL,
    cohort TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    setup_family TEXT NOT NULL,
    direction TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    market_regime TEXT NOT NULL,
    btc_5d_aligned INTEGER,
    btc_24h_aligned INTEGER,
    btc_transition INTEGER,
    breadth_band TEXT,
    vol_band TEXT,
    decision_at TEXT NOT NULL,
    outcome_known_at TEXT NOT NULL,
    utc_day TEXT NOT NULL,
    filled INTEGER NOT NULL,
    net_r REAL NOT NULL,
    win INTEGER NOT NULL,
    hit_tp1 INTEGER NOT NULL,
    hit_tp2 INTEGER NOT NULL,
    full_sl INTEGER NOT NULL,
    hold_h REAL,
    mfe_r REAL,
    mae_r REAL,
    has_funding INTEGER NOT NULL,
    has_price_path INTEGER NOT NULL,
    PRIMARY KEY (cohort, obs_id)
);
CREATE INDEX idx_hi_lookup
    ON historical_observations (cohort, direction, timeframe, market_regime, outcome_known_at);
CREATE INDEX idx_hi_family
    ON historical_observations (cohort, setup_family, direction, timeframe, outcome_known_at);
"""


def _norm_ts(ts: str | None) -> str | None:
    if not ts:
        return None
    s = str(ts).strip()
    if " " in s and "T" not in s:
        s = s.replace(" ", "T", 1)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    elif "+" not in s:
        s = s + "+00:00"
    return s


def _compute_net_r(row: sqlite3.Row | dict[str, Any]) -> float | None:
    gross = row["gross"] if row["gross"] is not None else row["replay_gross"]
    if gross is None:
        return None
    fee = float(row["fee"] or 0.0)
    funding = float(row["funding"] or 0.0)
    return round(float(gross) - fee - funding, 4)


def _build_pre_holdout_hi_store(qr02_path: Path, out_hi_path: Path) -> int:
    """Populate a point-in-time Historical Intelligence store strictly < 2026-12-10."""
    src = sqlite3.connect(f"file:{qr02_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    rows = src.execute(
        """
        SELECT source_id, strategy_version, setup_family, direction, timeframe, market_regime,
               decision_at, exit_at, expires_at, recorded_entry, gross, replay_gross, fee, funding,
               ledger_status, tp1_at, tp2_at, sl_at, holding_h, mfe_floor, mae_floor, path_test
        FROM crypto_ideas
        WHERE decision_at < ?
          AND COALESCE(exit_at, expires_at) IS NOT NULL
          AND COALESCE(exit_at, expires_at) < ?
          AND timeframe = '4h'
          AND direction IN ('LONG', 'SHORT')
          AND (gross IS NOT NULL OR replay_gross IS NOT NULL OR eligible = 1)
        ORDER BY decision_at ASC, source_id ASC
        """,
        (HOLDOUT_UTC, HOLDOUT_UTC),
    ).fetchall()
    src.close()

    dst = sqlite3.connect(str(out_hi_path))
    dst.executescript(HI_SCHEMA)
    batch: list[tuple[Any, ...]] = []
    for r in rows:
        dec = _norm_ts(r["decision_at"])
        known = _norm_ts(r["exit_at"] or r["expires_at"])
        if not dec or not known or dec >= HOLDOUT_UTC or known >= HOLDOUT_UTC:
            continue
        net_r = _compute_net_r(r)
        filled = 1 if (r["recorded_entry"] or net_r is not None) else 0
        net_val = float(net_r) if net_r is not None else 0.0
        status = str(r["ledger_status"] or "").upper()
        win = 1 if (filled and net_val > 0) else 0
        hit_tp1 = 1 if (r["tp1_at"] or "TP1" in status or "TP2" in status) else 0
        hit_tp2 = 1 if (r["tp2_at"] or "TP2" in status) else 0
        full_sl = 1 if ((r["sl_at"] or "SL" in status) and not hit_tp1) else 0
        batch.append(
            (
                int(r["source_id"]),
                "verified_a1_wider",
                "v1",
                str(r["setup_family"] or "trend_continuation"),
                str(r["direction"]).upper(),
                str(r["timeframe"]).lower(),
                str(r["market_regime"] or "UNKNOWN").upper(),
                None,
                None,
                None,
                None,
                None,
                dec,
                known,
                dec[:10],
                filled,
                round(net_val, 4),
                win,
                hit_tp1,
                hit_tp2,
                full_sl,
                float(r["holding_h"]) if r["holding_h"] is not None else None,
                float(r["mfe_floor"]) if r["mfe_floor"] is not None else None,
                float(r["mae_floor"]) if r["mae_floor"] is not None else None,
                1 if r["funding"] is not None else 0,
                1 if r["path_test"] else 0,
            )
        )
    dst.executemany(
        """
        INSERT OR IGNORE INTO historical_observations VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        batch,
    )
    dst.commit()
    count = dst.execute("SELECT COUNT(*) FROM historical_observations").fetchone()[0]
    dst.close()
    return int(count)


def _select_10_historical_signals(qr02_path: Path) -> list[dict[str, Any]]:
    """Select 10 genuine, diverse pre-Dec-10 historical SwiftChart signals."""
    src = sqlite3.connect(f"file:{qr02_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    candidates = src.execute(
        """
        SELECT ci.*, mc.atr_percentile
        FROM crypto_ideas ci
        LEFT JOIN market_context mc ON mc.idea_id = ci.source_id
        WHERE ci.decision_at >= '2026-10-15T00:00:00+00:00'
          AND ci.decision_at < ?
          AND ci.timeframe = '4h'
          AND ci.direction IN ('LONG', 'SHORT')
          AND ci.entry_zone_low > 0 AND ci.entry_zone_high > 0
          AND ci.stop_loss > 0 AND ci.take_profit_1 > 0 AND ci.take_profit_2 > 0
          AND ci.gross IS NOT NULL
        ORDER BY ci.decision_at DESC
        LIMIT 800
        """,
        (HOLDOUT_UTC,),
    ).fetchall()

    selected: list[dict[str, Any]] = []
    seen_buckets: set[tuple[str, str, str]] = set()
    seen_symbols: set[str] = set()

    for row in candidates:
        d = dict(row)
        net_val = _compute_net_r(d)
        if net_val is None:
            continue
        d["computed_net_r"] = net_val
        sym = str(d["symbol"])
        bucket = (str(d["direction"]), str(d["market_regime"] or "UNKNOWN"), "WIN" if net_val > 0 else "LOSS")
        if bucket not in seen_buckets and sym not in seen_symbols:
            seen_buckets.add(bucket)
            seen_symbols.add(sym)
            selected.append(d)
        if len(selected) >= 10:
            break

    if len(selected) < 10:
        for row in candidates:
            d = dict(row)
            net_val = _compute_net_r(d)
            if net_val is None:
                continue
            d["computed_net_r"] = net_val
            sym = str(d["symbol"])
            if sym not in seen_symbols:
                seen_symbols.add(sym)
                selected.append(d)
            if len(selected) >= 10:
                break

    for item in selected:
        dec = _norm_ts(item["decision_at"]) or ""
        dt = datetime.fromisoformat(dec)
        low_24h = (dt - timedelta(hours=24)).isoformat()
        breadth = src.execute(
            """
            SELECT COUNT(DISTINCT symbol || '|' || signal_candle_time)
            FROM crypto_ideas
            WHERE direction = ? AND timeframe = '4h'
              AND decision_at >= ? AND decision_at < ?
            """,
            (item["direction"], low_24h, dec),
        ).fetchone()[0]
        item["causal_breadth_24h"] = int(breadth or 0)

    src.close()
    selected.sort(key=lambda r: str(r["decision_at"]))
    return selected[:10]


async def run_demo(qr02_path: Path) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="swift_ai_demo_") as tmp:
        tmp_dir = Path(tmp)
        hi_path = tmp_dir / "historical_intelligence_pre_dec10.sqlite"
        ai_db_path = tmp_dir / "swift_ai_demo.db"

        obs_count = _build_pre_holdout_hi_store(qr02_path, hi_path)
        raw_signals = _select_10_historical_signals(qr02_path)

        settings = SwiftAISettings(
            swift_ai_enabled=True,
            swift_ai_provider="mock",
            swift_ai_db_path=str(ai_db_path),
            historical_intelligence_store_path=str(hi_path),
            historical_intelligence_min_filled=25,
            historical_intelligence_min_independent_blocks=6,
            historical_intelligence_min_active_days=8,
        )
        provider = MockDecisionProvider()
        store = DecisionStore(ai_db_path)
        service = SwiftAIDecisionService(settings, provider=provider, store=store)

        results: list[dict[str, Any]] = []
        full_records: list[dict[str, Any]] = []

        for row in raw_signals:
            dec_ts = _norm_ts(row["decision_at"]) or ""
            regime = str(row.get("market_regime") or "UNKNOWN").upper()
            signal = SignalInput(
                signal_id=f"qr02-{row['source_id']}",
                opportunity_key=str(row.get("setup_id") or f"qr02:{row['source_id']}"),
                symbol=str(row["symbol"]),
                timeframe=str(row["timeframe"]),
                exchange=str(row.get("exchange") or "hyperliquid"),
                direction=str(row["direction"]),
                setup_family=str(row.get("setup_family") or "trend_continuation"),
                market_regime=regime,
                strategy_version="v1",
                confidence_score=float(row.get("confidence") or row.get("setup_score") or 75.0),
                entry_status=str(row.get("entry_status") or "READY"),
                strategy_decision=str(row.get("strategy_decision") or "TRADE"),
                entry_zone_low=float(row["entry_zone_low"]),
                entry_zone_high=float(row["entry_zone_high"]),
                stop_loss=float(row["stop_loss"]),
                take_profit_1=float(row["take_profit_1"]),
                take_profit_2=float(row["take_profit_2"]),
                decision_at=dec_ts,
                entry_delay_h=float(row["entry_delay_h"]) if row.get("entry_delay_h") is not None else None,
                atr_percentile=float(row["atr_percentile"]) if row.get("atr_percentile") is not None else None,
                same_direction_24h_signals=int(row["causal_breadth_24h"]),
            )
            decision = await service.evaluate_signal(signal, persist=True)

            cf_verdict = None
            if decision.action in SKIPPED_ACTIONS:
                cf = evaluate_counterfactual_from_verified_ledger(
                    decision,
                    ledger_status=str(row.get("ledger_status") or "CLOSED"),
                    validated_label=str(row.get("ledger_status") or "CLOSED"),
                    gross_r=row.get("gross"),
                    net_r=row["computed_net_r"],
                    mfe_r=row.get("mfe_floor"),
                    mae_r=row.get("mae_floor"),
                    holding_h=row.get("holding_h"),
                )
                store.save_counterfactual(cf)
                cf_verdict = cf.counterfactual_verdict

            hist_metrics = decision.supporting_statistics.get("historical_metrics") or {}
            denoms = decision.supporting_statistics.get("denominators") or {}
            results.append(
                {
                    "signal_id": decision.signal_id,
                    "decision_at": decision.decision_at[:19],
                    "symbol": decision.symbol,
                    "direction": decision.direction,
                    "regime": regime,
                    "matched_filled": denoms.get("filled_trades", 0),
                    "hist_exp_r": hist_metrics.get("avg_modeled_net_r_per_filled"),
                    "action": decision.action,
                    "size_mult": decision.size_multiplier,
                    "quality": decision.evidence_quality,
                    "is_mocked": decision.is_mocked,
                    "actual_net_r": row["computed_net_r"],
                    "cf_verdict": cf_verdict,
                }
            )
            full_records.append(decision.model_dump(mode="json"))

        # Pick 3 diverse representative examples (e.g., ENTER/REDUCE, REJECT, ABSTAIN/WAIT if present)
        reps: list[dict[str, Any]] = []
        seen_actions: set[str] = set()
        for rec in full_records:
            if rec["action"] not in seen_actions:
                seen_actions.add(rec["action"])
                reps.append(rec)
            if len(reps) >= 3:
                break

        return {
            "holdout_utc": HOLDOUT_UTC,
            "pre_holdout_observations_indexed": obs_count,
            "provider": provider.provider_name,
            "model": provider.model_name,
            "is_mocked": provider.is_mocked,
            "decisions_persisted": len(store.list_decisions(limit=100)),
            "counterfactual_summary": store.counterfactual_summary(),
            "results": results,
            "representative_examples": reps,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 10-signal point-in-time Swift AI demo.")
    parser.add_argument("--qr02", type=Path, default=DEFAULT_QR02_PATH, help="Path to qr02.sqlite")
    args = parser.parse_args()
    output = asyncio.run(run_demo(args.qr02))
    print(json.dumps(output, indent=2, default=str))


if __name__ == "__main__":
    main()
