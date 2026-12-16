"""Strict schemas for the shared SwiftChart AI Research Engine."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

AI_RESEARCH_SCHEMA_VERSION = "swiftchart-ai-research-v2"

ResearchSource = Literal["scan", "sentinel"]
ResearchStatus = Literal["completed", "generating", "fallback", "unavailable"]
ResearchProvider = Literal["openrouter", "deterministic_fallback", "none"]


class ResearchInsight(BaseModel):
    """Single cohesive market research narrative titled 'AI Research Insight'."""

    title: str = Field(default="AI Research Insight", min_length=6, max_length=80)
    paragraphs: list[str] = Field(min_length=3, max_length=4)
    narrative: str = Field(min_length=300, max_length=3000)
    word_count: int = Field(ge=80, le=340)


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0


class AIResearchEnvelope(BaseModel):
    schema_version: str = AI_RESEARCH_SCHEMA_VERSION
    knowledge_base_version: str | None = None
    source: ResearchSource
    signal_id: str
    symbol: str
    timeframe: str
    direction: Literal["Long", "Short"]
    fingerprint: str
    status: ResearchStatus
    provider: ResearchProvider
    model: str | None = None
    generated_at: str
    is_ai_generated: bool = False
    cached: bool = False
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    fallback_reason: str | None = None
    quantitative_snapshot: dict[str, Any] = Field(default_factory=dict)
    historical_performance_context: dict[str, Any] | None = None
    report: ResearchInsight | None = None
