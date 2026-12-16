"""Deterministic hierarchical historical matching engine with strict temporal & cohort separation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Any

from app.services.historical_intelligence.stats import compute_cohort_summary

# Frozen research holdout boundary — observations at or after this UTC timestamp are NEVER read.
RESEARCH_HOLDOUT_UTC = "2026-12-10T00:00:00+00:00"

# Allowed cohorts — A1 recorded outcomes are strictly separated from C2/C3 modeled research outcomes.
ALLOWED_COHORTS = frozenset({"verified_a1_strict", "verified_a1_wider", "modeled_c2", "modeled_c3"})

# Live A1 strategy tags eligible for explicitly labelled wider A1 fallback (never V3/V4/experimental).
COMPATIBLE_LIVE_A1_TAGS = frozenset({"v1", "v2", "a1"})


def _is_compatible_live_a1_tag(version: str | None) -> bool:
    if not version:
        return False
    norm = str(version).strip().lower()
    if norm in COMPATIBLE_LIVE_A1_TAGS:
        return True
    return norm.startswith(("v1.", "v2.", "a1."))

# Documented hierarchical matching fallback levels (most specific -> broadest).
FALLBACK_LEVELS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (
        1,
        "exact_context",
        (
            "setup_family",
            "direction",
            "timeframe",
            "market_regime",
            "btc_5d_aligned",
            "btc_transition",
            "breadth_band",
            "vol_band",
        ),
    ),
    (
        2,
        "regime_btc_transition_breadth",
        (
            "setup_family",
            "direction",
            "timeframe",
            "market_regime",
            "btc_5d_aligned",
            "btc_transition",
            "breadth_band",
        ),
    ),
    (
        3,
        "regime_btc_5d_alignment",
        (
            "setup_family",
            "direction",
            "timeframe",
            "market_regime",
            "btc_5d_aligned",
        ),
    ),
    (
        4,
        "family_direction_timeframe_regime",
        (
            "setup_family",
            "direction",
            "timeframe",
            "market_regime",
        ),
    ),
    (
        5,
        "family_direction_timeframe",
        (
            "setup_family",
            "direction",
            "timeframe",
        ),
    ),
)


@dataclass(frozen=True)
class HistoricalQuery:
    query_timestamp_utc: str
    direction: str
    timeframe: str
    setup_family: str | None = None
    market_regime: str | None = None
    btc_5d_aligned: int | None = None
    btc_transition: int | None = None
    breadth_band: str | None = None
    vol_band: str | None = None
    strategy_version: str | None = None
    cohort: str = "verified_a1_wider"


class HistoricalMatcher:
    """Indexed SQLite-backed deterministic matcher enforcing temporal causality and cohort isolation."""

    def __init__(
        self,
        store_path: str | Path,
        *,
        min_filled: int = 25,
        min_independent_blocks: int = 6,
        min_active_days: int = 8,
    ):
        self.store_path = Path(store_path)
        self.min_filled = int(min_filled)
        self.min_independent_blocks = int(min_independent_blocks)
        self.min_active_days = int(min_active_days)

    def _effective_cutoff(self, query_timestamp_utc: str) -> str:
        ts = str(query_timestamp_utc or "").strip()
        if not ts:
            raise ValueError("query_timestamp_utc is required to prevent temporal leakage.")
        # Normalize space separator if present
        if " " in ts and "T" not in ts:
            ts = ts.replace(" ", "T", 1)
        if "+" not in ts and not ts.endswith("Z"):
            ts = ts + "+00:00"
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        return min(ts, RESEARCH_HOLDOUT_UTC)

    def _query_rows(
        self,
        conn: sqlite3.Connection,
        cohort: str,
        cutoff_utc: str,
        filters: dict[str, Any],
        strategy_version: str | None,
    ) -> list[dict[str, Any]]:
        clauses = ["cohort = ?", "outcome_known_at < ?", "decision_at < ?"]
        params: list[Any] = [cohort, cutoff_utc, cutoff_utc]
        if strategy_version:
            clauses.append("strategy_version = ?")
            params.append(strategy_version)
        for col, val in filters.items():
            clauses.append(f"{col} = ?")
            params.append(val)
        sql = (
            "SELECT obs_id, cohort, strategy_version, setup_family, direction, timeframe, market_regime, "
            "btc_5d_aligned, btc_transition, breadth_band, vol_band, decision_at, outcome_known_at, utc_day, "
            "filled, net_r, win, hit_tp1, hit_tp2, full_sl, hold_h, mfe_r, mae_r, has_funding, has_price_path "
            f"FROM historical_observations WHERE {' AND '.join(clauses)} ORDER BY decision_at ASC, obs_id ASC"
        )
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def match(self, query: HistoricalQuery) -> dict[str, Any]:
        if query.cohort not in ALLOWED_COHORTS:
            raise ValueError(f"Unsupported cohort '{query.cohort}'; must be one of {sorted(ALLOWED_COHORTS)}.")
        if not self.store_path.is_file():
            return {
                "cohort": query.cohort,
                "outcome_kind": "modeled_research" if query.cohort.startswith("modeled_") else "verified_production",
                "strategy_version_filter": query.strategy_version,
                "matched_level": None,
                "matched_level_name": None,
                "applied_filters": {},
                "fallback_trace": [],
                "summary": compute_cohort_summary(
                    [],
                    min_filled=self.min_filled,
                    min_independent_blocks=self.min_independent_blocks,
                    min_active_days=self.min_active_days,
                ),
            }

        cutoff_utc = self._effective_cutoff(query.query_timestamp_utc)
        q_fields: dict[str, Any] = {
            "setup_family": query.setup_family,
            "direction": query.direction.upper() if query.direction else None,
            "timeframe": query.timeframe.lower() if query.timeframe else None,
            "market_regime": query.market_regime.upper() if query.market_regime else None,
            "btc_5d_aligned": query.btc_5d_aligned,
            "btc_transition": query.btc_transition,
            "breadth_band": query.breadth_band.upper() if query.breadth_band else None,
            "vol_band": query.vol_band.upper() if query.vol_band else None,
        }

        conn = sqlite3.connect(f"file:{self.store_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        requested_non_null = [c for c, v in q_fields.items() if v is not None]
        try:
            requested_ver = str(query.strategy_version).strip() if query.strategy_version else None
            effective_ver = requested_ver
            version_match_mode = "unfiltered_wider_a1" if requested_ver is None else "exact_version"
            version_fallback_note: str | None = None
            if requested_ver:
                exact_exists = conn.execute(
                    "SELECT 1 FROM historical_observations WHERE cohort = ? AND strategy_version = ? LIMIT 1",
                    (query.cohort, requested_ver),
                ).fetchone()
                if exact_exists is None:
                    if query.cohort == "verified_a1_wider" and _is_compatible_live_a1_tag(requested_ver):
                        effective_ver = None
                        version_match_mode = "wider_a1_fallback"
                        version_fallback_note = (
                            f"Live strategy tag '{requested_ver}' maps to the compatible A1 lineage without an exact "
                            f"commit-hash cohort; showing explicitly labelled wider A1 multi-version history for the "
                            f"same strategy family (not an exact version match)."
                        )
                    else:
                        version_match_mode = "exact_version_unmatched"

            fallback_trace: list[dict[str, Any]] = []
            last_result: dict[str, Any] | None = None
            seen_filter_sets: set[tuple[tuple[str, Any], ...]] = set()
            cohort_label = {
                "verified_a1_strict": "strict_versioned_a1",
                "verified_a1_wider": "wider_recorded_a1",
                "modeled_c2": "modeled_research_c2",
                "modeled_c3": "modeled_research_c3",
            }[query.cohort]

            for level_num, level_name, cols in FALLBACK_LEVELS:
                filters = {c: q_fields[c] for c in cols if q_fields.get(c) is not None}
                # Direction and timeframe are mandatory minimum dimensions.
                if "direction" not in filters or "timeframe" not in filters:
                    continue
                sig = tuple(sorted(filters.items()))
                if sig in seen_filter_sets:
                    continue
                seen_filter_sets.add(sig)
                dropped = [c for c in requested_non_null if c not in filters]
                if version_match_mode == "wider_a1_fallback":
                    dropped = [*dropped, "strategy_version"]

                rows = self._query_rows(conn, query.cohort, cutoff_utc, filters, effective_ver)
                summary = compute_cohort_summary(
                    rows,
                    min_filled=self.min_filled,
                    min_independent_blocks=self.min_independent_blocks,
                    min_active_days=self.min_active_days,
                )
                if version_fallback_note:
                    summary["limitations"].append(version_fallback_note)
                if dropped:
                    summary["limitations"].append(
                        f"Relaxed to level {level_num} ({level_name}); dropped contextual conditions: {', '.join(dropped)}."
                    )
                fallback_trace.append(
                    {
                        "level": level_num,
                        "name": level_name,
                        "filters": filters,
                        "dropped_conditions": dropped,
                        "filled": summary["denominators"]["filled_trades"],
                        "blocks_3d": summary["exposure_coverage"]["independent_3d_blocks"],
                        "status": summary["status"],
                    }
                )
                result = {
                    "cohort": query.cohort,
                    "cohort_label": cohort_label,
                    "outcome_kind": (
                        "modeled_research" if query.cohort.startswith("modeled_") else "verified_production"
                    ),
                    "requested_strategy_version": requested_ver,
                    "strategy_version_filter": effective_ver,
                    "version_match_mode": version_match_mode,
                    "effective_cutoff_utc": cutoff_utc,
                    "matched_level": level_num,
                    "matched_level_name": level_name,
                    "applied_filters": filters,
                    "dropped_conditions": dropped,
                    "fallback_trace": fallback_trace,
                    "summary": summary,
                }
                last_result = result
                if summary["status"] == "SUFFICIENT":
                    return result

            if last_result is not None:
                return last_result
            return {
                "cohort": query.cohort,
                "outcome_kind": "modeled_research" if query.cohort.startswith("modeled_") else "verified_production",
                "strategy_version_filter": query.strategy_version,
                "effective_cutoff_utc": cutoff_utc,
                "matched_level": None,
                "matched_level_name": None,
                "applied_filters": {},
                "fallback_trace": fallback_trace,
                "summary": compute_cohort_summary(
                    [],
                    min_filled=self.min_filled,
                    min_independent_blocks=self.min_independent_blocks,
                    min_active_days=self.min_active_days,
                ),
            }
        finally:
            conn.close()
