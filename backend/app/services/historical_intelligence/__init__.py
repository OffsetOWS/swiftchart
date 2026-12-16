"""Offline-first SwiftChart Historical Intelligence V1 package."""

from app.services.historical_intelligence.context import build_market_intelligence
from app.services.historical_intelligence.live_context import extract_live_decision_context
from app.services.historical_intelligence.matcher import (
    ALLOWED_COHORTS,
    FALLBACK_LEVELS,
    RESEARCH_HOLDOUT_UTC,
    HistoricalMatcher,
    HistoricalQuery,
)
from app.services.historical_intelligence.persistence import (
    SIGNAL_CONTEXT_SCHEMA_VERSION,
    compute_decision_context_fingerprint,
    count_causal_24h_canonical_signals,
    ensure_historical_intelligence_schema,
    load_decision_context,
    save_decision_context,
)
from app.services.historical_intelligence.service import (
    HISTORICAL_INTELLIGENCE_VERSION,
    HistoricalIntelligenceService,
)
from app.services.historical_intelligence.stats import PROBABILITY_DISCLAIMER, compute_cohort_summary

__all__ = [
    "ALLOWED_COHORTS",
    "FALLBACK_LEVELS",
    "HISTORICAL_INTELLIGENCE_VERSION",
    "PROBABILITY_DISCLAIMER",
    "RESEARCH_HOLDOUT_UTC",
    "SIGNAL_CONTEXT_SCHEMA_VERSION",
    "HistoricalIntelligenceService",
    "HistoricalMatcher",
    "HistoricalQuery",
    "build_market_intelligence",
    "compute_cohort_summary",
    "compute_decision_context_fingerprint",
    "count_causal_24h_canonical_signals",
    "ensure_historical_intelligence_schema",
    "extract_live_decision_context",
    "load_decision_context",
    "save_decision_context",
]
