"""Provider-independent LLM abstraction supporting Google Gen AI SDK, OpenRouter, and offline Mock.

Enforces free-tier-only model guards by default (no paid calls or automatic paid fallback),
sends ONLY sanitized, aggregated research evidence (zero raw IDs or future outcomes),
and captures runtime latency and token telemetry.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
import json
import time
from typing import Any

import httpx

from swift_ai.config import SwiftAISettings
from swift_ai.schemas import (
    DeterministicEvidencePacket,
    LLMInterpretation,
    ProviderCallTelemetry,
)

# Free-tier-eligible Gemini Flash / lightweight models (no deprecated 1.5/2.0/2.5 models, no paid-only tiers)
FREE_TIER_GEMINI_MODELS = frozenset(
    {
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-4-hydrogen",
    }
)

SYSTEM_INSTRUCTION = (
    "You are Swift AI, a conservative quantitative trade decision interpreter. "
    "You receive a precomputed, sanitized, aggregated deterministic evidence packet. "
    "RULES: "
    "1. NEVER invent, estimate, or extrapolate statistics not present in the packet. "
    "2. NEVER suggest altering entry, stop loss, take profit, or increasing position risk. "
    "3. Return ONLY valid JSON matching the requested schema with action in "
    "['ENTER', 'WAIT', 'REDUCE', 'REJECT', 'ABSTAIN']. "
    "4. Set size_multiplier to 1.0 for ENTER, between 0.25 and 0.75 for REDUCE, and 0.0 for WAIT/REJECT/ABSTAIN. "
    "5. If action is WAIT, you MUST set reassessment_deadline_hours (integer 1..48) and at least one "
    "reassessment_conditions entry; otherwise set reassessment_deadline_hours to null. "
    "6. Prefer ABSTAIN whenever evidence is insufficient or contradictory without clear edge."
)


class ProviderError(Exception):
    """Sanitized provider transport, policy, or schema failure (never includes credentials)."""


def _is_free_openrouter_model(model: str) -> bool:
    norm = str(model or "").strip().lower()
    return norm == "openrouter/free" or norm.endswith(":free")


def is_free_tier_gemini_model(model: str) -> bool:
    return str(model or "").strip().lower() in FREE_TIER_GEMINI_MODELS


def build_sanitized_prompt_payload(evidence: DeterministicEvidencePacket) -> dict[str, Any]:
    """Build strictly sanitized, aggregated research evidence payload for external LLMs.

    Explicitly excludes raw database IDs (`sample_winning_ids`, `sample_losing_ids`),
    wallet/execution secrets, and any post-decision outcome fields.
    """
    comp = evidence.comparable_setups.model_dump(mode="json")
    comp.pop("sample_winning_ids", None)
    comp.pop("sample_losing_ids", None)

    return {
        "symbol": evidence.symbol,
        "timeframe": evidence.timeframe,
        "direction": evidence.direction,
        "evidence_quality": evidence.evidence_quality,
        "historical_status": evidence.historical_status,
        "matched_level_name": evidence.matched_level_name,
        "denominators": evidence.denominators,
        "historical_metrics": evidence.historical_metrics,
        "comparable_setups_summary": comp,
        "market_context": evidence.market_context,
        "execution_profile": evidence.execution_profile.model_dump(mode="json"),
        "supporting_evidence": evidence.supporting_evidence,
        "contradicting_evidence": evidence.contradicting_evidence,
        "deterministic_warnings": evidence.deterministic_warnings,
    }


def _build_user_prompt(evidence: DeterministicEvidencePacket) -> str:
    payload = build_sanitized_prompt_payload(evidence)
    return (
        "Evaluate this sanitized, aggregated SwiftChart evidence packet and return the structured decision JSON:\n"
        + json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    )


def _extract_gemini_usage(interaction: Any) -> tuple[int | None, int | None, int | None]:
    usage = getattr(interaction, "usage", None)
    if usage is None:
        return None, None, None

    def _get(attr: str, alt: str) -> int | None:
        val = getattr(usage, attr, None)
        if val is None:
            val = getattr(usage, alt, None)
        if val is None and isinstance(usage, dict):
            val = usage.get(attr, usage.get(alt))
        try:
            return int(val) if val is not None else None
        except (TypeError, ValueError):
            return None

    pt = _get("total_input_tokens", "prompt_tokens")
    ct = _get("total_output_tokens", "completion_tokens")
    tt = _get("total_tokens", "total_token_count")
    if tt is None and pt is not None and ct is not None:
        tt = pt + ct
    return pt, ct, tt


class DecisionModelProvider(ABC):
    provider_name: str
    model_name: str
    is_mocked: bool = False

    @abstractmethod
    async def interpret(self, evidence: DeterministicEvidencePacket) -> LLMInterpretation:
        """Interpret precomputed deterministic evidence into a constrained decision schema."""

    async def interpret_with_telemetry(
        self, evidence: DeterministicEvidencePacket
    ) -> tuple[LLMInterpretation, ProviderCallTelemetry]:
        t0 = time.perf_counter()
        result = await self.interpret(evidence)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return result, ProviderCallTelemetry(model_version=self.model_name, latency_ms=latency_ms)


class GeminiGenAIProvider(DecisionModelProvider):
    """Google Gen AI SDK (`google-genai` >= 3.8.0) provider using the Interactions API.

    Enforces free-tier Gemini Flash model allowlist by default (zero paid fallback).
    """

    provider_name = "gemini"
    is_mocked = False

    def __init__(self, settings: SwiftAISettings, *, client: Any = None) -> None:
        self.settings = settings
        self.model_name = settings.swift_ai_gemini_model
        self._client = client

    def _enforce_free_tier_policy(self) -> None:
        if not self.settings.swift_ai_gemini_allow_paid and not is_free_tier_gemini_model(self.model_name):
            raise ProviderError(
                f"Configured Gemini model '{self.model_name}' is not in the free-tier Flash allowlist "
                f"{sorted(FREE_TIER_GEMINI_MODELS)} and paid models are disabled (no paid fallback)."
            )

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        api_key = self.settings.gemini_api_key.get_secret_value().strip()
        if not api_key:
            raise ProviderError("GEMINI_API_KEY is not configured in local environment.")
        try:
            from google import genai
        except ImportError as exc:
            raise ProviderError("google-genai SDK is not installed (run: pip install 'google-genai>=3.8.0').") from exc
        self._client = genai.Client(api_key=api_key)
        return self._client

    async def interpret_with_telemetry(
        self, evidence: DeterministicEvidencePacket
    ) -> tuple[LLMInterpretation, ProviderCallTelemetry]:
        self._enforce_free_tier_policy()
        client = self._get_client()
        prompt = _build_user_prompt(evidence)
        schema = LLMInterpretation.model_json_schema()

        t0 = time.perf_counter()

        def _invoke() -> Any:
            return client.interactions.create(
                model=self.model_name,
                system_instruction=SYSTEM_INSTRUCTION,
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
                store=False,
            )

        try:
            interaction = await asyncio.wait_for(
                asyncio.to_thread(_invoke),
                timeout=self.settings.swift_ai_timeout_seconds,
            )
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"Gemini request failed: {type(exc).__name__}") from exc

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        raw_text = getattr(interaction, "output_text", None)
        if not raw_text or not isinstance(raw_text, str):
            raise ProviderError("Gemini returned empty output_text.")

        model_version = str(getattr(interaction, "model", None) or self.model_name)
        pt, ct, tt = _extract_gemini_usage(interaction)
        telemetry = ProviderCallTelemetry(
            model_version=model_version,
            latency_ms=latency_ms,
            prompt_tokens=pt,
            completion_tokens=ct,
            total_tokens=tt,
        )

        try:
            parsed = LLMInterpretation.model_validate_json(raw_text)
        except Exception as exc:
            raise ProviderError(f"Gemini output failed schema validation: {type(exc).__name__}") from exc

        return parsed, telemetry

    async def interpret(self, evidence: DeterministicEvidencePacket) -> LLMInterpretation:
        parsed, _ = await self.interpret_with_telemetry(evidence)
        return parsed


class OpenRouterProvider(DecisionModelProvider):
    """OpenRouter provider preserving SwiftChart's free-model and deny-data-collection policy."""

    provider_name = "openrouter"
    is_mocked = False

    def __init__(self, settings: SwiftAISettings, *, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.model_name = settings.swift_ai_openrouter_model
        self._http_client = http_client

    async def interpret_with_telemetry(
        self, evidence: DeterministicEvidencePacket
    ) -> tuple[LLMInterpretation, ProviderCallTelemetry]:
        if not self.settings.swift_ai_openrouter_allow_paid and not _is_free_openrouter_model(self.model_name):
            raise ProviderError(
                f"Model '{self.model_name}' is not a free OpenRouter model and paid models are disabled."
            )
        api_key = self.settings.openrouter_api_key.get_secret_value().strip()
        if not api_key:
            raise ProviderError("OPENROUTER_API_KEY is not configured.")

        url = f"{self.settings.swift_ai_openrouter_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": self.settings.swift_ai_openrouter_site_url,
            "X-Title": self.settings.swift_ai_openrouter_app_title,
        }
        body = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": SYSTEM_INSTRUCTION},
                {"role": "user", "content": _build_user_prompt(evidence)},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.1,
            "max_tokens": 700,
            "provider": {
                "data_collection": self.settings.swift_ai_openrouter_data_collection,
            },
        }

        t0 = time.perf_counter()
        try:
            if self._http_client is not None:
                resp = await self._http_client.post(url, headers=headers, json=body)
            else:
                async with httpx.AsyncClient(timeout=self.settings.swift_ai_timeout_seconds) as client:
                    resp = await client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ProviderError("OpenRouter returned empty content.")
            usage = data.get("usage") or {}
            telemetry = ProviderCallTelemetry(
                model_version=str(data.get("model") or self.model_name),
                latency_ms=latency_ms,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                total_tokens=usage.get("total_tokens"),
            )
            return LLMInterpretation.model_validate_json(content), telemetry
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"OpenRouter request failed: {type(exc).__name__}") from exc

    async def interpret(self, evidence: DeterministicEvidencePacket) -> LLMInterpretation:
        parsed, _ = await self.interpret_with_telemetry(evidence)
        return parsed


