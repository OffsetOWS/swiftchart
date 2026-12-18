from __future__ import annotations

from datetime import datetime, timezone

from execution_bot.config import get_execution_settings
from execution_bot.exchanges import get_execution_exchange
from execution_bot.market_filter import evaluate_market
from execution_bot.models import BotStatus, SignalDecision, SignalIn
from execution_bot.portfolios import get_portfolio_spec, normalize_portfolio_id
from execution_bot.risk import build_execution_plan
from execution_bot.safety import validate_market_prechecks, validate_plan_prechecks
from execution_bot.storage import (
    account_balance,
    claim_signal,
    close_trade,
    consecutive_losses,
    current_mtm_drawdown_percent,
    daily_pnl,
    get_status,
    is_duplicate,
    last_loss_closed_at,
    list_open_trades,
    log_event,
    open_exposure_for_symbol,
    open_risk_percent_total,
    open_trade_count,
    recent_event_count,
    record_mtm_snapshot,
    record_signal,
    record_trade,
    runtime_base_risk_percent,
    set_account_balance,
    set_status,
    update_trade_execution_details,
    weekly_pnl,
)


def _age_seconds(signal: SignalIn) -> float:
    created_at = signal.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - created_at).total_seconds()


def preflight_signal(signal: SignalIn) -> tuple[bool, str]:
    settings = get_execution_settings()
    pid = normalize_portfolio_id(signal.portfolio_id)
    spec = get_portfolio_spec(pid, settings)
    status = get_status(pid)
    balance = account_balance(pid)

    if status == BotStatus.killed:
        return False, f"Execution bot kill switch is active for portfolio {pid}."
    if status == BotStatus.paused:
        return False, f"Execution bot is paused for portfolio {pid}."
    if spec.require_btc_5d_aligned and signal.btc_5d_aligned is not True:
        return False, f"Portfolio {pid} requires BTC 5-day alignment (btc_5d_aligned=True)."
    if signal.confidence < settings.min_confidence_to_trade:
        return False, f"Confidence {signal.confidence} is below minimum {settings.min_confidence_to_trade}."
    if _age_seconds(signal) > settings.signal_ttl_seconds:
        return False, "Signal is expired."
    if is_duplicate(signal, settings.duplicate_window_seconds):
        return False, "Duplicate signal rejected."
    if open_trade_count(pid) >= spec.max_open_trades:
        return False, "Maximum open trades reached."

    # MTM drawdown suspension guard
    mtm_dd = current_mtm_drawdown_percent(pid)
    if mtm_dd >= spec.max_drawdown_percent:
        set_status(BotStatus.paused, pid)
        log_event("drawdown_suspended", {"portfolio_id": pid, "mtm_drawdown_percent": mtm_dd, "limit": spec.max_drawdown_percent}, portfolio_id=pid)
        return False, f"Portfolio {pid} suspended: MTM drawdown {mtm_dd:.2f}% reached limit {spec.max_drawdown_percent:.2f}%."

    # Cooldown after loss guard
    if settings.cooldown_after_loss_minutes > 0:
        last_loss = last_loss_closed_at(pid)
        if last_loss is not None:
            elapsed_min = (datetime.now(timezone.utc) - last_loss).total_seconds() / 60.0
            if elapsed_min < settings.cooldown_after_loss_minutes:
                return False, f"Loss cooldown active ({int(settings.cooldown_after_loss_minutes - elapsed_min)}m remaining)."

    daily_loss_limit = balance * spec.max_daily_loss_percent / 100
    weekly_loss_limit = balance * settings.max_weekly_loss_percent / 100
    if balance > 0 and daily_loss_limit > 0 and daily_pnl(pid) < -daily_loss_limit:
        return False, "Daily loss limit reached."
    if balance > 0 and weekly_loss_limit > 0 and weekly_pnl(pid) < -weekly_loss_limit:
        return False, "Weekly loss limit reached."
    if consecutive_losses(pid) >= settings.max_consecutive_losses:
        return False, f"{settings.max_consecutive_losses} consecutive losses reached; manual resume required."
    if recent_event_count("execution_error", settings.circuit_breaker_window_seconds) >= settings.circuit_breaker_max_failures:
        return False, "Execution circuit breaker is active after repeated recent failures."
    return True, "Preflight passed."


