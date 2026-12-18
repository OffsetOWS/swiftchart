"""Strict Pydantic schemas separating deterministic quantitative evidence from LLM interpretation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

DECISION_SCHEMA_VERSION = "swift-ai-decision-v1"

DecisionAction = Literal["ENTER", "WAIT", "REDUCE", "REJECT", "ABSTAIN"]
EvidenceQuality = Literal["HIGH", "MEDIUM", "LOW", "INSUFFICIENT"]
CounterfactualVerdict = Literal[
    "AVOIDED_LOSS",
    "MISSED_WIN",
    "BREAKEVEN",
    "NO_ENTRY",
    "UNRESOLVED",
    "PENDING",
]


class TradeLevels(BaseModel):
    """Immutable snapshot of original SwiftChart trade levels (never modifiable by LLM)."""

    model_config = ConfigDict(frozen=True)

    entry_zone_low: float
    entry_zone_high: float
    entry_midpoint: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    rr1: float | None = None
    rr2: float | None = None


class SignalInput(BaseModel):
    """Genuine SwiftChart signal payload accepted for decision evaluation."""

    signal_id: str = Field(..., min_length=1, max_length=160)
    opportunity_key: str | None = Field(default=None, max_length=200)
    symbol: str = Field(..., min_length=2, max_length=40)
    timeframe: str = Field(default="4h", min_length=1, max_length=12)
    exchange: str = Field(default="hyperliquid", max_length=32)
    direction: Literal["LONG", "SHORT"]
    setup_family: str | None = None
    market_regime: str | None = None
    strategy_version: str = Field(default="v1", max_length=120)
    confidence_score: float = Field(..., ge=0.0, le=100.0)
    entry_status: str = Field(default="READY", max_length=40)
    strategy_decision: str = Field(default="TRADE", max_length=40)
    entry_zone_low: float = Field(..., gt=0.0)
    entry_zone_high: float = Field(..., gt=0.0)
    stop_loss: float = Field(..., gt=0.0)
    take_profit_1: float = Field(..., gt=0.0)
    take_profit_2: float = Field(..., gt=0.0)
    decision_at: str = Field(..., description="UTC ISO-8601 decision timestamp.")
    created_at: str | None = None
    executable_at: str | None = None
    delivered_at: str | None = None
    entry_delay_h: float | None = None
    reason: str = Field(default="", max_length=1000)

    # Optional pre-extracted point-in-time market context (used when scanner bars aren't passed)
    btc_5d_return: float | None = None
    btc_24h_return: float | None = None
    atr_percentile: float | None = None
    same_direction_24h_signals: int | None = None
    same_direction_open_exposure: int | None = None
    btc_correlation_30bar: float | None = None

    @field_validator("direction", mode="before")
    @classmethod
    def _norm_direction(cls, value: Any) -> str:
        text = str(value or "").strip().upper()
        if text in {"LONG", "BUY"}:
            return "LONG"
        if text in {"SHORT", "SELL"}:
            return "SHORT"
        raise ValueError(f"Unsupported direction: {value!r}")

    @field_validator("symbol", mode="before")
    @classmethod
    def _norm_symbol(cls, value: Any) -> str:
        return str(value or "").strip().upper()

    @field_validator("timeframe", mode="before")
    @classmethod
    def _norm_timeframe(cls, value: Any) -> str:
        return str(value or "4h").strip().lower()


class ComparableSetupSummary(BaseModel):
    """Point-in-time summary of comparable historical winning and losing setups."""

    total_matched: int = 0
    filled_count: int = 0
    unfilled_count: int = 0
    winning_count: int = 0
    losing_count: int = 0
    avg_winning_net_r: float | None = None
    avg_losing_net_r: float | None = None
    best_net_r: float | None = None
    worst_net_r: float | None = None
    median_win_hold_h: float | None = None
    median_loss_hold_h: float | None = None
    sample_winning_ids: list[int] = Field(default_factory=list)
    sample_losing_ids: list[int] = Field(default_factory=list)


class ExecutionCostProfile(BaseModel):
    """Deterministic entry timing and execution cost assessment."""

    entry_status: str
    entry_delay_h: float | None = None
    risk_distance_pct: float | None = None
    roundtrip_cost_bps: float
    estimated_cost_r: float | None = None
    cost_drag_warning: str | None = None
    timing_warning: str | None = None


class DeterministicEvidencePacket(BaseModel):
    """All quantitative metrics computed deterministically before LLM invocation."""

    signal_id: str
    opportunity_key: str | None = None
    symbol: str
    timeframe: str
    direction: Literal["LONG", "SHORT"]
    strategy_version: str
    decision_at: str
    effective_cutoff_utc: str
    geometry_valid: bool
    geometry_issues: list[str] = Field(default_factory=list)
    trade_levels: TradeLevels

    historical_status: Literal["SUFFICIENT", "INSUFFICIENT_EVIDENCE"]
    matched_cohort: str
    matched_level: int | None = None
    matched_level_name: str | None = None
    denominators: dict[str, int] = Field(default_factory=dict)
    historical_metrics: dict[str, Any] | None = None
    historical_limitations: list[str] = Field(default_factory=list)
    comparable_setups: ComparableSetupSummary = Field(default_factory=ComparableSetupSummary)

    market_context: dict[str, Any] = Field(default_factory=dict)
    execution_profile: ExecutionCostProfile

    supporting_evidence: list[str] = Field(default_factory=list)
    contradicting_evidence: list[str] = Field(default_factory=list)
    deterministic_warnings: list[str] = Field(default_factory=list)
    evidence_quality: EvidenceQuality
    evidence_fingerprint: str


class LLMInterpretation(BaseModel):
    """Strictly constrained LLM output schema.

    Contains NO price, stop, target, leverage, or statistics fields so the model
    cannot invent numbers, alter trade levels, or increase risk.
    """

    action: DecisionAction
    size_multiplier: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="1.0 for ENTER, 0.25-0.75 for REDUCE, 0.0 for WAIT/REJECT/ABSTAIN. Never > 1.0.",
    )
    rationale: str = Field(..., min_length=15, max_length=1200)
    risk_warnings: list[str] = Field(default_factory=list, max_length=8)
    reassessment_conditions: list[str] = Field(default_factory=list, max_length=6)
    reassessment_deadline_hours: int | None = Field(
        default=None,
        ge=1,
        le=48,
        description="Required when action == 'WAIT' (1 to 48 hours from decision_at); null otherwise.",
    )


class ProviderCallTelemetry(BaseModel):
    """Sanitized runtime telemetry for every model invocation."""

    model_version: str
    latency_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class DecisionRecord(BaseModel):
    """Final persisted Swift AI decision combining deterministic stats and validated interpretation."""

    schema_version: str = DECISION_SCHEMA_VERSION
    decision_id: str
    signal_id: str
    opportunity_key: str | None = None
    symbol: str
    timeframe: str
    direction: Literal["LONG", "SHORT"]
    strategy_version: str
    decision_at: str
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    action: DecisionAction
    size_multiplier: float = Field(..., ge=0.0, le=1.0)
    original_trade_levels: TradeLevels
    rationale: str
    supporting_statistics: dict[str, Any] = Field(default_factory=dict)
    risk_warnings: list[str] = Field(default_factory=list)
    evidence_quality: EvidenceQuality
    reassessment_conditions: list[str] = Field(default_factory=list)
    wait_reassessment_deadline_utc: str | None = None

    provider: str
    model: str
    model_version: str | None = None
    is_mocked: bool = False
    latency_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    validation_failures: list[str] = Field(default_factory=list)
    fail_closed_reason: str | None = None
    evidence_fingerprint: str
    evidence_snapshot: dict[str, Any] = Field(default_factory=dict)


class CounterfactualOutcome(BaseModel):
    """Post-hoc outcome tracking for skipped/non-entered decisions (WAIT, REJECT, ABSTAIN)."""

    decision_id: str
    signal_id: str
    opportunity_key: str | None = None
    decision_action: DecisionAction
    evaluated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    evaluation_source: Literal["replay_crypto", "verified_ledger_outcome"]
    rule_version: str
    status: str
    result: str
    pnl_r_multiple: float | None = None
    net_r: float | None = None
    mfe_r: float | None = None
    mae_r: float | None = None
    candles_to_resolution: int | None = None
    counterfactual_verdict: CounterfactualVerdict
    tracking_evidence: dict[str, Any] = Field(default_factory=dict)
