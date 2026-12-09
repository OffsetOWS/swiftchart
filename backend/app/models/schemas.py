from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.utils.opportunities import SetupFamily


Direction = Literal["Long", "Short"]
TradeHistoryStatus = Literal[
    "PENDING",
    "OPEN",
    "ENTRY_TRIGGERED",
    "TP1_HIT",
    "TP2_HIT",
    "SL_HIT",
    "EXPIRED",
    "INVALIDATED",
    "AMBIGUOUS",
    "CLOSED_AFTER_TP1",
    "BREAK_EVEN",
    "PARTIAL_WIN",
    "PARTIAL_LOSS",
    "UNRESOLVED",
    "EXPIRED_POSITION",
    "EXPIRED_RUNNER",
    "TIME_EXIT",
]
TradeHistoryResult = Literal["WIN", "PARTIAL_WIN", "PARTIAL_LOSS", "LOSS", "NO_ENTRY", "BREAK_EVEN", "AMBIGUOUS", "OPEN", "UNRESOLVED"]
MarketCondition = Literal[
    "RANGE_BOUND",
    "TRENDING_UP",
    "TRENDING_DOWN",
    "BREAKOUT",
    "BREAKDOWN",
    "CHOP",
    "TRANSITION_TO_BULLISH",
    "TRANSITION_TO_BEARISH",
    "NO_TRADE",
    "Trending up",
    "Trending down",
    "Range-bound",
    "Breakout",
    "Breakdown",
    "No-trade zone",
]
MarketRegimeType = Literal[
    "RANGE_BOUND",
    "TRENDING_UP",
    "TRENDING_DOWN",
    "BREAKOUT",
    "BREAKDOWN",
    "CHOP",
    "TRANSITION_TO_BULLISH",
    "TRANSITION_TO_BEARISH",
]
MarketRegimeLabel = str
TrendAlignment = Literal["with-trend", "counter-trend", "range-trade"]
MoveMaturity = Literal["Early", "Mid-Trend", "Extended", "Exhausted"]
ExhaustionRisk = Literal["Low", "Medium", "High"]
EntryStatus = Literal["READY", "WAIT_FOR_RETEST", "REJECTED_EXHAUSTED"]
PendingSetupStatus = Literal[
    "WATCHING",
    "WAITING_FOR_RETEST",
    "UNCONFIRMED_SWEEP",
    "NEEDS_TRIGGER",
    "CONTINUATION_WATCH",
]
GenLayerDecision = Literal["APPROVE", "REJECT", "WAIT", "REDUCE_SIZE"]
GenLayerRiskLevel = Literal["Low", "Medium", "High"]
GenLayerPaperExecutionStatus = Literal["NOT_EXECUTED", "PAPER_EXECUTED"]
StrategyEdgeStatus = Literal["VALIDATED", "EXPERIMENTAL", "UNVALIDATED", "DISABLED"]
StrategyDecision = Literal["TRADE", "SHADOW", "NO_TRADE", "WAIT_FOR_RETEST"]
EntryQualityStatus = Literal["PASS", "WAIT_FOR_RETEST", "REJECTED", "UNKNOWN"]
OutcomeTrackingMode = Literal["PRODUCTION", "SHADOW", "NONE"]


class Candle(BaseModel):
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


class Zone(BaseModel):
    type: Literal["support", "resistance"]
    lower: float
    upper: float
    strength: float
    touches: int
    lower_bound: float | None = None
    upper_bound: float | None = None
    strength_score: float | None = None
    last_reaction_time: datetime | None = None
    role: Literal["SUPPORT", "RESISTANCE"] | None = None


class LiquiditySweep(BaseModel):
    direction: Literal["bullish", "bearish"]
    swept_level: float
    candle_time: datetime
    reclaim_price: float
    strength: float
    sweep_direction: Literal["bullish", "bearish"] | None = None
    confirmation_status: Literal["confirmed", "unconfirmed"] = "confirmed"
    sweep_quality_score: float | None = None


class RiskSettings(BaseModel):
    account_size: float = Field(default=10_000, gt=0)
    risk_per_trade_pct: float = Field(default=1.0, gt=0, le=20)
    max_open_trades: int = Field(default=3, ge=1)
    min_rr: float = Field(default=2.0, gt=0)
    preferred_timeframe: str = "4h"


