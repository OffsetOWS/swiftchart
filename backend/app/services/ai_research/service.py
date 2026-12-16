"""Shared AI Research Engine orchestrator for SwiftChart Crypto Scan and Sentinel.

Key invariants:
- Quantitative strategy is the sole authority; LLM runs ONLY for confirmed READY signals.
- Asynchronous, non-blocking execution: scanning and signal delivery NEVER wait on the LLM.
- Singleflight deduplication + shared SQLite cache by (signal_id, material_fingerprint).
- Rate limiting, daily request budget, no automatic paid fallback, deterministic fallback.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import logging
import time
from typing import Any

from app.config import Settings, get_settings
from app.services.ai_research.fallback import build_deterministic_research
from app.services.ai_research.gate import (
    build_verified_evidence_bundle,
    canonical_signal_id,
    dump_idea,
    is_eligible_for_ai_research,
    quantitative_snapshot,
    signal_material_fingerprint,
)
from app.services.ai_research.knowledge import get_knowledge_base_version, retrieve_research_context
from app.services.ai_research.openrouter import OpenRouterClient, OpenRouterError
from app.services.ai_research.schemas import AIResearchEnvelope, ResearchSource, TokenUsage
from app.services.ai_research.store import AIResearchStore
from app.services.ai_research.validator import validate_llm_research
from app.services.historical_intelligence import HistoricalIntelligenceService

logger = logging.getLogger(__name__)


class AIResearchService:
    """Reusable research engine shared by SwiftChart Crypto Scan and Sentinel."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        store: AIResearchStore | None = None,
        client: OpenRouterClient | None = None,
    ):
        self.settings = settings or get_settings()
        self.store = store or AIResearchStore()
        self.client = client or OpenRouterClient(settings=self.settings)
        self.historical_intelligence = HistoricalIntelligenceService(
            enabled=bool(getattr(self.settings, "historical_intelligence_enabled", False)),
            store_path=str(getattr(self.settings, "historical_intelligence_store_path", "") or ""),
            min_filled=int(getattr(self.settings, "historical_intelligence_min_filled", 25)),
            min_independent_blocks=int(getattr(self.settings, "historical_intelligence_min_independent_blocks", 6)),
            min_active_days=int(getattr(self.settings, "historical_intelligence_min_active_days", 8)),
        )
        self._inflight: dict[tuple[str, str], asyncio.Task] = {}

    def _now_iso(self) -> str:
        return datetime.now(UTC).isoformat()

    def _fallback_envelope(
        self,
        *,
        signal_id: str,
        source: ResearchSource,
        fingerprint: str,
        evidence_bundle: dict[str, Any],
        status: str = "fallback",
        fallback_reason: str | None = None,
        cached: bool = False,
    ) -> AIResearchEnvelope:
        snap = evidence_bundle["quantitative_trade"]
        report = build_deterministic_research(evidence_bundle)
        return AIResearchEnvelope(
            knowledge_base_version=get_knowledge_base_version(),
            source=source,
            signal_id=signal_id,
            symbol=snap["symbol"],
            timeframe=snap["timeframe"],
            direction=snap["direction"],
            fingerprint=fingerprint,
            status=status,  # type: ignore[arg-type]
            provider="deterministic_fallback",
            model=None,
            generated_at=self._now_iso(),
            is_ai_generated=False,
            cached=cached,
            token_usage=TokenUsage(),
            fallback_reason=fallback_reason,
            quantitative_snapshot=snap,
            historical_performance_context=evidence_bundle.get("historical_performance_context"),
            report=report,
        )

    def _evaluate_historical_context(
        self,
        data: dict[str, Any],
        *,
        source: ResearchSource,
        analysis_context: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Non-blocking, failure-isolated historical intelligence lookup (strictly production A1 only)."""
        if not self.historical_intelligence.enabled or source != "scan":
            return None
        try:
            ctx_in = analysis_context or {}
            return self.historical_intelligence.evaluate_signal(
                direction=str(data.get("direction") or ""),
                timeframe=str(ctx_in.get("timeframe") or data.get("timeframe") or "4h"),
                setup_family=ctx_in.get("setup_family") or data.get("setup_family"),
                market_regime=ctx_in.get("market_regime") or data.get("market_regime"),
                query_timestamp_utc=str(ctx_in.get("decision_at") or data.get("decision_at") or data.get("created_at") or self._now_iso()),
                strategy_version=ctx_in.get("strategy_version"),
                btc_5d_return=ctx_in.get("btc_5d_return"),
                btc_24h_return=ctx_in.get("btc_24h_return"),
                atr_percentile=ctx_in.get("atr_percentile"),
                same_direction_24h_signals=ctx_in.get("same_direction_24h_signals"),
                same_direction_open_exposure=ctx_in.get("same_direction_open_exposure"),
                btc_correlation_30bar=ctx_in.get("btc_correlation_30bar"),
                include_modeled_research=False,
            )
        except Exception:
            logger.warning("Historical intelligence lookup failed; continuing without historical context.")
            return None

    def _effective_fingerprint(
        self,
        data: dict[str, Any],
        *,
        source: ResearchSource,
        sentinel_asset: dict[str, Any] | None = None,
        hist_ctx: dict[str, Any] | None = None,
    ) -> str:
        base_fp = signal_material_fingerprint(data, source=source, sentinel_asset=sentinel_asset)
        if not self.historical_intelligence.enabled or hist_ctx is None:
            return base_fp
        hi_fp = self.historical_intelligence.context_fingerprint(hist_ctx)
        return f"{base_fp}:hi:{hi_fp}" if hi_fp else base_fp

    def get_cached(
        self,
        idea: Any,
        *,
        source: ResearchSource,
        sentinel_asset: dict[str, Any] | None = None,
    ) -> AIResearchEnvelope | None:
        data = dump_idea(idea)
        signal_id = canonical_signal_id(data, source=source, sentinel_asset=sentinel_asset)
        fingerprint = signal_material_fingerprint(data, source=source, sentinel_asset=sentinel_asset)
        cached = self.store.get_report(signal_id, fingerprint=fingerprint)
        if cached is not None:
            self.store.record_usage(
                source=source,
                signal_id=signal_id,
                model=cached.model,
                provider=cached.provider,
                outcome="cache_hit",
            )
        return cached

    def get_cached_by_id(self, signal_id: str) -> AIResearchEnvelope | None:
        return self.store.get_report(signal_id)

    def is_generating(self, signal_id: str, fingerprint: str) -> bool:
        task = self._inflight.get((signal_id, fingerprint))
        return task is not None and not task.done()

    async def generate_for_signal(
        self,
        idea: Any,
        *,
        source: ResearchSource,
        sentinel_asset: dict[str, Any] | None = None,
        analysis_context: dict[str, Any] | None = None,
    ) -> AIResearchEnvelope | None:
        """Validate gate, check cache, invoke OpenRouter if allowed, validate grounding, and cache."""
        eligible, gate_reason = is_eligible_for_ai_research(idea, source=source, sentinel_asset=sentinel_asset)
        if not eligible:
            logger.debug("AI research skipped by activation gate (%s): %s", source, gate_reason)
            return None

        data = dump_idea(idea)
        signal_id = canonical_signal_id(data, source=source, sentinel_asset=sentinel_asset)
        hist_ctx = await asyncio.to_thread(
            self._evaluate_historical_context,
            data,
            source=source,
            analysis_context=analysis_context,
        )
        fingerprint = self._effective_fingerprint(
            data,
            source=source,
            sentinel_asset=sentinel_asset,
            hist_ctx=hist_ctx,
        )

        existing = await asyncio.to_thread(self.store.get_report, signal_id, fingerprint=fingerprint)
        if existing is not None:
            await asyncio.to_thread(
                self.store.record_usage,
                source=source,
                signal_id=signal_id,
                model=existing.model,
                provider=existing.provider,
                outcome="cache_hit",
            )
            return existing

        evidence_bundle = build_verified_evidence_bundle(
            data,
            source=source,
            sentinel_asset=sentinel_asset,
            analysis_context=analysis_context,
        )
        if hist_ctx is not None:
            evidence_bundle["historical_performance_context"] = hist_ctx
        snap = evidence_bundle["quantitative_trade"]

        # Check OpenRouter availability, rate limits, and daily request budget.
        if not self.client.is_configured():
            fallback = self._fallback_envelope(
                signal_id=signal_id,
                source=source,
                fingerprint=fingerprint,
                evidence_bundle=evidence_bundle,
                status="fallback",
                fallback_reason="OpenRouter API key not configured; serving deterministic quantitative brief.",
            )
            await asyncio.to_thread(self.store.save_report, fallback)
            await asyncio.to_thread(
                self.store.record_usage,
                source=source,
                signal_id=signal_id,
                model=None,
                provider="deterministic_fallback",
                outcome="fallback_unconfigured",
            )
            return fallback

        recent_calls = await asyncio.to_thread(self.store.count_recent_openrouter_calls, window_seconds=60)
        if recent_calls >= self.settings.openrouter_rate_limit_per_minute:
            fallback = self._fallback_envelope(
                signal_id=signal_id,
                source=source,
                fingerprint=fingerprint,
                evidence_bundle=evidence_bundle,
                status="fallback",
                fallback_reason="OpenRouter per-minute rate limit reached; serving deterministic quantitative brief.",
            )
            await asyncio.to_thread(self.store.save_report, fallback)
            await asyncio.to_thread(
                self.store.record_usage,
                source=source,
                signal_id=signal_id,
                model=self.settings.openrouter_model,
                provider="deterministic_fallback",
                outcome="fallback_rate_limited",
            )
            return fallback

        daily_calls = await asyncio.to_thread(self.store.count_daily_openrouter_calls)
        if daily_calls >= self.settings.openrouter_daily_request_budget:
            fallback = self._fallback_envelope(
                signal_id=signal_id,
                source=source,
                fingerprint=fingerprint,
                evidence_bundle=evidence_bundle,
                status="fallback",
                fallback_reason="OpenRouter daily request budget reached; serving deterministic quantitative brief.",
            )
            await asyncio.to_thread(self.store.save_report, fallback)
            await asyncio.to_thread(
                self.store.record_usage,
                source=source,
                signal_id=signal_id,
                model=self.settings.openrouter_model,
                provider="deterministic_fallback",
                outcome="fallback_budget_exhausted",
            )
            return fallback

        # Retrieve ONLY the relevant sanitized SwiftChart Intelligence KB slices strictly post-signal,
        # invoke OpenRouter with data_collection policy, and validate grounding.
        started = time.monotonic()
        kb_version = get_knowledge_base_version()
        knowledge_context = retrieve_research_context(evidence_bundle)
        try:
            raw_json, usage, model_used, latency_ms = await self.client.generate_research_json(
                evidence_bundle,
                knowledge_context=knowledge_context,
            )
            validated_report, issues = validate_llm_research(raw_json, evidence_bundle)
            if validated_report is None:
                reason = "; ".join(issues[:2]) if issues else "LLM output failed grounding validation."
                logger.warning("Rejected ungrounded AI research for %s: %s", signal_id, reason)
                fallback = self._fallback_envelope(
                    signal_id=signal_id,
                    source=source,
                    fingerprint=fingerprint,
                    evidence_bundle=evidence_bundle,
                    status="fallback",
                    fallback_reason="AI output failed quantitative verification; serving deterministic brief.",
                )
                await asyncio.to_thread(self.store.save_report, fallback)
                await asyncio.to_thread(
                    self.store.record_usage,
                    source=source,
                    signal_id=signal_id,
                    model=model_used,
                    provider="openrouter",
                    outcome="fallback_validation_failed",
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                    estimated_cost_usd=usage.estimated_cost_usd,
                    latency_ms=latency_ms,
                    error_note=reason,
                )
                return fallback

            envelope = AIResearchEnvelope(
                knowledge_base_version=kb_version,
                source=source,
                signal_id=signal_id,
                symbol=snap["symbol"],
                timeframe=snap["timeframe"],
                direction=snap["direction"],
                fingerprint=fingerprint,
                status="completed",
                provider="openrouter",
                model=model_used,
                generated_at=self._now_iso(),
                is_ai_generated=True,
                cached=False,
                token_usage=usage,
                fallback_reason=None,
                quantitative_snapshot=snap,
                historical_performance_context=evidence_bundle.get("historical_performance_context"),
                report=validated_report,
            )
            await asyncio.to_thread(self.store.save_report, envelope)
            await asyncio.to_thread(
                self.store.record_usage,
                source=source,
                signal_id=signal_id,
                model=model_used,
                provider="openrouter",
                outcome="ai_completed",
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                total_tokens=usage.total_tokens,
                estimated_cost_usd=usage.estimated_cost_usd,
                latency_ms=latency_ms,
            )
            return envelope
        except OpenRouterError as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            fallback = self._fallback_envelope(
                signal_id=signal_id,
                source=source,
                fingerprint=fingerprint,
                evidence_bundle=evidence_bundle,
                status="fallback",
                fallback_reason=f"{exc} Serving deterministic quantitative brief.",
            )
            await asyncio.to_thread(self.store.save_report, fallback)
            await asyncio.to_thread(
                self.store.record_usage,
                source=source,
                signal_id=signal_id,
                model=self.settings.openrouter_model,
                provider="openrouter",
                outcome="fallback_provider_error",
                latency_ms=latency_ms,
                error_note=str(exc),
            )
            return fallback

    def schedule_for_signal(
        self,
        idea: Any,
        *,
        source: ResearchSource,
        sentinel_asset: dict[str, Any] | None = None,
        analysis_context: dict[str, Any] | None = None,
    ) -> bool:
        """Fire-and-forget async scheduling with singleflight dedup. Never blocks callers."""
        eligible, _ = is_eligible_for_ai_research(idea, source=source, sentinel_asset=sentinel_asset)
        if not eligible:
            return False
        data = dump_idea(idea)
        signal_id = canonical_signal_id(data, source=source, sentinel_asset=sentinel_asset)
        fingerprint = signal_material_fingerprint(data, source=source, sentinel_asset=sentinel_asset)
        key = (signal_id, fingerprint)

        if self.is_generating(signal_id, fingerprint):
            return False
        if self.store.get_report(signal_id, fingerprint=fingerprint) is not None:
            return False

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False

        async def _runner():
            try:
                await self.generate_for_signal(
                    data,
                    source=source,
                    sentinel_asset=sentinel_asset,
                    analysis_context=analysis_context,
                )
            except Exception:
                logger.exception("Background AI research task failed for %s; strategy unaffected.", signal_id)

        task = loop.create_task(_runner())
        self._inflight[key] = task
        task.add_done_callback(lambda _: self._inflight.pop(key, None))
        return True

    def schedule_batch(
        self,
        ideas: list[Any],
        *,
        source: ResearchSource,
        sentinel_asset: dict[str, Any] | None = None,
        analysis_contexts: dict[str, dict[str, Any]] | None = None,
    ) -> int:
        scheduled = 0
        for idea in ideas or []:
            try:
                data = dump_idea(idea)
                cid = canonical_signal_id(data, source=source, sentinel_asset=sentinel_asset)
                ctx = (analysis_contexts or {}).get(cid) or (analysis_contexts or {}).get(str(data.get("symbol") or "").upper())
                if self.schedule_for_signal(idea, source=source, sentinel_asset=sentinel_asset, analysis_context=ctx):
                    scheduled += 1
            except Exception:
                logger.exception("Could not schedule AI research for signal; continuing unaffected.")
        return scheduled

    async def get_or_schedule(
        self,
        idea: Any,
        *,
        source: ResearchSource,
        sentinel_asset: dict[str, Any] | None = None,
        analysis_context: dict[str, Any] | None = None,
    ) -> AIResearchEnvelope | None:
        """Return cached report immediately, or schedule async generation and return non-blocking fallback/generating state."""
        eligible, _ = is_eligible_for_ai_research(idea, source=source, sentinel_asset=sentinel_asset)
        if not eligible:
            return None

        data = dump_idea(idea)
        signal_id = canonical_signal_id(data, source=source, sentinel_asset=sentinel_asset)
        hist_ctx = await asyncio.to_thread(
            self._evaluate_historical_context,
            data,
            source=source,
            analysis_context=analysis_context,
        )
        fingerprint = self._effective_fingerprint(
            data,
            source=source,
            sentinel_asset=sentinel_asset,
            hist_ctx=hist_ctx,
        )

        cached = await asyncio.to_thread(self.store.get_report, signal_id, fingerprint=fingerprint)
        if cached is not None:
            await asyncio.to_thread(
                self.store.record_usage,
                source=source,
                signal_id=signal_id,
                model=cached.model,
                provider=cached.provider,
                outcome="cache_hit",
            )
            return cached

        evidence_bundle = build_verified_evidence_bundle(
            data,
            source=source,
            sentinel_asset=sentinel_asset,
            analysis_context=analysis_context,
        )
        if hist_ctx is not None:
            evidence_bundle["historical_performance_context"] = hist_ctx

        # If OpenRouter is configured, schedule async generation non-blockingly and return immediate 'generating' brief.
        if self.client.is_configured():
            self.schedule_for_signal(
                data,
                source=source,
                sentinel_asset=sentinel_asset,
                analysis_context=analysis_context,
            )
            return self._fallback_envelope(
                signal_id=signal_id,
                source=source,
                fingerprint=fingerprint,
                evidence_bundle=evidence_bundle,
                status="generating",
                fallback_reason="Generating AI research report in background; displaying verified quantitative brief.",
            )

        # If OpenRouter is not configured, generate and cache deterministic fallback immediately.
        return await self.generate_for_signal(
            data,
            source=source,
            sentinel_asset=sentinel_asset,
            analysis_context=analysis_context,
        )

    def usage_summary(self) -> dict[str, Any]:
        summary = self.store.usage_summary()
        summary.update(
            {
                "enabled": self.settings.openrouter_enabled,
                "configured": self.client.is_configured(),
                "model": self.settings.openrouter_model,
                "allow_paid_models": self.settings.openrouter_allow_paid_models,
                "data_collection_policy": self.settings.openrouter_data_collection,
                "knowledge_base_version": get_knowledge_base_version(),
                "rate_limit_per_minute": self.settings.openrouter_rate_limit_per_minute,
                "daily_request_budget": self.settings.openrouter_daily_request_budget,
                "inflight_requests": sum(1 for t in self._inflight.values() if not t.done()),
            }
        )
        return summary


_service: AIResearchService | None = None


def get_ai_research_service() -> AIResearchService:
    global _service
    if _service is None:
        _service = AIResearchService()
    return _service


def reset_ai_research_service() -> None:
    global _service
    _service = None
