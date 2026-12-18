"""Focused Phase 4B integration & regression tests (mocked Discord & mocked exchange, zero live calls)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest
from unittest.mock import AsyncMock

from execution_bot.config import get_execution_settings
from execution_bot.models import BotStatus
import execution_bot.storage as exec_storage
from execution_bot.testnet_guard import HYPERLIQUID_TESTNET_URL, MainnetBlockedError
from swift_ai.config import SwiftAISettings
from swift_ai.discord_bot.bot import CommandController
from swift_ai.discord_bot.embeds import build_risk_alert_embed, redact_secrets
from swift_ai.discord_bot.publisher import DiscordPublisher
from swift_ai.providers import MockDecisionProvider
from swift_ai.runtime.c2_engine import evaluate_c2_bar0_and_entry
from swift_ai.runtime.config import DiscordChannelsConfig, Phase4BSettings
from swift_ai.runtime.orchestrator import AutonomousAgentOrchestrator
from swift_ai.runtime.state_store import RuntimeStateStore
from swift_ai.schemas import SignalInput
from swift_ai.service import SwiftAIDecisionService
from swift_ai.storage import DecisionStore
from swift_ai.tests.test_swift_ai import _seed_historical_store


class _FakeMessage:
    def __init__(self, msg_id: int, embed: dict) -> None:
        self.id = msg_id
        self.embed = embed
        self.edit_count = 0

    async def edit(self, *, embed=None) -> None:
        self.embed = embed
        self.edit_count += 1


class _FakeChannel:
    def __init__(self, channel_id: int, *, fail: bool = False) -> None:
        self.id = channel_id
        self.fail = fail
        self.sent: list[_FakeMessage] = []
        self._next_id = 1000

    async def send(self, *, embed=None):
        if self.fail:
            raise RuntimeError("Simulated Discord 503 outage")
        self._next_id += 1
        msg = _FakeMessage(self._next_id, embed)
        self.sent.append(msg)
        return msg

    async def fetch_message(self, message_id: int):
        if self.fail:
            raise RuntimeError("Simulated Discord 503 outage")
        for m in self.sent:
            if m.id == message_id:
                return m
        raise KeyError(message_id)


class _FakeDiscordClient:
    def __init__(self, channels: dict[int, _FakeChannel]) -> None:
        self._channels = channels

    def get_channel(self, channel_id: int):
        return self._channels.get(channel_id)


def _signal(**overrides) -> SignalInput:
    base = dict(
        signal_id="sig-p4b-001",
        opportunity_key="hyperliquid:BTCUSDT:4h:LONG:2026-12-01T00:00:00+00:00",
        symbol="BTCUSDT",
        timeframe="4h",
        direction="LONG",
        setup_family="trend_continuation",
        market_regime="TRENDING_UP",
        strategy_version="v1",
        confidence_score=85.0,
        entry_status="READY",
        strategy_decision="TRADE",
        entry_zone_low=99.0,
        entry_zone_high=101.0,
        stop_loss=95.0,
        take_profit_1=105.0,
        take_profit_2=110.0,
        decision_at="2026-12-01T00:00:00+00:00",
        btc_5d_return=0.05,
        btc_24h_return=0.01,
        atr_percentile=0.40,
        same_direction_24h_signals=4,
    )
    base.update(overrides)
    return SignalInput(**base)


class Phase4BIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self._saved_env = dict(os.environ)

        self.hi_db = self.tmp_dir / "hi.sqlite"
        _seed_historical_store(self.hi_db, count=36, positive=True, include_post_holdout=False)

        os.environ["EXPERIMENTAL_PORTFOLIOS_ENABLED"] = "true"
        os.environ["EXPERIMENTAL_DATABASE_URL"] = f"sqlite:///{self.tmp_dir / 'exec_testnet.db'}"
        os.environ["EXECUTION_EXCHANGE"] = "mock"
        os.environ["EXECUTION_MODE"] = "paper"
        os.environ["EXECUTION_NETWORK"] = "testnet"
        os.environ["EXECUTION_HYPERLIQUID_BASE_URL"] = HYPERLIQUID_TESTNET_URL
        os.environ["STARTING_BALANCE"] = "1000"
        os.environ["BASE_RISK_PERCENT"] = "0.5"
        os.environ["MAX_RISK_PERCENT"] = "0.5"
        os.environ["MAX_RISK_PER_TRADE_PERCENT"] = "0.5"
        os.environ["MAX_COMBINED_OPEN_RISK_PERCENT"] = "3.0"
        os.environ["MAX_DAILY_LOSS_PERCENT"] = "3.0"
        os.environ["MAX_WEEKLY_LOSS_PERCENT"] = "7.0"
        os.environ["MAX_DRAWDOWN_PERCENT"] = "15.0"
        os.environ["MAX_LEVERAGE"] = "3.0"
        get_execution_settings.cache_clear()
        exec_storage._INITIALIZED = False
        exec_storage.init_db()

        self.ch_signals = _FakeChannel(101)
        self.ch_decisions = _FakeChannel(102)
        self.ch_exec = _FakeChannel(103)
        self.ch_open = _FakeChannel(104)
        self.ch_rejected = _FakeChannel(105)
        self.ch_risk = _FakeChannel(106)
        self.discord_client = _FakeDiscordClient(
            {
                101: self.ch_signals,
                102: self.ch_decisions,
                103: self.ch_exec,
                104: self.ch_open,
                105: self.ch_rejected,
                106: self.ch_risk,
            }
        )

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._saved_env)
        get_execution_settings.cache_clear()
        exec_storage._INITIALIZED = False
        self._tmp.cleanup()

    def _build_orchestrator(self, *, autonomous_enabled: bool = True, discord_client=None) -> tuple[AutonomousAgentOrchestrator, Phase4BSettings]:
        p4b = Phase4BSettings(
            autonomous_enabled=autonomous_enabled,
            runtime_db_path=str(self.tmp_dir / "runtime.db"),
            decisions_db_path=str(self.tmp_dir / "decisions.db"),
            execution_db_path=str(self.tmp_dir / "exec_testnet.db"),
            historical_intelligence_store_path=str(self.hi_db),
            discord_enabled=True,
            discord_guild_id=999001,
            discord_owner_user_id=777001,
            channels=DiscordChannelsConfig(
                incoming_signals=101,
                ai_decisions=102,
                trade_execution=103,
                open_positions=104,
                rejected_trades=105,
                risk_alerts=106,
            ),
        )
        ai_settings = SwiftAISettings(
            swift_ai_enabled=True,
            swift_ai_provider="mock",
            swift_ai_db_path=p4b.decisions_db_path,
            historical_intelligence_store_path=str(self.hi_db),
        )
        decision_service = SwiftAIDecisionService(
            ai_settings,
            provider=MockDecisionProvider(),
            store=DecisionStore(p4b.decisions_db_path),
        )
        store = RuntimeStateStore(p4b.runtime_db_path)
        pub = DiscordPublisher(p4b, store, client=discord_client or self.discord_client)
        fake_ex = types.SimpleNamespace(
            account_summary=AsyncMock(return_value={"balance": 1000.0, "unrealized_pnl": 0.0, "positions": []}),
            recent_fills=AsyncMock(return_value=[]),
            cancel_open_orders=AsyncMock(return_value={"cancelled": 0}),
            close_position=AsyncMock(return_value={"status": "submitted"}),
        )
        orch = AutonomousAgentOrchestrator(
            p4b,
            decision_service=decision_service,
            state_store=store,
            publisher=pub,
            exchange_override=fake_ex,
        )
        return orch, p4b

    def test_default_disabled_and_mainnet_blocked(self) -> None:
        default_cfg = Phase4BSettings()
        self.assertFalse(default_cfg.autonomous_enabled)
        self.assertFalse(default_cfg.discord_enabled)
        self.assertEqual(default_cfg.max_risk_per_trade_percent, 0.5)
        self.assertEqual(default_cfg.max_combined_open_risk_percent, 3.0)
        self.assertEqual(default_cfg.max_daily_loss_percent, 3.0)
        self.assertEqual(default_cfg.max_weekly_loss_percent, 7.0)
        self.assertEqual(default_cfg.max_drawdown_percent, 15.0)
        self.assertEqual(default_cfg.max_leverage, 3.0)

        bad_cfg = Phase4BSettings(execution_hyperliquid_base_url="https://api.hyperliquid.xyz")
        ai_settings = SwiftAISettings(swift_ai_db_path=str(self.tmp_dir / "d.db"))
        with self.assertRaises(MainnetBlockedError):
            AutonomousAgentOrchestrator(
                bad_cfg,
                decision_service=SwiftAIDecisionService(ai_settings, provider=MockDecisionProvider()),
            )

    def test_frozen_c2_entry_and_invalidation_rules(self) -> None:
        # Bar 0 breaches SL (94.5 <= 95.0) -> INVALIDATED_SL
        inv = evaluate_c2_bar0_and_entry(direction="LONG", stop_loss=95.0, bar0_high=102.0, bar0_low=94.5, bar1_open=98.0)
        self.assertEqual(inv.status, "INVALIDATED_SL")

        # Bar 0 survives SL -> TRIGGERED at bar1_open=100.0 with 3.0R TP = 115.0
        ok = evaluate_c2_bar0_and_entry(direction="LONG", stop_loss=95.0, bar0_high=102.0, bar0_low=96.0, bar1_open=100.0)
        self.assertEqual(ok.status, "TRIGGERED")
        self.assertEqual(ok.entry_price, 100.0)
        self.assertEqual(ok.tp_3r, 115.0)

    def test_end_to_end_signal_c2_virtual_benchmarks_dedupe_and_editable_positions(self) -> None:
        orch, _ = self._build_orchestrator(autonomous_enabled=True)
        sig = _signal()

        # 1. Ingest signal + duplicate prevention
        r1 = asyncio.run(orch.on_incoming_signal(sig, btc_5d_aligned=True))
        self.assertEqual(r1["status"], "queued_c2")
        self.assertEqual(r1["effective_d_action"], "ENTER")
        r_dup = asyncio.run(orch.on_incoming_signal(sig, btc_5d_aligned=True))
        self.assertEqual(r_dup["status"], "duplicate_skipped")

        # 2. Bar 0 survives -> triggers B, C, D_virtual, and D_live
        c2_res = asyncio.run(orch.on_c2_bar0_closed(sig.signal_id, bar0_high=102.0, bar0_low=96.5, bar1_open=100.0))
        self.assertEqual(c2_res["status"], "TRIGGERED")
        comp = orch.compare_portfolios()
        for k in ("A", "B", "C", "D_virtual"):
            self.assertEqual(comp[k]["open_trades"], 1)

        # 3. Editable #open-positions summary: second refresh edits the SAME message (zero spam!)
        self.assertEqual(len(self.ch_open.sent), 1)
        first_msg = self.ch_open.sent[0]
        asyncio.run(orch.refresh_live_positions_embed())
        self.assertEqual(len(self.ch_open.sent), 1)
        self.assertEqual(first_msg.edit_count, 1)

        # 4. Close virtual trades on bar hitting 3R TP (115.0)
        closed = asyncio.run(orch.on_closed_bar("BTCUSDT", bar_high=116.0, bar_low=101.0))
        self.assertEqual(len(closed), 4)
        self.assertGreater(orch.compare_portfolios()["D_virtual"]["net_r"], 2.9)

    def test_btc_gate_cannot_be_overridden_by_ai_and_discord_outage_is_non_fatal(self) -> None:
        # Simulate total Discord 503 outage across all channels
        broken_client = _FakeDiscordClient({cid: _FakeChannel(cid, fail=True) for cid in range(101, 107)})
        orch, _ = self._build_orchestrator(autonomous_enabled=True, discord_client=broken_client)

        # Opposed BTC 5d alignment -> deterministic gate forces REJECT even when AI proposes REDUCE/ENTER
        sig = _signal(signal_id="sig-btc-opposed", btc_5d_return=-0.04, btc_24h_return=-0.01)
        res = asyncio.run(orch.on_incoming_signal(sig, btc_5d_aligned=False))
        self.assertEqual(res["effective_d_action"], "REJECT")
        self.assertEqual(res["effective_d_size_multiplier"], 0.0)

        # Emergency stop still succeeds cleanly during Discord outage!
        emg = asyncio.run(orch.emergency_stop())
        self.assertEqual(emg["status"], "killed")
        self.assertEqual(exec_storage.get_status("D"), BotStatus.killed)

    def test_discord_access_control_confirmation_gates_and_redaction(self) -> None:
        orch, p4b = self._build_orchestrator(autonomous_enabled=False)
        ctrl = CommandController(p4b, orch)

        # Unauthorized user, wrong guild, or DM -> denied
        self.assertFalse(asyncio.run(ctrl.handle_command("status", user_id=12345, guild_id=999001))["ok"])
        self.assertFalse(asyncio.run(ctrl.handle_command("status", user_id=777001, guild_id=111111))["ok"])
        self.assertFalse(asyncio.run(ctrl.handle_command("status", user_id=777001, guild_id=None))["ok"])

        # Authorized owner + guild -> read-only commands succeed
        for cmd in ("status", "balance", "positions", "trades", "decisions", "performance", "compare", "risk"):
            r = asyncio.run(ctrl.handle_command(cmd, user_id=777001, guild_id=999001))
            self.assertTrue(r["ok"], f"Command /{cmd} failed: {r}")

        ask_r = asyncio.run(ctrl.handle_command("ask", user_id=777001, guild_id=999001, question="How is D doing?"))
        self.assertTrue(ask_r["ok"])

        # Sensitive commands require explicit CONFIRM
        r_no_conf = asyncio.run(ctrl.handle_command("emergency-stop", user_id=777001, guild_id=999001))
        self.assertFalse(r_no_conf["ok"])
        self.assertTrue(r_no_conf.get("requires_confirmation"))
        self.assertEqual(exec_storage.get_status("D"), BotStatus.active)

        r_pause = asyncio.run(ctrl.handle_command("pause", user_id=777001, guild_id=999001, confirm="CONFIRM"))
        self.assertTrue(r_pause["ok"])
        self.assertEqual(exec_storage.get_status("D"), BotStatus.paused)

        r_resume = asyncio.run(ctrl.handle_command("resume", user_id=777001, guild_id=999001, confirm="CONFIRM"))
        self.assertTrue(r_resume["ok"])
        self.assertEqual(exec_storage.get_status("D"), BotStatus.active)

        r_emg = asyncio.run(ctrl.handle_command("emergency-stop", user_id=777001, guild_id=999001, confirm="CONFIRM"))
        self.assertTrue(r_emg["ok"])
        self.assertEqual(exec_storage.get_status("D"), BotStatus.killed)

        # Credential redaction strips 0x private keys and AIza tokens
        leaked = f"key=0x{'ab'*32} api=AIzaSyTestKey1234567890123456789012"
        redacted = redact_secrets(leaked)
        self.assertNotIn("ababab", redacted)
        self.assertNotIn("AIzaSy", redacted)
        embed = build_risk_alert_embed("Test", leaked)
        self.assertNotIn("ababab", embed["description"])


if __name__ == "__main__":
    unittest.main()