class TradeIdea(BaseModel):
    symbol: str
    timeframe: str
    exchange: str
    source: str | None = None
    direction: Direction
    market_regime: MarketCondition | None = None
    higher_timeframe_bias: Literal["HTF_BULLISH", "HTF_BEARISH", "HTF_NEUTRAL"] = "HTF_NEUTRAL"
    setup_grade: str | None = None
    setup_score: float | None = None
    entry_zone: tuple[float, float]
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    risk_reward_ratio: float
    reason: str
    confidence_score: float
    invalid_condition: str
    warning: str = "Not financial advice. Manage risk."
    score_evaluation: dict | None = Field(default=None, exclude=True)
    market_volume_24h: float | None = None
    price_decimals: int | None = None
    history_created_at: datetime | None = None
    tracking_deadline: datetime | None = None
    rank_score: float = 0
    position_size_units: float | None = None
    risk_amount: float | None = None
    regime_score: float | None = None
    regime_label: MarketRegimeLabel | None = None
    regime_type: MarketRegimeType | None = None
    regime_confidence_score: float | None = None
    regime_structure: str | None = None
    regime_trade_decision: str | None = None
    is_regime_transition: bool = False
    regime_bias: str | None = None
    regime_updated_at: datetime | None = None
    trend_alignment: TrendAlignment | None = None
    regime_confidence_adjustment: float = 0
    reversal_confirmations: list[str] = Field(default_factory=list)
    regime_explanation: str | None = None
    move_maturity: MoveMaturity = "Early"
    exhaustion_risk: ExhaustionRisk = "Low"
    entry_status: EntryStatus = "READY"
    downgraded_reasons: list[str] = Field(default_factory=list)
    signal_candle_time: datetime | None = None
    setup_family: SetupFamily | None = None
    strategy_version: str | None = None
    edge_status: StrategyEdgeStatus | None = None
    strategy_decision: StrategyDecision | None = None
    v2_decision_reason: str | None = None
    regime_confidence: float | None = None
    entry_quality_status: EntryQualityStatus | None = None
    entry_quality_score: float | None = None
    entry_quality_reason: str | None = None
    outcome_tracking_mode: OutcomeTrackingMode | None = None
    v2_evaluated_at: datetime | None = None
    opportunity_key: str | None = None
    retest_confirmed_at: datetime | None = None
    executable_at: datetime | None = None
    signal_candle_high: float | None = None
    signal_candle_low: float | None = None
    signal_candle_close: float | None = None
    production_rule_accepted: bool | None = None
    strict_trend_short_eligible: bool | None = None
    strict_trigger_type: str | None = None
    strict_confirmation_type: str | None = None
    strict_trigger_candle_time: datetime | None = None
    strict_trigger_candle_completed: bool | None = None
    quantitative_evidence: dict[str, Any] | None = None


class PendingSetup(BaseModel):
    symbol: str
    direction: Direction
    regime: str
    status: PendingSetupStatus
    reason: str
    price: float
    entry_zone: tuple[float, float]
    invalidation_level: float
    nearest_support: tuple[float, float] | None = None
    nearest_resistance: tuple[float, float] | None = None
    price_position: float | None = None
    trigger_hints: list[str] = Field(default_factory=list)
    confirmation_needed: list[str] = Field(default_factory=list)
    estimated_rr: float | None = None
    score_preview: float
    timeframe: str
    exchange: str
    created_at: datetime
    setup_family: SetupFamily | None = None
    strategy_version: str | None = None
    edge_status: StrategyEdgeStatus | None = None
    strategy_decision: StrategyDecision | None = None
    opportunity_key: str | None = None
    signal_candle_time: datetime | None = None


class GenLayerSignalPayload(BaseModel):
    symbol: str
    side: Literal["BUY", "SELL"]
    timeframe: str
    entry: float
    entry_zone: tuple[float, float]
    stop_loss: float
    take_profits: list[float]
    risk_to_reward: float
    setup_score: float | None = None
    market_regime: str | None = None
    htf_bias: str | None = None
    volatility_info: dict[str, Any] = Field(default_factory=dict)
    reason: str
    invalidation_condition: str
    source: str
    exchange: str


class GenLayerValidationRequest(BaseModel):
    signal: TradeIdea


class GenLayerValidatorVote(BaseModel):
    validator: str
    vote: Literal["approve", "reject", "wait", "cautious"]
    confidence: float
    reason: str


