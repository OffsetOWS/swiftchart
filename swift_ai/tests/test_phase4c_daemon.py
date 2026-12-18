"""Focused Phase 4C tests: credential separation, Discord channel setup, disconnect recovery, and daemon cycle."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import AsyncMock

import httpx

from swift_ai.discord_bot.channel_setup import CHANNEL_SPECS, ensure_private_channels
from swift_ai.providers import MockDecisionProvider
from swift_ai.run_daemon import (
    SwiftChartSignalFeed,
    configure_isolated_execution_env,
    load_separated_configs,
    run_daemon_cycle,
)
from swift_ai.runtime.orchestrator import AutonomousAgentOrchestrator
from swift_ai.runtime.state_store import RuntimeStateStore
from swift_ai.service import SwiftAIDecisionService
from swift_ai.setup_credentials import (
    parse_env_file,
    write_separated_credentials,
)
from swift_ai.storage import DecisionStore
from swift_ai.tests.test_swift_ai import _seed_historical_store


class _FakeTextChannel:
    def __init__(self, cid: int, name: str) -> None:
        self.id = cid
        self.name = name


class _FakeGuild:
    def __init__(self, guild_id: int, existing_names: list[str], *, manage_channels: bool = True) -> None:
        self.id = guild_id
        self.me = types.SimpleNamespace(guild_permissions=types.SimpleNamespace(manage_channels=manage_channels))
        self.text_channels = [_FakeTextChannel(500 + i, n) for i, n in enumerate(existing_names)]
        self.categories = []
        self._next_id = 900

    async def create_category(self, name: str):
        cat = types.SimpleNamespace(id=800, name=name)
        self.categories.append(cat)
        return cat

    async def create_text_channel(self, name: str, category=None):
        self._next_id += 1
        ch = _FakeTextChannel(self._next_id, name)
        self.text_channels.append(ch)
        return ch


class Phase4CDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self._saved_env = dict(os.environ)

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._saved_env)
        self._tmp.cleanup()

    def test_separated_credentials_permissions_boundary_and_gitignore(self) -> None:
        svc_path, exe_path = write_separated_credentials(
            self.tmp_dir,
            service_values={
                "GEMINI_API_KEY": "AIzaFakeTestKey1234567890",
                "DISCORD_BOT_TOKEN": "fake-discord-token",
                "DISCORD_GUILD_ID": "999001",
                "DISCORD_OWNER_USER_ID": "777001",
            },
            execution_values={
                "HL_TESTNET_WALLET_ADDRESS": "0x" + "11" * 20,
                "HL_TESTNET_API_PRIVATE_KEY": "0x" + "ab" * 32,
            },
        )
        # Strict 0600 permissions
        self.assertEqual(svc_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(exe_path.stat().st_mode & 0o777, 0o600)

        # Service file has ZERO signing keys; Execution file has ZERO LLM/Discord keys
        svc_data = parse_env_file(svc_path)
        exe_data = parse_env_file(exe_path)
        self.assertNotIn("HL_TESTNET_API_PRIVATE_KEY", svc_data)
        self.assertNotIn("GEMINI_API_KEY", exe_data)
        self.assertNotIn("DISCORD_BOT_TOKEN", exe_data)

        # Cross-boundary violation rejected
        with self.assertRaises(ValueError):
            write_separated_credentials(
                self.tmp_dir,
                service_values={"HL_TESTNET_API_PRIVATE_KEY": "0x" + "ab" * 32},
                execution_values={},
            )

        # Load configs: paper-24h mode unconditionally enforces paper mode & no live confirmation
        ai_cfg, p4b_cfg, _ = load_separated_configs(
            service_env_path=svc_path,
            execution_env_path=exe_path,
            paper_24h=True,
        )
        self.assertEqual(p4b_cfg.execution_mode, "paper")
        self.assertFalse(p4b_cfg.execution_live_confirm)
        self.assertEqual(p4b_cfg.execution_network, "testnet")
        # AI settings object never holds any Hyperliquid key
        self.assertFalse(hasattr(ai_cfg, "testnet_api_private_key"))

        # Verify swift_ai/.gitignore excludes .env.service and .env.execution
        gitignore_text = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env.service", gitignore_text)
        self.assertIn(".env.execution", gitignore_text)

    def test_one_time_discord_channel_setup_permissions_reuse_and_persistence(self) -> None:
        svc_path, _ = write_separated_credentials(
            self.tmp_dir,
            service_values={"GEMINI_API_KEY": "AIzaFakeKey"},
            execution_values={},
        )
        guild_ok = _FakeGuild(999001, existing_names=["agent-status", "open-positions"], manage_channels=True)
        guild_no_perm = _FakeGuild(999001, existing_names=[], manage_channels=False)

        # Refuses without explicit setup_mode=True
        with self.assertRaises(PermissionError):
            asyncio.run(ensure_private_channels(guild_ok, setup_mode=False))

        # Refuses without manage_channels permission
        with self.assertRaises(PermissionError):
            asyncio.run(ensure_private_channels(guild_no_perm, setup_mode=True))

        # Reuses 2 existing channels, creates the remaining 9, persists all 11 IDs to .env.service
        res = asyncio.run(ensure_private_channels(guild_ok, setup_mode=True, persist_env_path=svc_path))
        self.assertEqual(sorted(res["reused"]), ["agent-status", "open-positions"])
        self.assertEqual(len(res["created"]), len(CHANNEL_SPECS) - 2)
        self.assertEqual(len(res["channel_ids"]), 11)

        persisted = parse_env_file(svc_path)
        for _k, _name, env_var in CHANNEL_SPECS:
            self.assertIn(env_var, persisted)
            self.assertTrue(persisted[env_var].isdigit())
        self.assertEqual(svc_path.stat().st_mode & 0o777, 0o600)

    def test_disconnect_recovery_and_exactly_once_signal_capture_across_restart(self) -> None:
        hi_db = self.tmp_dir / "hi.sqlite"
        _seed_historical_store(hi_db, count=36, positive=True, include_post_holdout=False)

        svc_path, exe_path = write_separated_credentials(
            self.tmp_dir,
            service_values={
                "SWIFT_AI_PROVIDER": "mock",
                "HISTORICAL_INTELLIGENCE_STORE_PATH": str(hi_db),
                "AGENT_INTERNAL_API_TOKEN": "tok-123",
            },
            execution_values={},
        )
        ai_cfg, p4b_cfg, _ = load_separated_configs(service_env_path=svc_path, execution_env_path=exe_path, paper_24h=True)
        configure_isolated_execution_env(p4b_cfg)

        now = datetime.now(UTC)
        base_bar_open = (now - timedelta(hours=12)).replace(minute=0, second=0, microsecond=0)
        scan_calls = 0

        def _transport(request: httpx.Request) -> httpx.Response:
            nonlocal scan_calls
            if request.url.path.endswith("/internal/agent/scan"):
                scan_calls += 1
                # Poll 1: temporary disconnect (503) -> must recover cleanly on Poll 2
                if scan_calls == 1:
                    return httpx.Response(503, json={"error": "temporary outage"})
                return httpx.Response(
                    200,
                    json={
                        "ideas": [
                            {
                                "opportunity_key": "hl:BTCUSDT:4h:LONG:2026-12-01T00",
                                "symbol": "BTCUSDT",
                                "direction": "LONG",
                                "timeframe": "4h",
                                "entry_status": "READY",
                                "strategy_decision": "TRADE",
                                "entry_zone": [99.0, 101.0],
                                "stop_loss": 95.0,
                                "take_profit_1": 105.0,
                                "take_profit_2": 110.0,
                                "confidence_score": 85.0,
                                "market_regime": "TRENDING_UP",
                                "decision_at": "2026-12-01T00:00:00+00:00",
                            }
                        ]
                    },
                )
            # Hyperliquid closed 4h candles for BTC (35 bars trending up)
            candles = []
            for i in range(35):
                t_ms = int((base_bar_open - timedelta(hours=4 * (34 - i))).timestamp() * 1000)
                px = 90.0 + i * 0.4
                candles.append({"t": t_ms, "o": str(px), "h": str(px + 1.0), "l": str(px - 0.5), "c": str(px + 0.3)})
            return httpx.Response(200, json=candles)

        async def _run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(_transport)) as client:
                feed = SwiftChartSignalFeed(api_base_url="http://127.0.0.1:8000", api_token="tok-123", http_client=client)
                store = RuntimeStateStore(p4b_cfg.runtime_db_path)
                dec_svc = SwiftAIDecisionService(ai_cfg, provider=MockDecisionProvider(), store=DecisionStore(ai_cfg.swift_ai_db_path))
                orch = AutonomousAgentOrchestrator(p4b_cfg, decision_service=dec_svc, state_store=store)

                # Cycle 1: temporary disconnect (no crash, 0 ingested)
                c1 = await run_daemon_cycle(orch, feed)
                self.assertEqual(c1["ingested"], 0)
                self.assertTrue(any("signal_poll" in e for e in c1["errors"]))

                # Cycle 2: reconnects and captures signal exactly once
                c2 = await run_daemon_cycle(orch, feed)
                self.assertEqual(c2["ingested"], 1)
                self.assertEqual(c2["duplicates"], 0)

                # Cycle 3 after simulated process restart (new orchestrator instance reading same SQLite):
                # same signal MUST be skipped as duplicate!
                orch_restarted = AutonomousAgentOrchestrator(
                    p4b_cfg,
                    decision_service=SwiftAIDecisionService(ai_cfg, provider=MockDecisionProvider(), store=DecisionStore(ai_cfg.swift_ai_db_path)),
                    state_store=RuntimeStateStore(p4b_cfg.runtime_db_path),
                    exchange_override=types.SimpleNamespace(
                        account_summary=AsyncMock(return_value={"balance": 1000.0, "unrealized_pnl": 0.0, "positions": []}),
                        recent_fills=AsyncMock(return_value=[]),
                    ),
                )
                rec = await orch_restarted.recover_on_restart()
                self.assertEqual(rec["pending_c2_count"], 1)

                c3 = await run_daemon_cycle(orch_restarted, feed)
                self.assertEqual(c3["ingested"], 0)
                self.assertEqual(c3["duplicates"], 1)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
