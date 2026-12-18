"""Phase 3B: Quantitative Decision Validation across all eligible pre-Dec-10 signals.

Evaluates 5 frozen strategies on the identical QR-08 pre-Dec-10 opportunity set (N=2,394):
  A. Original SwiftChart (A1)
  B. A1 + Frozen Swift AI Deterministic Decision Rules
  C. C2 Delayed Entry + 3R Target
  D. C2 + BTC 5-Day Alignment
  E. C2 + Frozen Swift AI Deterministic Decision Rules

Strict invariants:
- ZERO external API / LLM calls.
- ZERO parameter optimization or threshold changes (uses exact frozen `swift_ai` rules).
- Preserves the December 10, 2026 holdout (`2026-12-10T00:00:00+00:00`) untouched.
- Includes unfilled and rejected opportunities in denominators & equity curves.
- Reuses verified QR-06B, QR-08, HistoricalIntelligenceService, and Swift AI modules.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import sqlite3
import sys
from typing import Any

QR_SCRATCH = Path("/Users/doflam/.gemini/antigravity/brain/7c0f4795-319e-4b50-ba2b-49d72a6d4e23/scratch")
HI_STORE = QR_SCRATCH / "historical_intelligence_v1.sqlite"
CUTOFF_UTC = "2026-12-10T00:00:00+00:00"

if str(QR_SCRATCH) not in sys.path:
    sys.path.insert(0, str(QR_SCRATCH))

import qr06_phases2_4 as q6
import qr06b_factorial as q6b
import qr08_regime as q8

from swift_ai._backend_bridge import ensure_backend_importable

ensure_backend_importable()

from app.services.historical_intelligence.service import HistoricalIntelligenceService
from swift_ai.config import SwiftAISettings
from swift_ai.evidence import build_evidence_packet
from swift_ai.providers import MockDecisionProvider
from swift_ai.schemas import SignalInput
from swift_ai.validator import validate_interpretation


def _eval_a1_c2_outcomes(setups: list[dict], events_map: dict, *, slip_mode: str = "base") -> dict[str, list[dict]]:
    """Compute conservative A1 and C2 outcomes under base / moderate / high slippage."""
    if slip_mode == "base":
        e_slip, x_slip, s_slip = 0.0, 0.0, 0.0
    elif slip_mode == "stress_mod":
        e_slip, x_slip, s_slip = 5.0, 5.0, 10.0
    else:  # stress_hi (matches QR-06B/QR-08 stress test)
        e_slip, x_slip, s_slip = 10.0, 10.0, 25.0

    out: dict[str, list[dict]] = {"A1": [], "C2": []}
    for rec in setups:
        d_str = rec["direction"]
        d = 1.0 if d_str == "LONG" else -1.0
        lo, hi, mid, sl, tp1, tp2 = rec["geom"]
        seq = rec["seq"]

        # A1: entry midpoint within first 6 bars, TP1/TP2 exit
        idx_a = next((i for i in range(min(6, len(seq))) if seq[i][1][2] <= mid <= seq[i][1][1]), None)
        if idx_a is None:
            out["A1"].append({"filled": False, "net_r": 0.0, "has_funding": False, "exit_dt": None})
        else:
            sim = q6b.replay_exit(seq[idx_a:], d_str, mid, sl, tp1, tp2, "1", "conservative", 5.0, e_slip, x_slip, s_slip)
            if sim is None:
                out["A1"].append({"filled": False, "net_r": 0.0, "has_funding": False, "exit_dt": None})
            else:
                fr, hf = q6b.compute_funding_r(rec["id"], d_str, mid, sim["risk"], sim["entry_dt"], sim["fills"], events_map)
                out["A1"].append(
                    {"filled": True, "net_r": sim["gross"] - sim["fee"] - sim["slip"] - fr, "has_funding": hf, "exit_dt": sim["exit_dt"]}
                )

        # C2: bar-0 survives SL, enter at bar-1 open, 100% exit at 3.0R
        adv0 = seq[0][1][2] if d > 0 else seq[0][1][1]
        if len(seq) < 2 or d * (adv0 - sl) <= 0 or d * (seq[1][1][0] - sl) <= 0:
            out["C2"].append({"filled": False, "net_r": 0.0, "has_funding": False, "exit_dt": None})
        else:
            o1 = seq[1][1][0]
            sim = q6b.replay_exit(seq[1:], d_str, o1, sl, tp1, tp2, "2", "conservative", 5.0, e_slip, x_slip, s_slip)
            if sim is None:
                out["C2"].append({"filled": False, "net_r": 0.0, "has_funding": False, "exit_dt": None})
            else:
                fr, hf = q6b.compute_funding_r(rec["id"], d_str, o1, sim["risk"], sim["entry_dt"], sim["fills"], events_map)
                out["C2"].append(
                    {"filled": True, "net_r": sim["gross"] - sim["fee"] - sim["slip"] - fr, "has_funding": hf, "exit_dt": sim["exit_dt"]}
                )
    return out


async def _run_frozen_swift_ai_rules(setups: list[dict], meta: dict[int, tuple[str, str]]) -> list[dict]:
    """Run the EXACT frozen Swift AI deterministic rules (MockDecisionProvider + validator) point-in-time."""
    settings = SwiftAISettings(
        swift_ai_enabled=True,
        swift_ai_provider="mock",
        historical_intelligence_store_path=str(HI_STORE),
        historical_intelligence_min_filled=25,
        historical_intelligence_min_independent_blocks=6,
        historical_intelligence_min_active_days=8,
    )
    hi_service = HistoricalIntelligenceService(
        enabled=True,
        store_path=str(HI_STORE),
        min_filled=settings.historical_intelligence_min_filled,
        min_independent_blocks=settings.historical_intelligence_min_independent_blocks,
        min_active_days=settings.historical_intelligence_min_active_days,
    )
    provider = MockDecisionProvider()

    decisions: list[dict] = []
    for rec in setups:
        lo, hi, mid, sl, tp1, tp2 = rec["geom"]
        fam, _ver = meta.get(rec["id"], ("trend_continuation", "v1"))
        sgn = 1.0 if rec["direction"] == "LONG" else -1.0
        # Recover raw BTC returns from signed alignment fields in QR-08
        btc_5d_raw = (sgn * rec["btc_5d_a"]) if rec["btc_5d_a"] is not None else None
        btc_24h_raw = (sgn * rec["btc_24h_a"]) if rec["btc_24h_a"] is not None else None

        sig = SignalInput(
            signal_id=f"qr08-{rec['id']}",
            opportunity_key=f"qr08:{rec['id']}",
            symbol=rec["symbol"],
            timeframe="4h",
            exchange="hyperliquid",
            direction=rec["direction"],
            setup_family=fam,
            market_regime=str(rec["regime"] or "UNKNOWN").upper(),
            strategy_version="v1",
            confidence_score=float(rec["score"] if rec["score"] is not None else 75.0),
            entry_status="READY",
            strategy_decision="TRADE",
            entry_zone_low=lo,
            entry_zone_high=hi,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2 if tp2 is not None else tp1,
            decision_at=rec["dec_dt"].isoformat(),
            btc_5d_return=btc_5d_raw,
            btc_24h_return=btc_24h_raw,
            atr_percentile=rec["vol_pct_pit"],
            same_direction_24h_signals=int(rec["breadth_24h"]),
        )
        evidence = build_evidence_packet(sig, settings=settings, historical_service=hi_service)
        if not evidence.geometry_valid or evidence.historical_status != "SUFFICIENT" or evidence.evidence_quality == "INSUFFICIENT":
            decisions.append({"action": "ABSTAIN", "size_multiplier": 0.0, "fail_reason": "insufficient_evidence"})
            continue
        interp = await provider.interpret(evidence)
        action, mult, _rat, _warn, _reass, _dl, _vf, fail_reason = validate_interpretation(sig, evidence, interp)
        decisions.append({"action": action, "size_multiplier": mult, "fail_reason": fail_reason})
    return decisions


def _metrics_for_strategy(
    setups: list[dict],
    base_outcomes: list[dict],
    weights: list[float],
    actions: list[str] | None = None,
) -> dict[str, Any]:
    """Compute comprehensive portfolio metrics including drawdown, recovery, streaks, and exposure-adjusted R."""
    n_opps = len(setups)
    equity = 0.0
    peak = 0.0
    peak_dt = setups[0]["dec_dt"] if setups else None
    max_dd = 0.0
    dd_start_dt = None
    dd_trough_dt = None
    in_dd = False
    cur_dd_start = None
    max_recovery_days = 0.0
    unrecovered_at_end = False

    cur_loss_streak = 0
    longest_loss_streak = 0

    filled_count = 0
    wins = 0
    losses = 0
    gross_win = 0.0
    gross_loss = 0.0
    total_r = 0.0
    risk_units_deployed = 0.0
    funded_filled = 0

    for rec, out, w in zip(setups, base_outcomes, weights):
        r = (w * out["net_r"]) if (w > 0 and out["filled"]) else 0.0
        total_r += r
        if w > 0 and out["filled"]:
            filled_count += 1
            risk_units_deployed += w
            if out["has_funding"]:
                funded_filled += 1
            if r > 0:
                wins += 1
                gross_win += r
                cur_loss_streak = 0
            elif r < 0:
                losses += 1
                gross_loss += abs(r)
                cur_loss_streak += 1
                if cur_loss_streak > longest_loss_streak:
                    longest_loss_streak = cur_loss_streak

        equity += r
        dt = rec["dec_dt"]
        if equity >= peak - 1e-12:
            if in_dd and cur_dd_start is not None:
                rec_days = (dt - cur_dd_start).total_seconds() / 86400.0
                if rec_days > max_recovery_days:
                    max_recovery_days = rec_days
            peak = equity
            peak_dt = dt
            in_dd = False
            cur_dd_start = None
        else:
            if not in_dd:
                in_dd = True
                cur_dd_start = peak_dt or dt
            dd = peak - equity
            if dd > max_dd:
                max_dd = dd
                dd_start_dt = cur_dd_start
                dd_trough_dt = dt

    if in_dd and cur_dd_start is not None and setups:
        unrecovered_at_end = True
        ongoing_days = (setups[-1]["dec_dt"] - cur_dd_start).total_seconds() / 86400.0
        if ongoing_days > max_recovery_days:
            max_recovery_days = ongoing_days

    decided = wins + losses
    win_rate = round(100.0 * wins / decided, 2) if decided else 0.0
    pf = round(gross_win / gross_loss, 3) if gross_loss > 1e-12 else None
    exp_filled = round(total_r / filled_count, 4) if filled_count else 0.0
    exp_opp = round(total_r / n_opps, 4) if n_opps else 0.0
    r_per_risk_unit = round(total_r / risk_units_deployed, 4) if risk_units_deployed > 0 else 0.0

    action_counts = defaultdict(int)
    if actions:
        for a in actions:
            action_counts[a] += 1

    return {
        "n_opps": n_opps,
        "filled_trades": filled_count,
        "risk_units_deployed": round(risk_units_deployed, 2),
        "funding_coverage_pct": round(100.0 * funded_filled / filled_count, 1) if filled_count else 0.0,
        "net_r": round(total_r, 3),
        "win_rate_pct": win_rate,
        "expectancy_per_filled_r": exp_filled,
        "expectancy_per_opp_r": exp_opp,
        "r_per_risk_unit": r_per_risk_unit,
        "profit_factor": pf,
        "max_drawdown_r": round(max_dd, 3),
        "calmar_r_ratio": round(total_r / max_dd, 3) if max_dd > 1e-9 else None,
        "max_recovery_days": round(max_recovery_days, 1),
        "unrecovered_at_end": unrecovered_at_end,
        "longest_losing_streak": longest_loss_streak,
        "action_counts": dict(action_counts) if actions else {"ENTER": n_opps},
    }


def _skipped_counterfactuals(base_outcomes: list[dict], weights: list[float]) -> dict[str, Any]:
    mw_n = mw_r = al_n = al_r = unf_n = 0
    for out, w in zip(base_outcomes, weights):
        if w > 0:
            continue
        if not out["filled"]:
            unf_n += 1
        elif out["net_r"] > 0:
            mw_n += 1
            mw_r += out["net_r"]
        elif out["net_r"] < 0:
            al_n += 1
            al_r += out["net_r"]
    return {
        "winners_missed": {"count": mw_n, "net_r": round(mw_r, 3)},
        "losses_avoided": {"count": al_n, "net_r": round(al_r, 3)},
        "unfilled_skipped": unf_n,
        "net_filter_edge_r": round(-al_r - mw_r, 3),
    }


def _block_bootstrap_ci(
    setups: list[dict],
    r_series: list[float],
    ref_series: list[float] | None = None,
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Non-overlapping 3-day UTC block bootstrap (1,000 resamples) for Net R and paired delta."""
    if not setups:
        return {}
    d0 = datetime.strptime(setups[0]["utc_day"], "%Y-%m-%d").date()
    blocks: dict[int, list[int]] = defaultdict(list)
    for idx, rec in enumerate(setups):
        b = (datetime.strptime(rec["utc_day"], "%Y-%m-%d").date() - d0).days // 3
        blocks[b].append(idx)
    block_list = list(blocks.values())
    m = len(block_list)

    rng = random.Random(seed)
    boot_totals: list[float] = []
    boot_deltas: list[float] = []
    for _ in range(n_boot):
        tot = 0.0
        dtot = 0.0
        for _ in range(m):
            idxs = block_list[rng.randrange(m)]
            for i in idxs:
                tot += r_series[i]
                if ref_series is not None:
                    dtot += r_series[i] - ref_series[i]
        boot_totals.append(tot)
        if ref_series is not None:
            boot_deltas.append(dtot)

    boot_totals.sort()
    lo_i, hi_i = int(0.025 * n_boot), int(0.975 * n_boot)
    res: dict[str, Any] = {
        "n_blocks_3d": m,
        "net_r_ci95": [round(boot_totals[lo_i], 2), round(boot_totals[hi_i], 2)],
        "p_positive": round(sum(1 for v in boot_totals if v > 0) / n_boot, 4),
    }
    if ref_series is not None:
        boot_deltas.sort()
        res["delta_vs_ref_ci95"] = [round(boot_deltas[lo_i], 2), round(boot_deltas[hi_i], 2)]
        res["p_beats_ref"] = round(sum(1 for v in boot_deltas if v > 0) / n_boot, 4)
    return res


