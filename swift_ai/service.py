"""Standalone Swift AI Decision Intelligence Service.

Offline-first and disabled by default (`SWIFT_AI_ENABLED=false`).
Strictly separates deterministic quantitative calculations from LLM interpretation,
fails closed to `ABSTAIN` on any missing evidence, invalid response, or provider failure,
and persists every decision (including rejected/abstained setups) in isolated SQLite storage.
"""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
from typing import Any

from swift_ai.config import SwiftAISettings, get_swift_ai_settings
from swift_ai.evidence import build_evidence_packet
from swift_ai.providers import DecisionModelProvider, ProviderError, build_provider
from swift_ai.schemas import DecisionRecord, DeterministicEvidencePacket, SignalInput
from swift_ai.storage import DecisionStore
from swift_ai.validator import validate_interpretation


def _make_decision_id(signal: SignalInput, evidence_fingerprint: str, provider_name: str, model_name: str) -> str:
    raw = f"{signal.signal_id}|{signal.decision_at}|{evidence_fingerprint}|{provider_name}|{model_name}"
    return "swai-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def _supporting_stats_snapshot(evidence: DeterministicEvidencePacket) -> dict[str, Any]:
    """Extract strictly deterministic supporting statistics (never LLM-generated)."""
    return {
        "historical_status": evidence.historical_status,
        "matched_cohort": evidence.matched_cohort,
        "matched_level": evidence.matched_level,
        "matched_level_name": evidence.matched_level_name,
        "effective_cutoff_utc": evidence.effective_cutoff_utc,
        "denominators": evidence.denominators,
        "historical_metrics": evidence.historical_metrics,
        "comparable_setups": evidence.comparable_setups.model_dump(mode="json"),
        "market_context": evidence.market_context,
        "execution_profile": evidence.execution_profile.model_dump(mode="json"),
        "supporting_evidence": evidence.supporting_evidence,
        "contradicting_evidence": evidence.contradicting_evidence,
    }


