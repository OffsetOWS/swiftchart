"""Centralized async OpenRouter client shared by SwiftChart Scan and Sentinel.

Strictly enforces:
- Server-side API credentials only (never logged or serialized).
- Configured model only (defaults to 'openrouter/free'); NO automatic paid fallback.
- Timeout, bounded retry on 429/5xx, and strict structured JSON output prompt.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.services.ai_research.schemas import TokenUsage

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are SwiftChart's senior market research analyst writing a single cohesive research note titled "AI Research Insight".
SwiftChart's quantitative engine ALREADY selected and validated this confirmed trade, and the dashboard already displays the numerical trade ladder, setup score badge, and supporting confirmations list above your note. Your job is to synthesize SwiftChart's strategy intelligence (in swiftchart_intelligence_context) with the verified signal evidence (in verified_evidence) into ONE coherent, institutional-grade market narrative—NOT to repeat dashboard statistics.

STRICT REQUIREMENTS:
1. Write exactly 3 concise paragraphs totaling approximately 155 to 235 words (strictly under 250 words).
2. Synthesize rather than restate: explain why this asset's market structure and regime create an edge right now, how liquidity and participation validate the entry zone (for Sentinel, weave only the most decision-relevant CoinGecko liquidity, volume, flow, holder dispersion, and authority facts cleanly rather than listing every counter), how the exact profit-target model pairs with structural stop-loss and candle-close invalidation, and what specific failure modes would break the thesis.
3. Match verified_evidence.target_execution.execution_mode strictly:
   - If "two_stage_50_50": describe the 50% TP1 scale and 50% TP2 runner accurately; NEVER claim the stop automatically moves to breakeven.
   - If "single_target_full_exit": describe the unified single-target full exit (100%); NEVER mention 50% partial scaling, two-stage ladders, or a runner.
4. NEVER repeat boilerplate dashboard copy like "scored 88 as an A+ setup" mechanically unless directly needed for conviction context.
5. NEVER modify, contradict, or invent trade direction, entry zone, stop loss, TP1, TP2, risk-to-reward, liquidity, volume, or holder metrics. Never copy numbers from style guidance, and never cite historical win rates unless explicitly present inside historical_performance_context.
6. Explain structural target rationale for TP1/TP2 ONLY when explicitly supported by retained strategy evidence (check retained_basis_present). If a target's calculation basis is absent or null, state the exact target price and R-multiple plainly without inventing resistance, Fibonacci, or liquidity objectives.
7. NEVER include subheadings, markdown formatting, bullet points, or internal engineering terminology (never write HTF_BULLISH, RANGE_BOUND, TRENDING_UP, TRADE_ALLOWED, strategy_decision, entry_quality_status, quantitative_evidence, v2_decision_reason, signal_fingerprint, or schema).
8. When historical_performance_context is present, keep the narrative concise and natural for ordinary traders: give only a brief qualitative takeaway and any key market-context warning without repeating the exact historical percentages or R-multiples already displayed in the separate Comparable Multi-Asset History card. Always clarify that comparable setups reflect multi-asset history rather than single-asset history, withhold statistics whenever status is INSUFFICIENT_EVIDENCE, and never frame past frequencies as future probabilities.
9. Return ONLY a single valid JSON object matching this exact schema:
{
  "paragraphs": [
    "Paragraph 1...",
    "Paragraph 2...",
    "Paragraph 3..."
  ]
}"""


class OpenRouterError(Exception):
    """Sanitized OpenRouter transport/policy failure (never contains credentials)."""


def is_free_model(model_name: str) -> bool:
    normalized = str(model_name or "").strip().lower()
    return normalized == "openrouter/free" or normalized.endswith(":free")