def _random_selection_benchmark(
    base_outcomes: list[dict],
    target_weights: list[float],
    actual_net_r: float,
    *,
    n_draws: int = 500,
    seed: int = 123,
) -> dict[str, Any]:
    """Compare strategy Net R against randomly permuting the exact same weight vector across the same base pool."""
    rng = random.Random(seed)
    pool_w = list(target_weights)
    draws: list[float] = []
    for _ in range(n_draws):
        rng.shuffle(pool_w)
        draws.append(sum((w * out["net_r"]) if (w > 0 and out["filled"]) else 0.0 for out, w in zip(base_outcomes, pool_w)))
    draws.sort()
    mean_rand = sum(draws) / len(draws)
    p_val = sum(1 for v in draws if v >= actual_net_r) / len(draws)
    return {
        "random_mean_net_r": round(mean_rand, 3),
        "random_ci95": [round(draws[int(0.025 * n_draws)], 2), round(draws[int(0.975 * n_draws)], 2)],
        "empirical_p_value": round(p_val, 4),
        "excess_over_random_r": round(actual_net_r - mean_rand, 3),
    }


def _breakdown(setups: list[dict], base_outcomes: list[dict], weights: list[float], key_fn) -> dict[str, Any]:
    buckets: dict[str, list[int]] = defaultdict(list)
    for i, rec in enumerate(setups):
        buckets[key_fn(rec)].append(i)
    out = {}
    for k in sorted(buckets):
        idxs = buckets[k]
        s_sub = [setups[i] for i in idxs]
        o_sub = [base_outcomes[i] for i in idxs]
        w_sub = [weights[i] for i in idxs]
        m = _metrics_for_strategy(s_sub, o_sub, w_sub)
        out[k] = {
            "opps": m["n_opps"],
            "filled": m["filled_trades"],
            "net_r": m["net_r"],
            "exp_opp": m["expectancy_per_opp_r"],
            "wr": m["win_rate_pct"],
            "pf": m["profit_factor"],
        }
    return out


