"""Offline builder for the sanitized, indexed Historical Intelligence V1 SQLite store.

Reads pre-cutoff (< 2026-12-10T00:00:00Z) QR-02B verified datasets and historical 4h candles,
computes strictly causal decision-time features, and stores A1 verified outcomes separately
from C2/C3 modeled research outcomes. Never includes hypothetical rejected setups or private data.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys

SCHEMA_SQL = """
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
CREATE INDEX idx_hi_version
    ON historical_observations (cohort, strategy_version, outcome_known_at);
"""


def build_store(scratch_dir: Path, out_path: Path) -> dict[str, int]:
    sys.path.insert(0, str(scratch_dir))
    import qr06_phases2_4 as q6
    import qr06b_factorial as q6b
    import qr08_regime as q8

    CUTOFF = datetime(2026, 12, 10, 0, 0, 0, tzinfo=timezone.utc)
    bars = q6.load_candles_4h()
    events_map = q6b.load_funding_events()
    btc_tab = q8.build_btc_table(bars)
    vol_pct = q8.build_sym_vol_pct(bars)

    conn_qr = sqlite3.connect(str(q8.QR02_DB))
    conn_qr.row_factory = sqlite3.Row
    strict, wider = q8.load_setups(bars, btc_tab, vol_pct, conn_qr)

    # Fetch setup_family and strategy_version for wider & strict from crypto_ideas
    meta = {
        int(r["source_id"]): (
            r["setup_family"] or "trend_continuation",
            (r["strategy_version"] or "LEGACY").split("@")[0][:8],
        )
        for r in conn_qr.execute("SELECT source_id, setup_family, strategy_version FROM crypto_ideas WHERE decision_at < '2026-12-10'")
    }
    conn_qr.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    dst = sqlite3.connect(str(out_path))
    dst.executescript(SCHEMA_SQL)

    counts: dict[str, int] = {}

    def insert_cohort(cohort_name: str, setups: list[dict], strat_code: str) -> None:
        rows_to_insert = []
        for rec in setups:
            d_str = rec["direction"]
            d = 1.0 if d_str == "LONG" else -1.0
            lo, hi, mid, sl, tp1, tp2 = rec["geom"]
            seq = rec["seq"]
            fam, ver = meta.get(rec["id"], ("trend_continuation", "LEGACY"))

            b5 = 1 if (rec["btc_5d_a"] is not None and rec["btc_5d_a"] > 0) else (0 if rec["btc_5d_a"] is not None else None)
            b24 = 1 if (rec["btc_24h_a"] is not None and rec["btc_24h_a"] > 0) else (0 if rec["btc_24h_a"] is not None else None)
            trans = 1 if rec["is_transition"] else 0
            b_band = "HIGH" if rec["breadth_24h"] >= 10 else ("MED" if rec["breadth_24h"] >= 4 else "LOW")
            v_band = (
                "HIGH_Q4" if (rec["vol_pct_pit"] is not None and rec["vol_pct_pit"] >= 0.75)
                else ("LOW_Q1_Q3" if rec["vol_pct_pit"] is not None else None)
            )
            dec_iso = rec["dec_dt"].isoformat()

            filled = 0
            net_r = 0.0
            win = hit_tp1 = hit_tp2 = full_sl = has_f = 0
            hold_h = mfe_r = mae_r = None
            known_dt = seq[min(5, len(seq) - 1)][0] + timedelta(hours=4)

            if strat_code == "A1":
                idx_a = next((i for i in range(min(6, len(seq))) if seq[i][1][2] <= mid <= seq[i][1][1]), None)
                if idx_a is not None:
                    sim = q6b.replay_exit(seq[idx_a:], d_str, mid, sl, tp1, tp2, "1", "conservative", 5.0)
                    fr, hf = q6b.compute_funding_r(rec["id"], d_str, mid, sim["risk"], sim["entry_dt"], sim["fills"], events_map)
                    filled = 1
                    net_r = sim["gross"] - sim["fee"] - fr
                    win = 1 if net_r > 0 else 0
                    hit_tp1 = 1 if sim["hit_tp1"] else 0
                    hit_tp2 = 1 if sim["hit_tp2"] else 0
                    full_sl = 1 if (len(sim["fills"]) == 1 and sim["fills"][0][3] == "sl") else 0
                    hold_h = sim["hold_h"]
                    has_f = 1 if hf else 0
                    known_dt = sim["exit_dt"]
                    mfe_r = max(max(0.0, d * ((b[1] if d > 0 else b[2]) - mid) / sim["risk"]) for bt, b in seq[idx_a:] if bt < known_dt)
                    mae_r = max(max(0.0, d * (mid - (b[2] if d > 0 else b[1])) / sim["risk"]) for bt, b in seq[idx_a:] if bt < known_dt)
            else:
                xc = "2" if strat_code == "C2" else "3"
                adv0 = seq[0][1][2] if d > 0 else seq[0][1][1]
                if d * (adv0 - sl) > 0 and d * (seq[1][1][0] - sl) > 0:
                    o1 = seq[1][1][0]
                    sim = q6b.replay_exit(seq[1:], d_str, o1, sl, tp1, tp2, xc, "conservative", 5.0)
                    fr, hf = q6b.compute_funding_r(rec["id"], d_str, o1, sim["risk"], sim["entry_dt"], sim["fills"], events_map)
                    filled = 1
                    net_r = sim["gross"] - sim["fee"] - fr
                    win = 1 if net_r > 0 else 0
                    hit_tp1 = 1 if sim["hit_tp1"] else 0
                    hit_tp2 = 1 if sim["hit_tp2"] else 0
                    full_sl = 1 if (len(sim["fills"]) == 1 and sim["fills"][0][3] == "sl") else 0
                    hold_h = sim["hold_h"]
                    has_f = 1 if hf else 0
                    known_dt = sim["exit_dt"]
                    mfe_r = max(max(0.0, d * ((b[1] if d > 0 else b[2]) - o1) / sim["risk"]) for bt, b in seq[1:] if bt < known_dt)
                    mae_r = max(max(0.0, d * (o1 - (b[2] if d > 0 else b[1])) / sim["risk"]) for bt, b in seq[1:] if bt < known_dt)

            if known_dt >= CUTOFF:
                continue  # Strict Dec 10 holdout guard

            rows_to_insert.append((
                rec["id"], cohort_name, ver, fam, d_str, "4h", rec["regime"].upper(),
                b5, b24, trans, b_band, v_band, dec_iso, known_dt.isoformat(), rec["utc_day"],
                filled, round(net_r, 6), win, hit_tp1, hit_tp2, full_sl,
                round(hold_h, 2) if hold_h is not None else None,
                round(mfe_r, 4) if mfe_r is not None else None,
                round(mae_r, 4) if mae_r is not None else None,
                has_f, 1,
            ))
        dst.executemany(
            "INSERT INTO historical_observations VALUES (" + ",".join("?" for _ in range(26)) + ")",
            rows_to_insert,
        )
        counts[cohort_name] = len(rows_to_insert)

    insert_cohort("verified_a1_strict", strict, "A1")
    insert_cohort("verified_a1_wider", wider, "A1")
    insert_cohort("modeled_c2", wider, "C2")
    insert_cohort("modeled_c3", wider, "C3")
    dst.commit()
    dst.close()
    return counts


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--scratch", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    res = build_store(a.scratch, a.output)
    print("Built Historical Intelligence V1 store:", res, "size_bytes:", a.output.stat().st_size)