def _planning_balance(portfolio_id: str = "default") -> float:
    settings = get_execution_settings()
    balance = account_balance(portfolio_id)
    if balance > 0:
        return balance
    return settings.starting_balance


async def process_signal(signal: SignalIn) -> SignalDecision:
    settings = get_execution_settings()
    log_event("signal_received", signal.model_dump(mode="json"))
    passed, reason = preflight_signal(signal)
    if not passed:
        decision = SignalDecision(accepted=False, reason=reason, signal=signal)
        log_event("rejected_signal", {"pair": signal.pair, "reason": reason})
        record_signal(decision)
        await _notify(decision)
        return decision

    if not claim_signal(signal):
        reason = "Duplicate signal rejected."
        decision = SignalDecision(accepted=False, reason=reason, signal=signal)
        log_event("rejected_signal", {"pair": signal.pair, "reason": reason})
        record_signal(decision)
        await _notify(decision)
        return decision

    pid = normalize_portfolio_id(signal.portfolio_id)
    spec = get_portfolio_spec(pid, settings)
    symbol = f"{signal.pair}{settings.execution_quote_asset}" if not signal.pair.endswith(settings.execution_quote_asset) else signal.pair
    exchange = get_execution_exchange(settings.execution_exchange, portfolio_spec=spec)
    snapshot = await exchange.get_market_snapshot(symbol, signal.timeframe)
    precheck_reasons = validate_market_prechecks(signal, symbol, snapshot, settings)
    if precheck_reasons:
        reason = "; ".join(precheck_reasons)
        decision = SignalDecision(accepted=False, reason=reason, signal=signal)
        log_event("rejected_signal", {"pair": signal.pair, "reason": reason, "stage": "execution_precheck"}, portfolio_id=pid)
        record_signal(decision)
        await _notify(decision)
        return decision
    market = evaluate_market(snapshot, settings)
    if not market.allowed:
        decision = SignalDecision(
            accepted=False,
            reason="; ".join(market.reasons),
            signal=signal,
            metadata=market.model_dump(),
        )
        log_event("rejected_signal", {"pair": signal.pair, "reason": decision.reason, "market": market.model_dump()}, portfolio_id=pid)
        record_signal(decision)
        await _notify(decision)
        return decision

    size_mult = 1.0
    if spec.allow_ai_size_modulation and signal.ai_size_multiplier is not None:
        size_mult = max(0.0, min(1.0, float(signal.ai_size_multiplier)))
    tp_profile = signal.tp_profile or spec.tp_profile

    # Live Hyperliquid Testnet uses actual available account equity & margin for dynamic sizing (no artificial resets)
    planning_equity = _planning_balance(pid)
    available_margin: float | None = None
    live_exposure = 0.0
    if settings.live_enabled:
        summary = await exchange.account_summary() if hasattr(exchange, "account_summary") else {}
        live_equity = summary.get("balance") if isinstance(summary, dict) else None
        if live_equity is None:
            live_equity = await exchange.sync_account_balance()
        if live_equity is not None and float(live_equity) > 0:
            set_account_balance(float(live_equity), pid)
            planning_equity = float(live_equity)
        if isinstance(summary, dict):
            if summary.get("available_margin") is not None:
                available_margin = float(summary["available_margin"])
            live_exposure = float(summary.get("total_notional_exposure") or 0.0)

    db_open_trades = list_open_trades(100, portfolio_id=pid)
    db_total_exposure = sum(abs(float(t.get("notional_value") or 0.0)) for t in db_open_trades)
    use_dynamic_leverage = (
        pid != "default"
        and settings.execution_exchange.lower() == "hyperliquid"
        and settings.execution_network.lower() == "testnet"
    )

    try:
        plan = build_execution_plan(
            signal=signal,
            candles=snapshot.candles,
            account_balance=planning_equity,
            consecutive_losses=consecutive_losses(pid),
            open_exposure=open_exposure_for_symbol(symbol, pid),
            atr_value=market.atr_value,
            atr_percent=market.atr_percent,
            market_condition=market.condition,
            settings=settings,
            base_risk_percent=runtime_base_risk_percent(),
            tp_profile=tp_profile,
            size_multiplier=size_mult,
            available_margin=available_margin,
            total_open_exposure=max(db_total_exposure, live_exposure),
            dynamic_leverage=use_dynamic_leverage,
        )
    except ValueError as exc:
        decision = SignalDecision(accepted=False, reason=str(exc), signal=signal, metadata=market.model_dump())
        log_event("rejected_signal", {"pair": signal.pair, "reason": str(exc)}, portfolio_id=pid)
        record_signal(decision)
        await _notify(decision)
        return decision
    plan_precheck_reasons = validate_plan_prechecks(plan, settings)
    # Combined open-risk cap per portfolio
    current_open_risk = open_risk_percent_total(pid)
    if current_open_risk + plan.risk_percent > spec.max_combined_open_risk_percent:
        plan_precheck_reasons.append(
            f"Combined open risk {current_open_risk + plan.risk_percent:.2f}% exceeds max {spec.max_combined_open_risk_percent:.2f}%."
        )
    if plan_precheck_reasons:
        reason = "; ".join(plan_precheck_reasons)
        decision = SignalDecision(accepted=False, reason=reason, signal=signal, plan=plan, metadata=market.model_dump())
        log_event("rejected_signal", {"pair": signal.pair, "reason": reason, "notional_value": plan.notional_value, "risk_percent": plan.risk_percent}, portfolio_id=pid)
        record_signal(decision)
        await _notify(decision)
        return decision
    log_event(
        "trade_approved",
        {
            "pair": signal.pair,
            "symbol": symbol,
            "risk_percent": plan.risk_percent,
            "risk_amount": plan.risk_amount,
            "leverage": plan.leverage,
            "required_margin": plan.required_margin,
            "leverage_reason": plan.leverage_reason,
        },
        portfolio_id=pid,
    )
    try:
        log_event("order_sent", {"pair": signal.pair, "symbol": symbol, "side": plan.side.value, "size": plan.position_size}, portfolio_id=pid)
        order = await exchange.place_order(plan)
    except Exception as exc:
        decision = SignalDecision(accepted=False, reason=f"Order placement failed: {exc}", signal=signal, plan=plan, metadata=market.model_dump())
        log_event("execution_error", {"pair": signal.pair, "error": str(exc)}, portfolio_id=pid)
        record_signal(decision)
        await _notify(decision)
        return decision
    if order.get("status") == "emergency_closed":
        reason = "Protective stop failed verification; position was immediately emergency-closed."
        decision = SignalDecision(accepted=False, reason=reason, signal=signal, plan=plan, metadata={"order": order})
        log_event("emergency_stop_close", {"pair": signal.pair, "order": order}, portfolio_id=pid)
        record_signal(decision)
        await _notify(decision)
        return decision
    verification = order.get("verification") if isinstance(order.get("verification"), dict) else {}
    decision = SignalDecision(
        accepted=True,
        reason="Signal accepted and live execution verified." if verification.get("all_protection_active", True) else "Signal accepted, but protective order verification needs attention.",
        signal=signal,
        plan=plan,
        metadata={"order": order},
    )
    signal_key = record_signal(decision)
    trade_id = record_trade(signal_key, plan, order_id=order.get("id"))
    balance = await exchange.sync_account_balance()
    if balance is not None:
        set_account_balance(balance, pid)
    update_trade_execution_details(trade_id, order, balance=balance)
    if order.get("status") in {"filled", "accepted", "submitted", "paper"}:
        log_event("order_filled", {"order_id": order.get("id"), "fill_price": order.get("fill_price")}, trade_id=trade_id)
    if verification.get("stop_loss_active"):
        log_event("stop_placed", {"order_id": order.get("stop_order_id"), "stop_loss": plan.stop_loss}, trade_id=trade_id)
    if verification.get("tp_orders_active"):
        log_event("tp_placed", {"order_ids": order.get("tp_order_ids"), "take_profits": plan.take_profits}, trade_id=trade_id)
    if verification and not verification.get("all_protection_active"):
        log_event("execution_error", {"trade_id": trade_id, "reason": "Protective order verification failed.", "verification": verification}, trade_id=trade_id)
        await _notify_execution_event(
            "SwiftChart Execution Error",
            f"{plan.symbol} opened, but SL/TP verification is incomplete.\nTrade ID: {trade_id}\nCheck Hyperliquid immediately.",
            {"trade_id": trade_id, "verification": verification},
        )
    await _notify(decision)
    return decision