class GenLayerValidationResult(BaseModel):
    id: int | None = None
    signal: GenLayerSignalPayload
    decision: GenLayerDecision
    confidence_score: float
    risk_level: GenLayerRiskLevel
    validator_votes: list[GenLayerValidatorVote]
    reasoning: str
    recommended_position_size: float
    warning_flags: list[str] = Field(default_factory=list)
    paper_execution_status: GenLayerPaperExecutionStatus = "NOT_EXECUTED"
    final_trade_outcome: str | None = None
    created_at: datetime | None = None


class MarketRegimeSnapshot(BaseModel):
    score: float
    label: MarketRegimeLabel
    regime_type: MarketRegimeType
    confidence_score: float
    confidence_breakdown: dict[str, float] = Field(default_factory=dict)
    structure: str = "Unknown"
    is_transition: bool = False
    trade_decision: Literal["TRADE_ALLOWED", "WAIT", "NO_TRADE"] = "NO_TRADE"
    bias: str
    long_bias: str
    short_bias: str
    bias_reason: str = ""
    bias_flip_trigger: str | None = None
    updated_at: datetime
    components: dict[str, bool | float | str | None] = Field(default_factory=dict)
    explanation: str = ""


class SignalReview(BaseModel):
    score_evaluation: dict | None = Field(default=None, exclude=True)
    symbol: str
    timeframe: str
    exchange: str
    direction: Direction
    accepted: bool
    reason: str
    base_score: float | None = None
    adjusted_score: float | None = None
    confidence_adjustment: float = 0
    regime_score: float
    regime_label: MarketRegimeLabel
    trend_alignment: TrendAlignment
    reversal_confirmations: list[str] = Field(default_factory=list)


class AnalysisResponse(BaseModel):
    symbol: str
    timeframe: str
    exchange: str
    current_price: float
    market_condition: MarketCondition
    support_zones: list[Zone]
    resistance_zones: list[Zone]
    liquidity_sweeps: list[LiquiditySweep]
    trade_ideas: list[TradeIdea]
    warning: str | None = None
    higher_timeframe_bias: Literal["HTF_BULLISH", "HTF_BEARISH", "HTF_NEUTRAL"] = "HTF_NEUTRAL"
    no_trade_reason: str | None = None
    market_regime_data: MarketRegimeSnapshot | None = None
    rejected_signals: list[SignalReview] = Field(default_factory=list)


class Market(BaseModel):
    symbol: str
    base_asset: str
    quote_asset: str
    exchange: str


class PaperTradeCreate(BaseModel):
    signal_id: str = Field(..., min_length=8, max_length=240)
    user_id: str | None = None
    symbol: str
    timeframe: str
    exchange: str = "hyperliquid"
    direction: Direction
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    size: float
    risk_reward: float | None = None
    setup_score: float | None = None
    confidence: float | None = None
    market_bias: str | None = None
    notes: str | None = None


class PaperTrade(PaperTradeCreate):
    gross_r_multiple: float | None = None
    fee_r_multiple: float | None = None
    funding_r_multiple: float | None = None
    net_r_multiple: float | None = None
    cost_basis: str | None = None
    cost_status: str = "UNKNOWN"
    id: int
    user_id: str | None = None
    status: Literal["taken", "open", "tp_hit", "sl_hit", "closed"] = "taken"
    result: Literal["open", "win", "loss", "closed"] = "open"
    pnl: float | None = None
    created_at: datetime
    taken_at: datetime | None = None
    already_taken: bool = False
    source_signal_id: str | None = None
    lifecycle_status: str | None = None
    lifecycle_label: str | None = None
    lifecycle_result: str | None = None
    result_r: float | None = None
    latest_price: float | None = None
    latest_price_at: datetime | None = None
    activated_at: datetime | None = None
    tp1_hit_at: datetime | None = None
    tp2_hit_at: datetime | None = None
    stopped_at: datetime | None = None
    closed_at: datetime | None = None
    expires_at: datetime | None = None
    entry_low: float | None = None
    entry_high: float | None = None
    risk_reward_1: float | None = None
    market_session: str | None = None
    setup_reason: str | None = None