class SwiftAIDecisionService:
    """Orchestrates deterministic evidence extraction, provider-agnostic LLM interpretation, validation, and storage."""

    def __init__(
        self,
        settings: SwiftAISettings | None = None,
        *,
        provider: DecisionModelProvider | None = None,
        store: DecisionStore | None = None,
        historical_service: Any = None,
    ) -> None:
        self.settings = settings or get_swift_ai_settings()
        self.provider = provider or build_provider(self.settings)
        self.store = store or DecisionStore(self.settings.swift_ai_db_path)
        self.historical_service = historical_service

    async def evaluate_signal(
        self,
        signal: SignalInput,
        *,
        symbol_df: Any = None,
        btc_df: Any = None,
        active_trades: list[dict[str, Any]] | None = None,
        recent_signals_24h: list[dict[str, Any]] | None = None,
        persist: bool = True,
    ) -> DecisionRecord:
        evidence = build_evidence_packet(
            signal,
            settings=self.settings,
            historical_service=self.historical_service,
            symbol_df=symbol_df,
            btc_df=btc_df,
            active_trades=active_trades,
            recent_signals_24h=recent_signals_24h,
        )

        # Disabled by default -> fail closed to ABSTAIN without external calls
        if not self.settings.swift_ai_enabled:
            record = self._abstain_record(
                signal=signal,
                evidence=evidence,
                rationale="Swift AI service is disabled by default (SWIFT_AI_ENABLED=false); failing closed to ABSTAIN.",
                fail_closed_reason="service_disabled",
                reassessment=["Enable SWIFT_AI_ENABLED=true in isolated non-production config to evaluate signals."],
                provider_name="disabled",
                model_name="none",
                is_mocked=False,
            )
            if persist:
                self.store.save_decision(record)
            return record

        # Hard pre-LLM fail-closed gates: invalid geometry or insufficient evidence
        if not evidence.geometry_valid:
            record = self._abstain_record(
                signal=signal,
                evidence=evidence,
                rationale="Fail-closed to ABSTAIN: signal failed deterministic trade geometry validation.",
                fail_closed_reason="invalid_trade_geometry",
                reassessment=["Require valid entry, stop loss, and take profit geometry."],
                provider_name=self.provider.provider_name,
                model_name=self.provider.model_name,
                is_mocked=self.provider.is_mocked,
            )
            if persist:
                self.store.save_decision(record)
            return record

        if evidence.historical_status != "SUFFICIENT" or evidence.evidence_quality == "INSUFFICIENT":
            record = self._abstain_record(
                signal=signal,
                evidence=evidence,
                rationale=(
                    "Fail-closed to ABSTAIN: pre-cutoff historical sample is below minimum sufficiency "
                    "thresholds; skipping LLM call."
                ),
                fail_closed_reason="insufficient_historical_evidence",
                reassessment=[
                    "Wait until matched historical cohort meets minimum filled trades, active days, and 3-day blocks."
                ],
                provider_name=self.provider.provider_name,
                model_name=self.provider.model_name,
                is_mocked=self.provider.is_mocked,
            )
            if persist:
                self.store.save_decision(record)
            return record

        # Invoke provider with strict fail-closed error boundary & telemetry capture
        try:
            interpretation, telemetry = await self.provider.interpret_with_telemetry(evidence)
        except ProviderError as exc:
            record = self._abstain_record(
                signal=signal,
                evidence=evidence,
                rationale=f"Fail-closed to ABSTAIN due to provider error: {exc}",
                fail_closed_reason="provider_error",
                validation_failures=[f"provider_error:{exc}"],
                reassessment=["Retry once model provider is healthy and returning schema-valid JSON."],
                provider_name=self.provider.provider_name,
                model_name=self.provider.model_name,
                is_mocked=self.provider.is_mocked,
            )
            if persist:
                self.store.save_decision(record)
            return record
        except Exception as exc:
            record = self._abstain_record(
                signal=signal,
                evidence=evidence,
                rationale=f"Fail-closed to ABSTAIN due to unexpected interpretation error ({type(exc).__name__}).",
                fail_closed_reason="unexpected_provider_exception",
                validation_failures=[f"unexpected_exception:{type(exc).__name__}"],
                reassessment=["Inspect sanitized logs and retry evaluation."],
                provider_name=self.provider.provider_name,
                model_name=self.provider.model_name,
                is_mocked=self.provider.is_mocked,
            )
            if persist:
                self.store.save_decision(record)
            return record

        (
            action,
            size_mult,
            rationale,
            warnings,
            reassessment,
            wait_deadline_utc,
            validation_failures,
            fail_reason,
        ) = validate_interpretation(signal, evidence, interpretation)

        record = DecisionRecord(
            decision_id=_make_decision_id(
                signal,
                evidence.evidence_fingerprint,
                self.provider.provider_name,
                self.provider.model_name,
            ),
            signal_id=signal.signal_id,
            opportunity_key=signal.opportunity_key,
            symbol=signal.symbol,
            timeframe=signal.timeframe,
            direction=signal.direction,
            strategy_version=signal.strategy_version,
            decision_at=signal.decision_at,
            created_at=datetime.now(UTC).isoformat(),
            action=action,
            size_multiplier=size_mult,
            original_trade_levels=evidence.trade_levels,
            rationale=rationale,
            supporting_statistics=_supporting_stats_snapshot(evidence),
            risk_warnings=warnings,
            evidence_quality=evidence.evidence_quality,
            reassessment_conditions=reassessment,
            wait_reassessment_deadline_utc=wait_deadline_utc,
            provider=self.provider.provider_name,
            model=self.provider.model_name,
            model_version=telemetry.model_version,
            is_mocked=self.provider.is_mocked,
            latency_ms=telemetry.latency_ms,
            prompt_tokens=telemetry.prompt_tokens,
            completion_tokens=telemetry.completion_tokens,
            total_tokens=telemetry.total_tokens,
            validation_failures=validation_failures,
            fail_closed_reason=fail_reason,
            evidence_fingerprint=evidence.evidence_fingerprint,
            evidence_snapshot=evidence.model_dump(mode="json"),
        )
        if persist:
            self.store.save_decision(record)
        return record

    def _abstain_record(
        self,
        *,
        signal: SignalInput,
        evidence: DeterministicEvidencePacket,
        rationale: str,
        fail_closed_reason: str,
        reassessment: list[str],
        provider_name: str,
        model_name: str,
        is_mocked: bool,
        validation_failures: list[str] | None = None,
    ) -> DecisionRecord:
        return DecisionRecord(
            decision_id=_make_decision_id(signal, evidence.evidence_fingerprint, provider_name, model_name),
            signal_id=signal.signal_id,
            opportunity_key=signal.opportunity_key,
            symbol=signal.symbol,
            timeframe=signal.timeframe,
            direction=signal.direction,
            strategy_version=signal.strategy_version,
            decision_at=signal.decision_at,
            created_at=datetime.now(UTC).isoformat(),
            action="ABSTAIN",
            size_multiplier=0.0,
            original_trade_levels=evidence.trade_levels,
            rationale=rationale,
            supporting_statistics=_supporting_stats_snapshot(evidence),
            risk_warnings=list(evidence.deterministic_warnings),
            evidence_quality=evidence.evidence_quality,
            reassessment_conditions=reassessment,
            wait_reassessment_deadline_utc=None,
            provider=provider_name,
            model=model_name,
            model_version=model_name,
            is_mocked=is_mocked,
            validation_failures=list(validation_failures or [fail_closed_reason]),
            fail_closed_reason=fail_closed_reason,
            evidence_fingerprint=evidence.evidence_fingerprint,
            evidence_snapshot=evidence.model_dump(mode="json"),
        )