async def reconcile_portfolio_on_startup(portfolio_id: str = "default", *, exchange=None) -> dict:
    """Reconcile SQLite open trades against live exchange state on restart, updating MTM drawdown."""
    settings = get_execution_settings()
    pid = normalize_portfolio_id(portfolio_id)
    spec = get_portfolio_spec(pid, settings)
    ex = exchange or get_execution_exchange(settings.execution_exchange, portfolio_spec=spec)
    summary = await ex.account_summary()
    balance = summary.get("balance")
    unrealized = float(summary.get("unrealized_pnl") or 0.0)
    mtm_info = None
    if balance is not None and float(balance) > 0:
        set_account_balance(float(balance), pid)
        mtm_info = record_mtm_snapshot(float(balance) - unrealized, unrealized, pid)
        if mtm_info["drawdown_percent"] >= spec.max_drawdown_percent:
            set_status(BotStatus.paused, pid)
            log_event("drawdown_suspended", {"portfolio_id": pid, **mtm_info}, portfolio_id=pid)

    exchange_positions = {
        str(p.get("coin")).upper(): p for p in summary.get("positions", []) if abs(float(p.get("size") or 0)) > 0
    }
    db_trades = list_open_trades(100, portfolio_id=pid)
    db_coins = {str(t["symbol"]).upper().replace(settings.execution_quote_asset, "") for t in db_trades}

    orphaned = [p for coin, p in exchange_positions.items() if coin not in db_coins]
    if orphaned:
        log_event("orphaned_positions_detected", {"portfolio_id": pid, "positions": orphaned}, portfolio_id=pid)

    closed_ids: list[int] = []
    for trade in db_trades:
        symbol = str(trade["symbol"])
        coin = symbol.upper().replace(settings.execution_quote_asset, "")
        if coin in exchange_positions:
            continue
        created = datetime.fromisoformat(str(trade["created_at"]).replace("Z", "+00:00"))
        fills = await ex.recent_fills(symbol, int(created.timestamp() * 1000))
        if not fills:
            continue
        closed_pnl = sum(float(fill.get("closedPnl") or 0) for fill in fills)
        close_trade(int(trade["id"]), closed_pnl, balance=float(balance) if balance is not None else None)
        closed_ids.append(int(trade["id"]))
        log_event("reconciled_trade_closed", {"trade_id": trade["id"], "pnl": closed_pnl}, trade_id=int(trade["id"]), portfolio_id=pid)

    return {
        "portfolio_id": pid,
        "balance": balance,
        "mtm": mtm_info,
        "orphaned_positions": orphaned,
        "reconciled_closed_trade_ids": closed_ids,
    }