class TradeHistoryRecord(BaseModel):
    tracking_deadline: datetime | None = None
    market_volume_24h: float | None = None
    gross_r_multiple: float | None = None
    fee_r_multiple: float | None = None
    funding_r_multiple: float | None = None
    net_r_multiple: float | None = None
    cost_basis: str | None = None
    cost_status: str = "UNKNOWN"
    id: int
    symbol: str
    timeframe: str
    exchange: str
    direction: str
    market_regime: str | None = None
    higher_timeframe_bias: str | None = None
    setup_score: float | None = None
    setup_grade: str | None = None
    entry_zone_low: float
    entry_zone_high: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    risk_reward: float
    confidence: float
    reason: str
    invalidation: str
    created_at: datetime
    status: TradeHistoryStatus
    outcome_checked_at: datetime | None = None
    entry_triggered_at: datetime | None = None
    tp1_hit_at: datetime | None = None
    tp2_hit_at: datetime | None = None
    sl_hit_at: datetime | None = None
    expired_at: datetime | None = None
    closed_at: datetime | None = None
    result: TradeHistoryResult
    pnl_r_multiple: float | None = None
    candles_to_resolution: int | None = None
    lifecycle_events: str | None = None
    regime_score: float | None = None
    regime_label: str | None = None
    trend_alignment: str | None = None
    regime_confidence_adjustment: float | None = None
    reversal_confirmations: str | None = None
    regime_explanation: str | None = None
    signal_candle_time: datetime | None = None
    entry_status: EntryStatus | None = None
    setup_family: SetupFamily | None = None
    strategy_version: str | None = None
    edge_status: StrategyEdgeStatus | None = None
    strategy_decision: StrategyDecision | None = None
    v2_decision_reason: str | None = None
    regime_confidence: float | None = None
    entry_quality_status: EntryQualityStatus | None = None
    entry_quality_score: float | None = None
    entry_quality_reason: str | None = None
    outcome_tracking_mode: OutcomeTrackingMode | None = None
    v2_evaluated_at: datetime | None = None
    opportunity_key: str | None = None
    retest_confirmed_at: datetime | None = None
    executable_at: datetime | None = None
    production_rule_accepted: bool | None = None
    strict_trend_short_eligible: bool | None = None
    strict_trigger_type: str | None = None
    strict_confirmation_type: str | None = None
    strict_trigger_candle_time: datetime | None = None
    strict_trigger_candle_completed: bool | None = None
    quantitative_evidence: dict[str, Any] | None = None


class TradeStats(BaseModel):
    total_ideas: int
    detected_ideas: int = 0
    pending_retest_count: int = 0
    executable_ideas: int = 0
    completed_opportunities: int = 0
    entry_triggered_count: int
    win_count: int
    loss_count: int
    no_entry_count: int
    ambiguous_count: int
    open_count: int
    tp_hit_rate: float
    sl_hit_rate: float
    win_rate: float
    average_r_multiple: float
    average_candles_to_resolution: float
    expectancy_per_trade: float | None
    tp1_then_sl_count: int = 0
    tp1_then_tp2_count: int = 0
    tp1_then_expiry_count: int = 0
    break_even_count: int = 0
    partial_loss_count: int = 0
    best_setup_grade_performance: list[dict]
    best_timeframe_performance: list[dict]
    best_symbol_performance: list[dict]
    direction_performance: list[dict] = Field(default_factory=list)
    regime_performance: list[dict] = Field(default_factory=list)
    accepted_vs_rejected: list[dict] = Field(default_factory=list)
    counter_trend_performance: list[dict] = Field(default_factory=list)
    expectancy_by_regime: list[dict] = Field(default_factory=list)
    expectancy_by_setup_type: list[dict] = Field(default_factory=list)
    full_win_count: int = 0
    partial_win_count: int = 0
    time_exit_win_count: int = 0
    resolved_entered_count: int = 0
    entered_unresolved_count: int = 0
    legacy_unreplayed_count: int = 0
    expectancy_sample_count: int = 0
    expectancy_basis: str = "completed entered trades with known modeled costs"
    unresolved_count: int = 0
    cost_bps_per_side: float = 0
    costed_trade_count: int = 0
    gross_r_total: float = 0
    net_r_total: float | None = None
    average_net_r_multiple: float | None = None
    funding_unknown_count: int = 0
    funding_r_total: float = 0
    cost_basis: str = "modeled fees and historical funding rates valued at entry notional"


class TradeHistoryPage(BaseModel):
    records: list[TradeHistoryRecord]
    page: int
    limit: int
    total: int
    pages: int
    sort: Literal["asc", "desc"]
