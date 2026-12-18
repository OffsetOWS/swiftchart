"""Phase 4B Autonomous Agent Orchestrator: Virtual Benchmarks (A/B/C/D_virtual) + Testnet Execution (D_live)."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from typing import Any

from execution_bot.models import BotStatus, SignalIn, SignalSide
import execution_bot.service as exec_service
import execution_bot.storage as exec_storage
from execution_bot.testnet_guard import validate_testnet_endpoint
from swift_ai.counterfactual import SKIPPED_ACTIONS, evaluate_counterfactual_replay
from swift_ai.discord_bot.embeds import (
    build_decision_embed,
    build_execution_embed,
    build_open_positions_embed,
    build_rejected_outcome_embed,
    build_risk_alert_embed,
    build_signal_embed,
)
from swift_ai.discord_bot.publisher import DiscordPublisher
from swift_ai.runtime.c2_engine import evaluate_c2_bar0_and_entry, evaluate_virtual_trade_bar
from swift_ai.runtime.config import Phase4BSettings
from swift_ai.runtime.state_store import RuntimeStateStore
from swift_ai.schemas import DecisionRecord, SignalInput
from swift_ai.service import SwiftAIDecisionService


class AutonomousAgentOrchestrator:
    """Coordinates signal ingestion, Swift AI evaluation, C2 delay, virtual benchmarks, D_live testnet, and Discord."""

    def __init__(
        self,
        settings: Phase4BSettings,
        *,
        decision_service: SwiftAIDecisionService,
        state_store: RuntimeStateStore | None = None,
        publisher: DiscordPublisher | None = None,
        exchange_override: Any = None,
    ) -> None:
        # Strict Hyperliquid Testnet-only check on boot
        validate_testnet_endpoint(settings.execution_network, settings.execution_hyperliquid_base_url)
        self.settings = settings
        self.decision_service = decision_service
        self.state_store = state_store or RuntimeStateStore(settings.runtime_db_path)
        self.publisher = publisher or DiscordPublisher(settings, self.state_store)
        self.exchange_override = exchange_override

    def _is_paper(self) -> bool:
        return self.settings.execution_mode != "live"

    async def on_incoming_signal(
        self,
        signal: SignalInput,
        *,
        btc_5d_aligned: bool | None = None,
    ) -> dict[str, Any]:
        """Ingest a SwiftChart signal: dedupe, open A virtual, run Swift AI for D, and enqueue C2 monitor."""
        # Infer BTC 5d alignment from signal returns if not explicitly passed
        aligned = btc_5d_aligned
        if aligned is None and signal.btc_5d_return is not None:
            sgn = 1.0 if signal.direction == "LONG" else -1.0
            aligned = (sgn * signal.btc_5d_return) > 0.0

        claimed = self.state_store.claim_processed_signal(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            direction=signal.direction,
            decision_at=signal.decision_at,
            btc_5d_aligned=aligned,
            payload=signal.model_dump(mode="json"),
        )
        if not claimed:
            return {"status": "duplicate_skipped", "signal_id": signal.signal_id}

        await self.publisher.publish("incoming_signals", build_signal_embed(signal, btc_5d_aligned=aligned))

        # 1. Portfolio A (virtual benchmark): immediate A1 midpoint entry
        mid = (signal.entry_zone_low + signal.entry_zone_high) / 2.0
        self.state_store.open_virtual_trade(
            portfolio_id="A",
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            direction=signal.direction,
            entry_price=mid,
            stop_loss=signal.stop_loss,
            tp1=signal.take_profit_1,
            tp2=signal.take_profit_2,
            tp_profile="staggered_1_2_3r",
            size_multiplier=1.0,
            risk_percent=self.settings.max_risk_per_trade_percent,
        )

        # 2. Portfolio D: Swift AI evaluation (strictly read-only, zero signing keys)
        decision: DecisionRecord = await self.decision_service.evaluate_signal(signal, persist=True)
        await self.publisher.publish("ai_decisions", build_decision_embed(decision))

        # Deterministic Strategy C gate: AI CANNOT override missing/opposed BTC 5-day alignment
        effective_d_action = decision.action
        effective_d_mult = min(1.0, max(0.0, float(decision.size_multiplier)))
        if aligned is not True and effective_d_action in {"ENTER", "REDUCE"}:
            effective_d_action = "REJECT"
            effective_d_mult = 0.0
            await self.publisher.publish(
                "risk_alerts",
                build_risk_alert_embed(
                    "Deterministic BTC Gate Override",
                    f"`{signal.symbol}` blocked for Portfolio D: BTC 5d alignment is `{aligned}`.",
                ),
            )

        if effective_d_action in SKIPPED_ACTIONS:
            await self.publisher.publish("rejected_trades", build_decision_embed(decision))

        # 3. Enqueue C2 delayed-entry monitor for B, C, D_virtual, D_live
        self.state_store.enqueue_c2_pending(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            direction=signal.direction,
            stop_loss=signal.stop_loss,
            btc_5d_aligned=bool(aligned is True),
            d_action=effective_d_action,
            d_size_multiplier=effective_d_mult,
            signal_payload=signal.model_dump(mode="json"),
        )

        return {
            "status": "queued_c2",
            "signal_id": signal.signal_id,
            "btc_5d_aligned": aligned,
            "d_decision": decision.action,
            "effective_d_action": effective_d_action,
            "effective_d_size_multiplier": effective_d_mult,
        }

    async def on_c2_bar0_closed(
        self,
        signal_id: str,
        *,
        bar0_high: float,
        bar0_low: float,
        bar1_open: float,
    ) -> dict[str, Any]:
        """Resolve a pending C2 signal after bar 0 closes; trigger B, C, D_virtual, and D_live if valid."""
        pending_list = [p for p in self.state_store.list_pending_c2() if p["signal_id"] == signal_id]
        if not pending_list:
            return {"status": "not_pending", "signal_id": signal_id}
        pending = pending_list[0]

        ev = evaluate_c2_bar0_and_entry(
            direction=pending["direction"],
            stop_loss=float(pending["stop_loss"]),
            bar0_high=bar0_high,
            bar0_low=bar0_low,
            bar1_open=bar1_open,
        )
        if ev.status != "TRIGGERED" or ev.entry_price is None or ev.tp_3r is None:
            self.state_store.update_c2_status(signal_id, status=ev.status, invalidation_reason=ev.reason)
            await self.publisher.publish(
                "rejected_trades",
                build_risk_alert_embed(
                    f"C2 Invalidated ({pending['symbol']})",
                    f"Signal `{signal_id}` invalidated during 4h delay: `{ev.reason}`.",
                ),
            )
            return {"status": ev.status, "reason": ev.reason, "signal_id": signal_id}

        self.state_store.update_c2_status(
            signal_id,
            status="TRIGGERED",
            entry_price=ev.entry_price,
            tp_3r=ev.tp_3r,
        )

        # Open Virtual Portfolio B (C2 + 3R)
        self.state_store.open_virtual_trade(
            portfolio_id="B",
            signal_id=signal_id,
            symbol=pending["symbol"],
            direction=pending["direction"],
            entry_price=ev.entry_price,
            stop_loss=float(pending["stop_loss"]),
            tp1=ev.tp_3r,
            tp2=ev.tp_3r,
            tp_profile="single_3r",
            size_multiplier=1.0,
            risk_percent=self.settings.max_risk_per_trade_percent,
        )

        # Open Virtual Portfolio C (C2 + BTC 5-day alignment)
        if int(pending["btc_5d_aligned"]) == 1:
            self.state_store.open_virtual_trade(
                portfolio_id="C",
                signal_id=signal_id,
                symbol=pending["symbol"],
                direction=pending["direction"],
                entry_price=ev.entry_price,
                stop_loss=float(pending["stop_loss"]),
                tp1=ev.tp_3r,
                tp2=ev.tp_3r,
                tp_profile="single_3r",
                size_multiplier=1.0,
                risk_percent=self.settings.max_risk_per_trade_percent,
            )

        # Portfolio D_virtual + D_live (Strategy C + Swift AI)
        d_live_result: dict[str, Any] = {"status": "skipped", "reason": f"d_action={pending['d_action']}"}
        if int(pending["btc_5d_aligned"]) == 1 and pending["d_action"] in {"ENTER", "REDUCE"}:
            mult = min(1.0, max(0.0, float(pending["d_size_multiplier"])))
            # Virtual mirror of D for execution/slippage comparison
            self.state_store.open_virtual_trade(
                portfolio_id="D_virtual",
                signal_id=signal_id,
                symbol=pending["symbol"],
                direction=pending["direction"],
                entry_price=ev.entry_price,
                stop_loss=float(pending["stop_loss"]),
                tp1=ev.tp_3r,
                tp2=ev.tp_3r,
                tp_profile="single_3r",
                size_multiplier=mult,
                risk_percent=round(self.settings.max_risk_per_trade_percent * mult, 4),
            )

            if not self.settings.autonomous_enabled:
                d_live_result = {"status": "disabled_by_default", "reason": "SWIFT_AI_AUTONOMOUS_ENABLED=false"}
            else:
                raw_sig = json.loads(pending["signal_json"])
                side = SignalSide.buy if pending["direction"] == "LONG" else SignalSide.sell
                exec_sig = SignalIn(
                    pair=pending["symbol"],
                    side=side,
                    entry=ev.entry_price,
                    confidence=float(raw_sig.get("confidence_score", 80.0)),
                    timeframe=str(raw_sig.get("timeframe", "4h")),
                    signal_id=f"c2-{signal_id}",
                    exchange="hyperliquid",
                    portfolio_id="D",
                    btc_5d_aligned=True,
                    ai_size_multiplier=mult,
                    tp_profile="single_3r",
                    reason=f"Swift AI Portfolio D ({pending['d_action']} {mult:.2f}x)",
                )
                decision = await exec_service.process_signal(exec_sig)
                order_meta = (decision.metadata or {}).get("order") or {}
                d_live_result = {
                    "accepted": decision.accepted,
                    "reason": decision.reason,
                    "status": order_meta.get("status", "accepted" if decision.accepted else "rejected"),
                    "entry": ev.entry_price,
                    "fill_price": order_meta.get("fill_price", ev.entry_price),
                    "stop_loss": float(pending["stop_loss"]),
                    "tp_3r": ev.tp_3r,
                    "risk_percent": decision.plan.risk_percent if decision.plan else 0.0,
                    "risk_amount": decision.plan.risk_amount if decision.plan else 0.0,
                    "leverage": order_meta.get("leverage", decision.plan.leverage if decision.plan else 0.0),
                    "required_margin": decision.plan.required_margin if decision.plan else 0.0,
                    "notional_value": decision.plan.notional_value if decision.plan else 0.0,
                    "size": order_meta.get("size", decision.plan.position_size if decision.plan else 0.0),
                    "leverage_verified": (order_meta.get("verification") or {}).get("leverage_verified"),
                    "stop_loss_active": (order_meta.get("verification") or {}).get("stop_loss_active"),
                }
                await self.publisher.publish(
                    "trade_execution",
                    build_execution_embed(
                        pending["symbol"], side.value, d_live_result["status"], d_live_result, paper_mode=self._is_paper()
                    ),
                )
                await self.refresh_live_positions_embed()

        return {
            "status": "TRIGGERED",
            "signal_id": signal_id,
            "entry_price": ev.entry_price,
            "tp_3r": ev.tp_3r,
            "d_live": d_live_result,
        }

    async def on_closed_bar(self, symbol: str, *, bar_high: float, bar_low: float) -> list[dict[str, Any]]:
        """Update virtual benchmarks (A/B/C/D_virtual) on each closed 4h bar."""
        closed_events: list[dict[str, Any]] = []
        for trade in self.state_store.list_virtual_trades(status="open"):
            if str(trade["symbol"]).upper() != symbol.upper():
                continue
            closed, exit_px, net_r, reason = evaluate_virtual_trade_bar(trade, bar_high=bar_high, bar_low=bar_low)
            if closed and exit_px is not None and net_r is not None and reason is not None:
                self.state_store.close_virtual_trade(int(trade["id"]), exit_price=exit_px, net_r=net_r, exit_reason=reason)
                closed_events.append({"portfolio_id": trade["portfolio_id"], "signal_id": trade["signal_id"], "net_r": net_r, "reason": reason})
        return closed_events

    async def resolve_rejected_opportunity(self, decision_id: str, candles: list[dict[str, Any]], *, as_of: str) -> dict[str, Any] | None:
        dec = self.decision_service.store.get_decision(decision_id)
        if dec is None or dec.action not in SKIPPED_ACTIONS:
            return None
        cf = evaluate_counterfactual_replay(dec, candles, as_of=as_of)
        self.decision_service.store.save_counterfactual(cf)
        await self.publisher.publish("rejected_trades", build_rejected_outcome_embed(dec, cf))
        return cf.model_dump(mode="json")

    async def recover_on_restart(self) -> dict[str, Any]:
        """Reload pending C2 entries and reconcile Portfolio D against Hyperliquid Testnet."""
        rec = await exec_service.reconcile_portfolio_on_startup("D", exchange=self.exchange_override)
        pending = self.state_store.list_pending_c2()
        await self.refresh_live_positions_embed()
        return {"reconciled": rec, "pending_c2_count": len(pending)}

    async def refresh_live_positions_embed(self) -> bool:
        st = self.get_status_summary()
        embed = build_open_positions_embed(
            st["open_positions"],
            balance=st["balance"],
            mtm_dd_pct=st["mtm_drawdown_percent"],
            status=st["status"],
        )
        return await self.publisher.upsert_live_positions(embed)

    async def pause(self) -> dict[str, str]:
        exec_storage.set_status(BotStatus.paused, "D")
        await self.refresh_live_positions_embed()
        return {"status": "paused"}

    async def resume(self) -> dict[str, str]:
        exec_storage.set_status(BotStatus.active, "D")
        await self.refresh_live_positions_embed()
        return {"status": "active"}

    async def emergency_stop(self) -> dict[str, Any]:
        res = await exec_service.emergency_stop_portfolio("D", exchange=self.exchange_override)
        await self.publisher.publish(
            "risk_alerts",
            build_risk_alert_embed("Emergency Stop Triggered", f"Portfolio D killed. Closed: `{len(res.get('closed_positions', []))}`"),
        )
        await self.refresh_live_positions_embed()
        return res

    def get_status_summary(self) -> dict[str, Any]:
        return {
            "status": exec_storage.get_status("D").value,
            "mode": self.settings.execution_mode if self.settings.autonomous_enabled else "disabled",
            "network": self.settings.execution_network,
            "balance": exec_storage.account_balance("D"),
            "mtm_drawdown_percent": exec_storage.current_mtm_drawdown_percent("D"),
            "open_positions": exec_storage.list_open_trades(50, portfolio_id="D"),
            "pending_c2": len(self.state_store.list_pending_c2()),
        }

    def get_risk_summary(self) -> dict[str, Any]:
        return {
            "max_risk_per_trade_percent": self.settings.max_risk_per_trade_percent,
            "max_combined_open_risk_percent": self.settings.max_combined_open_risk_percent,
            "current_open_risk_percent": exec_storage.open_risk_percent_total("D"),
            "max_daily_loss_percent": self.settings.max_daily_loss_percent,
            "daily_pnl": exec_storage.daily_pnl("D"),
            "max_weekly_loss_percent": self.settings.max_weekly_loss_percent,
            "weekly_pnl": exec_storage.weekly_pnl("D"),
            "max_drawdown_percent": self.settings.max_drawdown_percent,
            "mtm_drawdown_percent": exec_storage.current_mtm_drawdown_percent("D"),
            "max_leverage": self.settings.max_leverage,
        }

    def list_recent_trades(self, limit: int = 10) -> list[dict[str, Any]]:
        open_t = exec_storage.list_open_trades(limit, portfolio_id="D")
        closed_t = [t for t in exec_storage.list_closed_trades(limit) if t.get("portfolio_id") == "D"]
        return (open_t + closed_t)[:limit]

    def list_recent_decisions(self, limit: int = 10) -> list[DecisionRecord]:
        return self.decision_service.store.list_decisions(limit=limit)[-limit:]

    def compare_portfolios(self) -> dict[str, Any]:
        start_eq = float(self.settings.starting_balance_usd)
        out = {
            pid: self.state_store.portfolio_virtual_summary(pid, starting_balance_usd=start_eq)
            for pid in ("A", "B", "C", "D_virtual")
        }
        d_open = exec_storage.list_open_trades(100, portfolio_id="D")
        d_closed = [t for t in exec_storage.list_closed_trades(500) if t.get("portfolio_id") == "D"]
        wins = [t for t in d_closed if float(t.get("final_pnl") or 0) > 0]
        losses = [t for t in d_closed if float(t.get("final_pnl") or 0) < 0]
        decided = len(wins) + len(losses)
        net_r = round(
            sum(
                float(t["final_pnl"]) / float(t["risk_amount"])
                for t in d_closed
                if t.get("final_pnl") is not None and float(t.get("risk_amount") or 0) > 0
            ),
            4,
        )
        out["D_live"] = {
            "portfolio_id": "D_live",
            "starting_equity_usd": round(start_eq, 2),
            "equity_usd": round(exec_storage.account_balance("D"), 2),
            "total_trades": len(d_open) + len(d_closed),
            "open_trades": len(d_open),
            "closed_trades": len(d_closed),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(100.0 * len(wins) / decided, 2) if decided else 0.0,
            "net_r": net_r,
        }
        return out

    async def answer_read_only_question(self, question: str) -> str:
        st = self.get_status_summary()
        comp = self.compare_portfolios()
        return (
            f"Read-only summary for `{question[:120]}`:\n"
            f"• Portfolio D Testnet: status `{st['status']}`, balance `${st['balance']:,.2f}`, "
            f"open `{len(st['open_positions'])}`, MTM DD `{st['mtm_drawdown_percent']:.2f}%`\n"
            f"• Virtual Benchmarks Net R: A `{comp['A']['net_r']:+.2f}R` | B `{comp['B']['net_r']:+.2f}R` | "
            f"C `{comp['C']['net_r']:+.2f}R` | D_virtual `{comp['D_virtual']['net_r']:+.2f}R` | D_live `{comp['D_live']['net_r']:+.2f}R`"
        )