async def emergency_stop_portfolio(portfolio_id: str = "default", *, exchange=None) -> dict:
    """Kill portfolio, cancel all resting orders, and market-close all open exchange positions."""
    settings = get_execution_settings()
    pid = normalize_portfolio_id(portfolio_id)
    spec = get_portfolio_spec(pid, settings)
    set_status(BotStatus.killed, pid)
    ex = exchange or get_execution_exchange(settings.execution_exchange, portfolio_spec=spec)
    cancelled = await ex.cancel_open_orders() if hasattr(ex, "cancel_open_orders") else {"cancelled": 0}
    summary = await ex.account_summary()
    closed: list[dict] = []
    for pos in summary.get("positions", []):
        size = abs(float(pos.get("size") or 0))
        coin = str(pos.get("coin") or "")
        if size > 0 and coin:
            res = await ex.close_position(f"{coin}{settings.execution_quote_asset}", size)
            closed.append({"coin": coin, "size": size, "result": res})
    log_event("emergency_stop_executed", {"portfolio_id": pid, "cancelled": cancelled, "closed": closed}, portfolio_id=pid)
    return {"portfolio_id": pid, "status": "killed", "cancelled": cancelled, "closed_positions": closed}


async def sync_live_account_state(portfolio_id: str = "default") -> None:
    await reconcile_portfolio_on_startup(portfolio_id)


async def _notify(decision: SignalDecision) -> None:
    try:
        from execution_bot.telegram_bot import notify_signal_decision

        await notify_signal_decision(decision)
    except Exception:
        pass


async def _notify_execution_event(title: str, body: str, details: dict | None = None) -> None:
    try:
        from execution_bot.telegram_bot import notify_execution_event

        await notify_execution_event(title, body, details)
    except Exception:
        pass
