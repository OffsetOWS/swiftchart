"""Python-only statistical aggregation with explicit denominators, uncertainty, and sufficiency gates."""

from __future__ import annotations

from datetime import datetime
import math
import statistics
from typing import Any

PROBABILITY_DISCLAIMER = (
    "Historical frequencies describe past comparable observations only and are not calibrated future probabilities."
)


def _wilson_ci95(successes: int, total: int) -> tuple[float, float] | None:
    if total <= 0:
        return None
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return round(max(0.0, center - margin) * 100.0, 1), round(min(1.0, center + margin) * 100.0, 1)


def _block_counts(utc_days: list[str]) -> dict[str, int]:
    unique_days = sorted({d for d in utc_days if d})
    if not unique_days:
        return {"active_days": 0, "calendar_days": 0, "independent_3d_blocks": 0, "independent_6d_blocks": 0}
    d0 = datetime.strptime(unique_days[0], "%Y-%m-%d").date()
    d1 = datetime.strptime(unique_days[-1], "%Y-%m-%d").date()
    # Count non-overlapping 3-day and 6-day UTC buckets that actually contain observations.
    blocks_3d = {(datetime.strptime(d, "%Y-%m-%d").date() - d0).days // 3 for d in unique_days}
    blocks_6d = {(datetime.strptime(d, "%Y-%m-%d").date() - d0).days // 6 for d in unique_days}
    return {
        "active_days": len(unique_days),
        "calendar_days": (d1 - d0).days + 1,
        "independent_3d_blocks": len(blocks_3d),
        "independent_6d_blocks": len(blocks_6d),
    }


def _day_clustered_se(rows: list[dict[str, Any]]) -> float | None:
    """Standard error of mean net_r clustered by UTC decision day (accounts for correlated signals)."""
    by_day: dict[str, list[float]] = {}
    for r in rows:
        by_day.setdefault(str(r["utc_day"]), []).append(float(r["net_r"]))
    if len(by_day) < 2:
        return None
    n = sum(len(v) for v in by_day.values())
    if n <= 0:
        return None
    mu = sum(sum(v) for v in by_day.values()) / n
    g = len(by_day)
    # Cluster-robust variance of the ratio estimator sum(y_i) / n
    sq = sum((sum(val - mu for val in vals)) ** 2 for vals in by_day.values())
    var = (g / (g - 1.0)) * sq / (n * n)
    return round(math.sqrt(max(0.0, var)), 4)


def compute_cohort_summary(
    rows: list[dict[str, Any]],
    *,
    min_filled: int = 25,
    min_independent_blocks: int = 6,
    min_active_days: int = 8,
) -> dict[str, Any]:
    """Compute strictly grounded statistics with explicit denominators and sufficiency gating."""
    total_opps = len(rows)
    filled = [r for r in rows if int(r.get("filled") or 0) == 1]
    n_filled = len(filled)
    days = [str(r["utc_day"]) for r in rows if r.get("utc_day")]
    blocks = _block_counts(days)
    date_range = [min(days), max(days)] if days else None

    funded_count = sum(1 for r in filled if int(r.get("has_funding") or 0) == 1)
    path_count = sum(1 for r in rows if int(r.get("has_price_path") or 0) == 1)
    funding_pct = round(100.0 * funded_count / n_filled, 1) if n_filled else 0.0
    path_pct = round(100.0 * path_count / total_opps, 1) if total_opps else 0.0

    limitations: list[str] = [PROBABILITY_DISCLAIMER]
    if n_filled > 0 and funding_pct < 100.0:
        limitations.append(
            f"Funding coverage is incomplete ({funded_count}/{n_filled} fills, {funding_pct:.1f}%); unmatched fills assume 0R funding."
        )
    if total_opps > 0 and path_pct < 100.0:
        limitations.append(
            f"Price-path coverage is incomplete ({path_count}/{total_opps} opportunities, {path_pct:.1f}%)."
        )

    sufficient = (
        n_filled >= min_filled
        and blocks["independent_3d_blocks"] >= min_independent_blocks
        and blocks["active_days"] >= min_active_days
    )

    base = {
        "status": "SUFFICIENT" if sufficient else "INSUFFICIENT_EVIDENCE",
        "denominators": {
            "total_opportunities": total_opps,
            "filled_trades": n_filled,
            "unfilled_opportunities": total_opps - n_filled,
        },
        "observation_date_range_utc": date_range,
        "exposure_coverage": blocks,
        "coverage": {
            "price_path_count": path_count,
            "price_path_pct": path_pct,
            "funding_matched_count": funded_count,
            "funding_matched_pct": funding_pct,
        },
        "sufficiency_thresholds": {
            "min_filled": min_filled,
            "min_independent_blocks": min_independent_blocks,
            "min_independent_3d_blocks": min_independent_blocks,
            "min_active_days": min_active_days,
        },
        "limitations": limitations,
        "disclaimer": PROBABILITY_DISCLAIMER,
    }

    if not sufficient:
        base["percentages_withheld"] = True
        base["insufficiency_reason"] = (
            f"Matched sample ({n_filled} filled across {blocks['active_days']} active days / "
            f"{blocks['independent_3d_blocks']} 3-day blocks) is below minimum sufficiency thresholds."
        )
        base["metrics"] = None
        return base

    wins = sum(1 for r in filled if int(r.get("win") or 0) == 1)
    tp1_hits = sum(1 for r in filled if int(r.get("hit_tp1") or 0) == 1)
    tp2_hits = sum(1 for r in filled if int(r.get("hit_tp2") or 0) == 1)
    full_sls = sum(1 for r in filled if int(r.get("full_sl") or 0) == 1)

    net_vals = [float(r["net_r"]) for r in filled]
    total_net_r = sum(net_vals)
    mean_net_filled = total_net_r / n_filled
    mean_net_opp = total_net_r / total_opps
    gross_win = sum(v for v in net_vals if v > 0.0)
    gross_loss = abs(sum(v for v in net_vals if v < 0.0))
    pf = round(gross_win / gross_loss, 2) if gross_loss > 1e-12 else None

    hold_vals = [float(r["hold_h"]) for r in filled if r.get("hold_h") is not None]
    mfe_vals = [float(r["mfe_r"]) for r in filled if r.get("mfe_r") is not None]
    mae_vals = [float(r["mae_r"]) for r in filled if r.get("mae_r") is not None]

    win_ci = _wilson_ci95(wins, n_filled)
    se_net = _day_clustered_se(filled)
    ci_net = (
        [round(mean_net_filled - 1.96 * se_net, 3), round(mean_net_filled + 1.96 * se_net, 3)]
        if se_net is not None
        else None
    )

    base["percentages_withheld"] = False
    base["metrics"] = {
        "fill_rate_pct": round(100.0 * n_filled / total_opps, 1),
        "positive_outcome_frequency_pct": round(100.0 * wins / n_filled, 1),
        "positive_outcome_wilson_ci95_pct": list(win_ci) if win_ci else None,
        "tp1_frequency_pct": round(100.0 * tp1_hits / n_filled, 1),
        "tp2_frequency_pct": round(100.0 * tp2_hits / n_filled, 1),
        "full_stop_frequency_pct": round(100.0 * full_sls / n_filled, 1),
        "total_modeled_net_r": round(total_net_r, 2),
        "avg_modeled_net_r_per_filled": round(mean_net_filled, 3),
        "avg_modeled_net_r_per_opportunity": round(mean_net_opp, 3),
        "day_clustered_se_net_r": se_net,
        "mean_net_r_ci95": ci_net,
        "profit_factor": pf,
        "median_holding_hours": round(statistics.median(hold_vals), 1) if hold_vals else None,
        "median_mfe_r": round(statistics.median(mfe_vals), 2) if mfe_vals else None,
        "median_mae_r": round(statistics.median(mae_vals), 2) if mae_vals else None,
    }
    return base
