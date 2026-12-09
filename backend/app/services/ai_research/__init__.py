"""Shared AI Research Engine for SwiftChart Crypto Scan and Sentinel."""

from app.services.ai_research.gate import (
    build_verified_evidence_bundle,
    canonical_signal_id,
    is_eligible_for_ai_research,
    signal_material_fingerprint,
)
from app.services.ai_research.knowledge import (
    get_knowledge_base_version,
    get_knowledge_documents,
    get_knowledge_manifest,
    retrieve_research_context,
)
from app.services.ai_research.openrouter import OpenRouterClient, OpenRouterError, is_free_model
from app.services.ai_research.schemas import (
    AI_RESEARCH_SCHEMA_VERSION,
    AIResearchEnvelope,
    ResearchInsight,
    TokenUsage,
)
from app.services.ai_research.service import AIResearchService, get_ai_research_service, reset_ai_research_service
from app.services.ai_research.store import AIResearchStore
from app.services.ai_research.validator import validate_llm_research

__all__ = [
    "AI_RESEARCH_SCHEMA_VERSION",
    "AIResearchEnvelope",
    "AIResearchService",
    "AIResearchStore",
    "OpenRouterClient",
    "OpenRouterError",
    "ResearchInsight",
    "TokenUsage",
    "build_verified_evidence_bundle",
    "canonical_signal_id",
    "get_ai_research_service",
    "get_knowledge_base_version",
    "get_knowledge_documents",
    "get_knowledge_manifest",
    "is_eligible_for_ai_research",
    "is_free_model",
    "reset_ai_research_service",
    "retrieve_research_context",
    "signal_material_fingerprint",
    "validate_llm_research",
]
