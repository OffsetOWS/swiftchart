from __future__ import annotations

from dataclasses import dataclass

from execution_bot.config import ExecutionSettings
from execution_bot.indicators import recent_swing_high, recent_swing_low
from execution_bot.market_filter import atr_multiplier
from execution_bot.models import Candle, ExecutionPlan, SignalIn, SignalSide, TradeMode

HARD_MAX_DYNAMIC_LEVERAGE = 3
ALLOWED_DYNAMIC_LEVERAGES = (1, 2, 3)
MARGIN_RESERVE_FACTOR = 0.90  # Keep 10% free-margin safety buffer
CONSERVATIVE_MMR = 0.025  # Conservative maintenance margin + fee buffer for 1x-3x tier


@dataclass(frozen=True)
class DynamicLeverageResult:
    leverage: int
    required_margin: float
    est_liq_distance_pct: float
    reason: str


def select_dynamic_leverage(
    *,
    account_balance: float,
    notional_value: float,
    entry_price: float,
    stop_distance: float,
    atr_percent: float,
    available_margin: float | None = None,
    total_open_exposure: float = 0.0,
    max_leverage_cap: float = HARD_MAX_DYNAMIC_LEVERAGE,
    asset_max_leverage: int | None = None,
) -> DynamicLeverageResult:
    """Deterministically select the lowest safe leverage in {1, 2, 3} for a risk-sized position.

    Never increases position size; rejects trade (ValueError) if no leverage in {1, 2, 3} is safe.
    """
    if account_balance <= 0 or notional_value <= 0 or entry_price <= 0 or stop_distance <= 0:
        raise ValueError("Invalid inputs for dynamic leverage selection.")

    hard_cap = min(
        HARD_MAX_DYNAMIC_LEVERAGE,
        max(1, int(max_leverage_cap)),
        max(1, int(asset_max_leverage)) if asset_max_leverage is not None else HARD_MAX_DYNAMIC_LEVERAGE,
    )

    # Volatility ceiling: high ATR restricts maximum allowable leverage
    if atr_percent >= 4.0:
        vol_cap = 1
    elif atr_percent >= 2.5:
        vol_cap = 2
    else:
        vol_cap = HARD_MAX_DYNAMIC_LEVERAGE

    effective_max = min(hard_cap, vol_cap)

    # Total portfolio exposure ceiling: projected exposure across all open positions cannot exceed hard_cap * equity
    projected_total_exposure = max(0.0, float(total_open_exposure)) + notional_value
    if projected_total_exposure > account_balance * hard_cap + 1e-6:
        raise ValueError(
            f"No safe leverage available: projected portfolio exposure ${projected_total_exposure:,.2f} "
            f"exceeds {hard_cap}x equity cap (${account_balance * hard_cap:,.2f})."
        )

    eff_available_margin = (
        float(available_margin)
        if available_margin is not None
        else max(0.0, account_balance - max(0.0, float(total_open_exposure)))
    )
    if eff_available_margin <= 0:
        raise ValueError("No safe leverage available: available margin is zero or negative.")

    usable_margin = eff_available_margin * MARGIN_RESERVE_FACTOR
    stop_distance_pct = (stop_distance / entry_price) * 100.0
    min_required_liq_buffer_pct = max(stop_distance_pct * 3.0, max(0.0, atr_percent) * 4.0, 15.0)

    rejection_reasons: list[str] = []
    for lev in ALLOWED_DYNAMIC_LEVERAGES:
        if lev > effective_max:
            rejection_reasons.append(f"{lev}x blocked by cap (max={effective_max}x, atr={atr_percent:.2f}%)")
            continue
        req_margin = notional_value / lev
        if req_margin > usable_margin:
            rejection_reasons.append(
                f"{lev}x insufficient margin (need ${req_margin:,.2f} > usable ${usable_margin:,.2f})"
            )
            continue
        est_liq_dist_pct = ((1.0 / lev) - CONSERVATIVE_MMR) * 100.0
        if est_liq_dist_pct < min_required_liq_buffer_pct:
            rejection_reasons.append(
                f"{lev}x fails liquidation buffer ({est_liq_dist_pct:.1f}% < {min_required_liq_buffer_pct:.1f}%)"
            )
            continue
        return DynamicLeverageResult(
            leverage=lev,
            required_margin=round(req_margin, 2),
            est_liq_distance_pct=round(est_liq_dist_pct, 2),
            reason=(
                f"Selected {lev}x (lowest safe in 1x-{effective_max}x; margin ${req_margin:,.2f}/"
                f"${usable_margin:,.2f} usable, liq buffer {est_liq_dist_pct:.1f}% >= {min_required_liq_buffer_pct:.1f}%)"
            ),
        )

    raise ValueError(f"No safe leverage available in 1x-{hard_cap}x: " + "; ".join(rejection_reasons))


def risk_percent_for_signal(confidence: float, consecutive_losses: int, settings: ExecutionSettings) -> float:
    risk_percent = settings.base_risk_percent
    if confidence >= 90:
        risk_percent = min(settings.max_risk_percent, max(risk_percent, 3))
    if confidence >= 95:
        risk_percent = min(settings.max_risk_percent, max(risk_percent, 5))
    if consecutive_losses >= 3:
        risk_percent *= 0.5
    return min(risk_percent, settings.max_risk_percent)


def structure_stop(signal: SignalIn, candles: list[Candle], atr_value: float) -> tuple[float, float]:
    buffer = atr_value * 0.15
    if signal.side == SignalSide.buy:
        level = recent_swing_low(candles)
        return level - buffer, level
    level = recent_swing_high(candles)
    return level + buffer, level


