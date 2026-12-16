"""Offline-first Historical Intelligence V1 service facade (feature-flag gated, default disabled)."""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from typing import Any

from app.services.historical_intelligence.context import build_market_intelligence
from app.services.historical_intelligence.matcher import HistoricalMatcher, HistoricalQuery

HISTORICAL_INTELLIGENCE_VERSION = "qr09b-v1"


class HistoricalIntelligenceService:
    """Retrieves decision-time market context and verified comparable historical statistics."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        store_path: str | Path = "",
        min_filled: int = 25,
        min_independent_blocks: int = 6,
        min_active_days: int = 8,
    ):
        self.enabled = bool(enabled)
        self.store_path = Path(store_path) if store_path else None
        self.matcher = (
            HistoricalMatcher(
                self.store_path,
                min_filled=min_filled,
                min_independent_blocks=min_independent_blocks,
                min_active_days=min_active_days,
            )
            if self.store_path
            else None
        )

    def store_version_token(self) -> str:
        """Lightweight cache-busting token for the precomputed historical store."""
        if not self.store_path or not self.store_path.is_file():
            return "unconfigured"
        st = self.store_path.stat()
        raw = f"{HISTORICAL_INTELLIGENCE_VERSION}:{self.store_path.name}:{st.st_size}:{int(st.st_mtime)}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

    def context_fingerprint(self, hist_ctx: dict[str, Any] | None) -> str:
        """Deterministic fingerprint distinguishing materially different market contexts & evidence."""
        if not isinstance(hist_ctx, dict):
            return ""
        rec = hist_ctx.get("recorded_production_a1") or {}
        summary = rec.get("summary") or {}
        payload = {
            "v": hist_ctx.get("version"),
            "store": self.store_version_token(),
            "mc": hist_ctx.get("market_intelligence"),
            "cohort": rec.get("cohort"),
            "level": rec.get("matched_level"),
            "status": summary.get("status"),
            "den": summary.get("denominators"),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]

    def evaluate_signal(
        self,
        *,
        direction: str,
        timeframe: str,
        setup_family: str | None = None,
        market_regime: str | None = None,
        query_timestamp_utc: str | None = None,
        strategy_version: str | None = None,
        btc_5d_return: float | None = None,
        btc_24h_return: float | None = None,
        atr_percentile: float | None = None,
        same_direction_24h_signals: int | None = None,
        same_direction_open_exposure: int | None = None,
        btc_correlation_30bar: float | None = None,
        include_modeled_research: bool = False,
        strict_cohort: bool = False,
    ) -> dict[str, Any] | None:
        """Return sanitized historical_performance_context, or None when feature flag is disabled."""
        if not self.enabled:
            return None

        ts = query_timestamp_utc or datetime.now(UTC).isoformat()
        market_ctx = build_market_intelligence(
            direction=direction,
            btc_5d_return=btc_5d_return,
            btc_24h_return=btc_24h_return,
            atr_percentile=atr_percentile,
            same_direction_24h_signals=same_direction_24h_signals,
            same_direction_open_exposure=same_direction_open_exposure,
            btc_correlation_30bar=btc_correlation_30bar,
        )

        btc_5d_flag = (
            1 if market_ctx["btc_5d_alignment"] == "ALIGNED"
            else (0 if market_ctx["btc_5d_alignment"] == "OPPOSED" else None)
        )
        trans_flag = (
            1 if market_ctx["trend_transition_status"] == "TRANSITION"
            else (0 if market_ctx["trend_transition_status"] == "ALIGNED_TREND" else None)
        )
        breadth_band = market_ctx["market_breadth_band"] if market_ctx["market_breadth_band"] != "UNKNOWN" else None
        vol_band = market_ctx["volatility_context"] if market_ctx["volatility_context"] != "UNKNOWN" else None

        primary_cohort = "verified_a1_strict" if strict_cohort else "verified_a1_wider"
        if self.matcher is None:
            recorded_match = {
                "cohort": primary_cohort,
                "outcome_kind": "verified_production",
                "matched_level": None,
                "matched_level_name": None,
                "applied_filters": {},
                "fallback_trace": [],
                "summary": {
                    "status": "INSUFFICIENT_EVIDENCE",
                    "percentages_withheld": True,
                    "insufficiency_reason": "Historical intelligence store path is not configured.",
                    "denominators": {"total_opportunities": 0, "filled_trades": 0, "unfilled_opportunities": 0},
                    "metrics": None,
                },
            }
            modeled_matches: dict[str, Any] = {}
        else:
            recorded_match = self.matcher.match(
                HistoricalQuery(
                    query_timestamp_utc=ts,
                    direction=market_ctx["direction"],
                    timeframe=timeframe,
                    setup_family=setup_family,
                    market_regime=market_regime,
                    btc_5d_aligned=btc_5d_flag,
                    btc_transition=trans_flag,
                    breadth_band=breadth_band,
                    vol_band=vol_band,
                    strategy_version=strategy_version,
                    cohort=primary_cohort,
                )
            )
            modeled_matches = {}
            if include_modeled_research:
                # Strictly separated from A1 recorded outcomes; never pooled.
                for m_cohort in ("modeled_c2", "modeled_c3"):
                    modeled_matches[m_cohort] = self.matcher.match(
                        HistoricalQuery(
                            query_timestamp_utc=ts,
                            direction=market_ctx["direction"],
                            timeframe=timeframe,
                            setup_family=setup_family,
                            market_regime=market_regime,
                            btc_5d_aligned=btc_5d_flag,
                            btc_transition=trans_flag,
                            breadth_band=breadth_band,
                            vol_band=vol_band,
                            strategy_version=strategy_version,
                            cohort=m_cohort,
                        )
                    )

        out: dict[str, Any] = {
            "version": HISTORICAL_INTELLIGENCE_VERSION,
            "store_version": self.store_version_token(),
            "query_timestamp_utc": ts,
            "market_intelligence": market_ctx,
            "recorded_production_a1": recorded_match,
        }
        # Keep modeled C2/C3 outcomes internal and strictly omitted unless explicitly requested for research.
        if include_modeled_research:
            out["modeled_research_separate"] = modeled_matches
        return out