async def main() -> None:
    bars = q6.load_candles_4h()
    events_map = q6b.load_funding_events()
    btc_tab = q8.build_btc_table(bars)
    vol_pct = q8.build_sym_vol_pct(bars)

    conn_qr = sqlite3.connect(f"file:{q8.QR02_DB}?mode=ro", uri=True)
    conn_qr.row_factory = sqlite3.Row
    _strict, wider = q8.load_setups(bars, btc_tab, vol_pct, conn_qr)
    meta = {
        int(r["source_id"]): (
            r["setup_family"] or "trend_continuation",
            (r["strategy_version"] or "v1").split("@")[0][:12],
        )
        for r in conn_qr.execute("SELECT source_id, setup_family, strategy_version FROM crypto_ideas WHERE decision_at < '2026-12-10'")
    }
    conn_qr.close()

    # Leakage / Holdout audit assertions
    max_dec = max(r["dec_dt"] for r in wider)
    assert max_dec < q8.CUTOFF, f"Holdout violation: {max_dec}"

    # Precompute base & slippage-stressed outcomes on identical opportunity set (N=2,394)
    out_base = _eval_a1_c2_outcomes(wider, events_map, slip_mode="base")
    out_mod = _eval_a1_c2_outcomes(wider, events_map, slip_mode="stress_mod")
    out_hi = _eval_a1_c2_outcomes(wider, events_map, slip_mode="stress_hi")

    # Verify zero post-Dec-10 exit_dt leakage in HI store
    hi_con = sqlite3.connect(f"file:{HI_STORE}?mode=ro", uri=True)
    hi_max_known = hi_con.execute("SELECT MAX(outcome_known_at) FROM historical_observations").fetchone()[0]
    hi_con.close()
    assert hi_max_known < CUTOFF_UTC, f"HI store holdout violation: {hi_max_known}"

    # Run frozen Swift AI deterministic decision rules point-in-time across all 2,394 setups
    ai_decs = await _run_frozen_swift_ai_rules(wider, meta)
    ai_weights = [d["size_multiplier"] for d in ai_decs]
    ai_actions = [d["action"] for d in ai_decs]
    btc_weights = [1.0 if (r["btc_5d_a"] is not None and r["btc_5d_a"] > 0) else 0.0 for r in wider]
    ones = [1.0] * len(wider)

    strategies = {
        "A_Original_SwiftChart": ("A1", ones, None),
        "B_A1_Deterministic_Rules": ("A1", ai_weights, ai_actions),
        "C_C2_Delayed_3R": ("C2", ones, None),
        "D_C2_BTC_5d_Aligned": ("C2", btc_weights, ["ENTER" if w > 0 else "REJECT" for w in btc_weights]),
        "E_C2_Deterministic_Rules": ("C2", ai_weights, ai_actions),
    }

    series_base: dict[str, list[float]] = {}
    for name, (base_k, weights, _acts) in strategies.items():
        series_base[name] = [
            (w * o["net_r"]) if (w > 0 and o["filled"]) else 0.0
            for o, w in zip(out_base[base_k], weights)
        ]

    report: dict[str, Any] = {
        "holdout_audit": {
            "holdout_cutoff_utc": CUTOFF_UTC,
            "opportunity_set_size": len(wider),
            "first_decision_utc": wider[0]["dec_dt"].isoformat(),
            "last_decision_utc": max_dec.isoformat(),
            "hi_store_max_outcome_known_utc": hi_max_known,
            "btc_5d_missing_count": sum(1 for r in wider if r["btc_5d_a"] is None),
            "cold_start_abstain_count": sum(1 for d in ai_decs if d["action"] == "ABSTAIN"),
        },
        "strategies": {},
    }

    non_nov_idx = [i for i, r in enumerate(wider) if r["utc_day"][:7] != "2026-11"]

    for name, (base_k, weights, acts) in strategies.items():
        m_base = _metrics_for_strategy(wider, out_base[base_k], weights, acts)
        m_mod = _metrics_for_strategy(wider, out_mod[base_k], weights, acts)
        m_hi = _metrics_for_strategy(wider, out_hi[base_k], weights, acts)

        # Excluding dominant November period
        s_ex_nov = [wider[i] for i in non_nov_idx]
        o_ex_nov = [out_base[base_k][i] for i in non_nov_idx]
        w_ex_nov = [weights[i] for i in non_nov_idx]
        m_ex_nov = _metrics_for_strategy(s_ex_nov, o_ex_nov, w_ex_nov)

        ref_name = "A_Original_SwiftChart" if base_k == "A1" else "C_C2_Delayed_3R"
        ref_series = series_base[ref_name] if name != ref_name else None
        boot = _block_bootstrap_ci(wider, series_base[name], ref_series)

        rand_bench = (
            _random_selection_benchmark(out_base[base_k], weights, m_base["net_r"])
            if name not in {"A_Original_SwiftChart", "C_C2_Delayed_3R"}
            else None
        )
        cf = _skipped_counterfactuals(out_base[base_k], weights) if name not in {"A_Original_SwiftChart", "C_C2_Delayed_3R"} else None

        report["strategies"][name] = {
            "base_5bps": m_base,
            "slippage_sensitivity": {
                "base_5bps_net_r": m_base["net_r"],
                "mod_5_5_10bps_net_r": m_mod["net_r"],
                "hi_10_10_25bps_net_r": m_hi["net_r"],
            },
            "excl_november": {
                "n_opps": m_ex_nov["n_opps"],
                "filled": m_ex_nov["filled_trades"],
                "net_r": m_ex_nov["net_r"],
                "exp_opp": m_ex_nov["expectancy_per_opp_r"],
                "max_dd_r": m_ex_nov["max_drawdown_r"],
                "pf": m_ex_nov["profit_factor"],
            },
            "long_vs_short": _breakdown(wider, out_base[base_k], weights, lambda r: r["direction"]),
            "monthly": _breakdown(wider, out_base[base_k], weights, lambda r: r["utc_day"][:7]),
            "regime": _breakdown(wider, out_base[base_k], weights, lambda r: str(r["regime"] or "UNKNOWN").upper()),
            "counterfactuals_vs_base": cf,
            "random_selection_benchmark": rand_bench,
            "block_bootstrap_3d_ci95": boot,
        }

    # Add paired bootstrap D vs A and E vs A as well
    report["paired_deltas_vs_A"] = {
        k: _block_bootstrap_ci(wider, series_base[k], series_base["A_Original_SwiftChart"])
        for k in ("B_A1_Deterministic_Rules", "C_C2_Delayed_3R", "D_C2_BTC_5d_Aligned", "E_C2_Deterministic_Rules")
    }

    out_path = Path("/tmp/phase3b_quant_validation_report.json")
    out_path.write_text(json.dumps(report, indent=2))
    print(f"Wrote full Phase 3B report to {out_path}")
    print(json.dumps(report["holdout_audit"], indent=2))
    for k, v in report["strategies"].items():
        b = v["base_5bps"]
        sl = v["slippage_sensitivity"]
        ex = v["excl_november"]
        bt = v["block_bootstrap_3d_ci95"]
        rb = v["random_selection_benchmark"]
        print(
            f"\n--- {k} ---\n"
            f"  Base: net_r={b['net_r']} filled={b['filled_trades']} risk_u={b['risk_units_deployed']} "
            f"WR={b['win_rate_pct']}% exp/fill={b['expectancy_per_filled_r']} exp/opp={b['expectancy_per_opp_r']} "
            f"R/unit={b['r_per_risk_unit']} PF={b['profit_factor']} DD={b['max_drawdown_r']} "
            f"rec_d={b['max_recovery_days']} unrec={b['unrecovered_at_end']} streak={b['longest_losing_streak']} "
            f"fund={b['funding_coverage_pct']}%\n"
            f"  Slip: base={sl['base_5bps_net_r']} mod={sl['mod_5_5_10bps_net_r']} hi={sl['hi_10_10_25bps_net_r']}\n"
            f"  ExNov: net_r={ex['net_r']} filled={ex['filled']} PF={ex['pf']} DD={ex['max_dd_r']}\n"
            f"  Boot3d: {bt}\n"
            f"  Rand: {rb}\n"
            f"  CF: {v['counterfactuals_vs_base']}\n"
            f"  Actions: {b['action_counts']}"
        )


if __name__ == "__main__":
    asyncio.run(main())