class OpenRouterClient:
    """Reusable async OpenRouter client with timeout, retry, and free-model policy guard."""

    def __init__(self, settings: Settings | None = None, http_client: httpx.AsyncClient | None = None):
        self.settings = settings or get_settings()
        self._external_client = http_client

    def configured_model(self) -> str:
        model = str(self.settings.openrouter_model or "meta/muse-ember-1.1:free").strip()
        if not self.settings.openrouter_allow_paid_models and not is_free_model(model):
            raise OpenRouterError(
                f"Configured model '{model}' is not a free OpenRouter model and paid models are disabled."
            )
        return model

    def is_configured(self) -> bool:
        if not self.settings.openrouter_enabled:
            return False
        key = self.settings.openrouter_api_key.get_secret_value().strip()
        return bool(key)

    async def generate_research_json(
        self,
        evidence_bundle: dict[str, Any],
        *,
        knowledge_context: dict[str, Any] | None = None,
    ) -> tuple[str, TokenUsage, str, int]:
        """Call OpenRouter chat completions and return (raw_json_text, token_usage, model_used, latency_ms)."""
        if not self.is_configured():
            raise OpenRouterError("OpenRouter is disabled or API key is not configured.")

        model = self.configured_model()
        api_key = self.settings.openrouter_api_key.get_secret_value().strip()
        url = f"{self.settings.openrouter_base_url.rstrip('/')}/chat/completions"

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": self.settings.openrouter_site_url,
            "X-Title": self.settings.openrouter_app_title,
        }
        user_payload: dict[str, Any] = {"verified_evidence": evidence_bundle}
        if knowledge_context:
            user_payload["swiftchart_intelligence_context"] = knowledge_context

        data_collection = str(self.settings.openrouter_data_collection or "deny").strip().lower()
        if data_collection not in {"deny", "allow"}:
            data_collection = "deny"

        body: dict[str, Any] = {
            "model": model,
            "temperature": 0.2,
            "max_tokens": self.settings.openrouter_max_output_tokens,
            "response_format": {"type": "json_object"},
            "reasoning": {"effort": "low"},
            "provider": {"data_collection": data_collection},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        user_payload,
                        sort_keys=True,
                        default=str,
                    ),
                },
            ],
        }

        attempts = max(1, int(self.settings.openrouter_max_retries) + 1)
        last_error: str = "OpenRouter request failed."
        started = time.monotonic()

        for attempt in range(attempts):
            try:
                if self._external_client is not None:
                    response = await self._external_client.post(
                        url,
                        headers=headers,
                        json=body,
                        timeout=self.settings.openrouter_timeout_seconds,
                    )
                else:
                    async with httpx.AsyncClient(timeout=self.settings.openrouter_timeout_seconds) as client:
                        response = await client.post(url, headers=headers, json=body)

                if response.status_code == 200:
                    data = response.json()
                    choices = data.get("choices") or []
                    if not choices:
                        last_error = "OpenRouter returned empty choices."
                    else:
                        content = str(((choices[0] or {}).get("message") or {}).get("content") or "").strip()
                        finish_reason = str((choices[0] or {}).get("finish_reason") or "")
                        if not content or (finish_reason == "length" and not content.rstrip().endswith("}")):
                            last_error = (
                                f"OpenRouter returned incomplete content (finish_reason={finish_reason or 'unknown'})."
                            )
                        else:
                            usage_raw = data.get("usage") or {}
                            prompt_tokens = int(usage_raw.get("prompt_tokens") or 0)
                            completion_tokens = int(usage_raw.get("completion_tokens") or 0)
                            total_tokens = int(usage_raw.get("total_tokens") or (prompt_tokens + completion_tokens))
                            reported_cost = usage_raw.get("cost")
                            estimated_cost = 0.0 if is_free_model(model) else float(reported_cost or 0.0)
                            model_used = str(data.get("model") or model)
                            latency_ms = int((time.monotonic() - started) * 1000)
                            return (
                                content,
                                TokenUsage(
                                    prompt_tokens=prompt_tokens,
                                    completion_tokens=completion_tokens,
                                    total_tokens=total_tokens,
                                    estimated_cost_usd=estimated_cost,
                                ),
                                model_used,
                                latency_ms,
                            )

                # Never retry auth/client errors; retry rate limit (429) and transient 5xx.
                elif response.status_code in {400, 401, 402, 403, 404}:
                    raise OpenRouterError(f"OpenRouter rejected request (HTTP {response.status_code}).")
                else:
                    last_error = f"OpenRouter temporary error (HTTP {response.status_code})."
            except OpenRouterError:
                raise
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                last_error = f"OpenRouter network error ({type(exc).__name__})."
            except Exception as exc:
                last_error = f"OpenRouter unexpected error ({type(exc).__name__})."

            if attempt + 1 < attempts:
                backoff = self.settings.openrouter_retry_backoff_seconds * (2**attempt)
                if backoff > 0:
                    await asyncio.sleep(backoff)

        logger.warning("OpenRouter research request exhausted retries: %s", last_error)
        raise OpenRouterError(last_error)