class MockDecisionProvider(DecisionModelProvider):
    """Deterministic offline mock provider clearly marked `is_mocked=True`.

    Used strictly when live LLM credentials are unavailable (offline tests & baselines).
    """

    provider_name = "mock"
    model_name = "mock-deterministic-v1"
    is_mocked = True

    async def interpret(self, evidence: DeterministicEvidencePacket) -> LLMInterpretation:
        if not evidence.geometry_valid or evidence.historical_status != "SUFFICIENT" or not evidence.historical_metrics:
            return LLMInterpretation(
                action="ABSTAIN",
                size_multiplier=0.0,
                rationale=(
                    "[MOCK] Abstaining because historical sample or trade geometry does not meet "
                    "minimum sufficiency requirements."
                ),
                risk_warnings=list(evidence.deterministic_warnings[:4]),
                reassessment_conditions=[
                    "Accumulate sufficient pre-cutoff historical observations for this setup cohort.",
                ],
                reassessment_deadline_hours=None,
            )

        exp = float(evidence.historical_metrics.get("avg_modeled_net_r_per_filled") or 0.0)
        btc_align = str(evidence.market_context.get("btc_5d_alignment") or "UNKNOWN")
        transition = str(evidence.market_context.get("trend_transition_status") or "UNKNOWN")
        vol_ctx = str(evidence.market_context.get("volatility_context") or "UNKNOWN")
        cost_warn = evidence.execution_profile.cost_drag_warning
        timing_warn = evidence.execution_profile.timing_warning

        if exp < 0.0 or (btc_align == "OPPOSED" and exp <= 0.10):
            return LLMInterpretation(
                action="REJECT",
                size_multiplier=0.0,
                rationale=(
                    "[MOCK] Rejecting setup due to unfavorable historical net expectancy "
                    "or opposing BTC 5-day trend regime."
                ),
                risk_warnings=list(evidence.deterministic_warnings[:5]),
                reassessment_conditions=[
                    "Re-evaluate only if BTC 5-day trend aligns with setup direction.",
                    "Require positive matched cohort expectancy in subsequent regimes.",
                ],
                reassessment_deadline_hours=None,
            )

        if timing_warn or transition == "TRANSITION":
            return LLMInterpretation(
                action="WAIT",
                size_multiplier=0.0,
                rationale=(
                    "[MOCK] Waiting because BTC short-term momentum is in regime transition "
                    "or entry timing is not yet clean."
                ),
                risk_warnings=list(evidence.deterministic_warnings[:5]),
                reassessment_conditions=[
                    "Confirm BTC 24h and 5-day trend alignment on next closed 4h bar.",
                    "Verify entry status remains READY without excessive delay.",
                ],
                reassessment_deadline_hours=4,
            )

        if cost_warn or vol_ctx == "HIGH_Q4" or btc_align == "OPPOSED" or evidence.evidence_quality == "LOW":
            return LLMInterpretation(
                action="REDUCE",
                size_multiplier=0.5,
                rationale=(
                    "[MOCK] Positive historical expectancy supports participation, but elevated "
                    "volatility, cost drag, or secondary macro headwinds warrant reduced size."
                ),
                risk_warnings=list(evidence.deterministic_warnings[:5]),
                reassessment_conditions=[
                    "Restore full sizing only if volatility normalizes below top quartile.",
                ],
                reassessment_deadline_hours=None,
            )

        return LLMInterpretation(
            action="ENTER",
            size_multiplier=1.0,
            rationale=(
                "[MOCK] Historical cohort shows positive net expectancy with sufficient sample depth, "
                "aligned BTC context, and acceptable execution cost."
            ),
            risk_warnings=list(evidence.deterministic_warnings[:4]),
            reassessment_conditions=[
                "Invalidate if BTC 5-day alignment flips before entry fill.",
            ],
            reassessment_deadline_hours=None,
        )


def build_provider(settings: SwiftAISettings) -> DecisionModelProvider:
    if settings.swift_ai_provider == "gemini":
        return GeminiGenAIProvider(settings)
    if settings.swift_ai_provider == "openrouter":
        return OpenRouterProvider(settings)
    return MockDecisionProvider()