def atr_stop(signal: SignalIn, atr_value: float, atr_percent: float) -> float:
    distance = atr_value * atr_multiplier(atr_percent)
    if signal.side == SignalSide.buy:
        return signal.entry - distance
    return signal.entry + distance


def safer_stop(signal: SignalIn, atr_based_stop: float, structure_based_stop: float) -> float:
    if signal.side == SignalSide.buy:
        return min(atr_based_stop, structure_based_stop)
    return max(atr_based_stop, structure_based_stop)


def take_profit_levels(
    signal: SignalIn,
    stop_distance: float,
    *,
    tp_profile: str = "staggered_1_2_3r",
) -> list[dict[str, float]]:
    direction = 1 if signal.side == SignalSide.buy else -1
    if tp_profile == "single_3r":
        return [
            {"target": signal.entry + direction * stop_distance * 3, "r_multiple": 3, "close_percent": 100},
        ]
    return [
        {"target": signal.entry + direction * stop_distance * 1, "r_multiple": 1, "close_percent": 40},
        {"target": signal.entry + direction * stop_distance * 2, "r_multiple": 2, "close_percent": 30},
        {"target": signal.entry + direction * stop_distance * 3, "r_multiple": 3, "close_percent": 30},
    ]


def build_execution_plan(
    signal: SignalIn,
    candles: list[Candle],
    account_balance: float,
    consecutive_losses: int,
    open_exposure: float,
    atr_value: float,
    atr_percent: float,
    market_condition: str,
    settings: ExecutionSettings,
    base_risk_percent: float | None = None,
    *,
    tp_profile: str = "staggered_1_2_3r",
    size_multiplier: float = 1.0,
    available_margin: float | None = None,
    total_open_exposure: float = 0.0,
    dynamic_leverage: bool = False,
    asset_max_leverage: int | None = None,
) -> ExecutionPlan:
    if base_risk_percent is not None:
        settings = settings.model_copy(update={"base_risk_percent": base_risk_percent})
    # Strict safety cap: modulation may ONLY reduce risk (0 < mult <= 1.0), never increase it
    bounded_mult = max(0.0, min(1.0, float(size_multiplier)))
    if bounded_mult <= 0.0:
        raise ValueError("Position size multiplier is zero; trade skipped.")
    risk_percent = risk_percent_for_signal(signal.confidence, consecutive_losses, settings) * bounded_mult
    atr_based_stop = atr_stop(signal, atr_value, atr_percent)
    structure_based_stop, structure_level = structure_stop(signal, candles, atr_value)
    stop_loss = safer_stop(signal, atr_based_stop, structure_based_stop)
    stop_distance = abs(signal.entry - stop_loss)
    if stop_distance <= 0:
        raise ValueError("Stop distance must be positive.")

    risk_amount = account_balance * (risk_percent / 100)
    position_size = risk_amount / stop_distance
    notional_value = position_size * signal.entry

    notes: list[str] = []
    if dynamic_leverage:
        # Dynamic 1x-3x leverage for Swift AI on Hyperliquid Testnet:
        # Position size is strictly fixed by risk budget & stop distance; leverage never inflates size.
        dyn = select_dynamic_leverage(
            account_balance=account_balance,
            notional_value=notional_value,
            entry_price=signal.entry,
            stop_distance=stop_distance,
            atr_percent=atr_percent,
            available_margin=available_margin,
            total_open_exposure=max(open_exposure, total_open_exposure),
            max_leverage_cap=min(HARD_MAX_DYNAMIC_LEVERAGE, settings.max_leverage),
            asset_max_leverage=asset_max_leverage,
        )
        leverage = float(dyn.leverage)
        required_margin = dyn.required_margin
        leverage_reason = dyn.reason
        notes.append(dyn.reason)
    else:
        max_notional_by_leverage = account_balance * settings.max_leverage
        max_notional_by_coin = account_balance * (settings.max_exposure_per_coin_percent / 100)
        available_coin_notional = max(0, max_notional_by_coin - open_exposure)
        allowed_notional = min(max_notional_by_leverage, available_coin_notional)
        if allowed_notional <= 0:
            raise ValueError("Maximum exposure for this coin is already reached.")

        if notional_value > allowed_notional:
            notional_value = allowed_notional
            position_size = notional_value / signal.entry
            risk_amount = position_size * stop_distance
            risk_percent = (risk_amount / account_balance) * 100 if account_balance else 0
            notes.append("Position size reduced to stay within leverage/exposure limits.")

        leverage = max(1.0, min(settings.max_leverage, notional_value / account_balance if account_balance else 1))
        required_margin = round(notional_value / leverage, 2) if leverage > 0 else round(notional_value, 2)
        leverage_reason = f"Legacy leverage {leverage:.2f}x"

    return ExecutionPlan(
        signal=signal,
        portfolio_id=signal.portfolio_id or "default",
        symbol=f"{signal.pair}{settings.execution_quote_asset}" if not signal.pair.endswith(settings.execution_quote_asset) else signal.pair,
        side=signal.side,
        entry=signal.entry,
        stop_loss=stop_loss,
        stop_distance=stop_distance,
        atr=atr_value,
        atr_percent=atr_percent,
        structure_level=structure_level,
        risk_percent=risk_percent,
        risk_amount=risk_amount,
        position_size=position_size,
        notional_value=notional_value,
        leverage=leverage,
        required_margin=required_margin,
        leverage_reason=leverage_reason,
        take_profits=take_profit_levels(signal, stop_distance, tp_profile=tp_profile),
        market_condition=market_condition,
        mode=TradeMode.live if settings.live_enabled else TradeMode.paper,
        notes=notes,
    )
