"""Focused offline regression tests for Phase 4A Hyperliquid Testnet Foundation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

from execution_bot.config import ExecutionSettings, get_execution_settings
from execution_bot.exchanges.hyperliquid import HyperliquidExecutionExchange, round_hyperliquid_price
from execution_bot.models import BotStatus, Candle, ExecutionPlan, MarketSnapshot, SignalIn, SignalSide, TradeMode
from execution_bot.portfolio_accounting import compute_mtm_series_drawdown
from execution_bot.portfolios import get_portfolio_spec
from execution_bot.risk import build_execution_plan, take_profit_levels
from execution_bot.service import (
    emergency_stop_portfolio,
    preflight_signal,
    process_signal,
    reconcile_portfolio_on_startup,
)
import execution_bot.storage as storage
from execution_bot.testnet_guard import (
    HYPERLIQUID_TESTNET_URL,
    MainnetBlockedError,
    validate_signing_config,
    validate_testnet_endpoint,
)


def _sample_candles(count: int = 80, base: float = 100.0) -> list[Candle]:
    now = datetime.now(timezone.utc)
    out: list[Candle] = []
    px = base
    for i in range(count):
        px += 0.25
        out.append(
            Candle(
                timestamp=now - timedelta(minutes=(count - i) * 15),
                open=px - 0.15,
                high=px + 0.5,
                low=px - 0.5,
                close=px,
                volume=2000 + i * 20,
            )
        )
    return out


class TestnetFoundationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self._saved_env = dict(os.environ)
        os.environ["EXECUTION_DATABASE_URL"] = f"sqlite:///{self.tmp_dir / 'prod_paper.db'}"
        os.environ["EXPERIMENTAL_DATABASE_URL"] = f"sqlite:///{self.tmp_dir / 'exp_testnet.db'}"
        os.environ["EXPERIMENTAL_PORTFOLIOS_ENABLED"] = "true"
        os.environ["EXECUTION_EXCHANGE"] = "mock"
        os.environ["EXECUTION_MODE"] = "paper"
        os.environ["EXECUTION_NETWORK"] = "testnet"
        os.environ["EXECUTION_HYPERLIQUID_BASE_URL"] = HYPERLIQUID_TESTNET_URL
        os.environ["COOLDOWN_AFTER_LOSS_MINUTES"] = "30"
        os.environ["MAX_DRAWDOWN_PERCENT"] = "15"
        os.environ["MAX_COMBINED_OPEN_RISK_PERCENT"] = "5"
        get_execution_settings.cache_clear()
        storage._INITIALIZED = False
        storage.init_db()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._saved_env)
        get_execution_settings.cache_clear()
        storage._INITIALIZED = False
        self._tmp.cleanup()

    def test_mainnet_strictly_blocked(self) -> None:
        self.assertEqual(validate_testnet_endpoint("testnet", HYPERLIQUID_TESTNET_URL), HYPERLIQUID_TESTNET_URL)
        with self.assertRaises(MainnetBlockedError):
            validate_testnet_endpoint("mainnet", HYPERLIQUID_TESTNET_URL)
        with self.assertRaises(MainnetBlockedError):
            validate_testnet_endpoint("testnet", "https://api.hyperliquid.xyz")
        with self.assertRaises(MainnetBlockedError):
            validate_testnet_endpoint("testnet", "http://api.hyperliquid-testnet.xyz")

        os.environ["EXECUTION_HYPERLIQUID_BASE_URL"] = "https://api.hyperliquid.xyz"
        get_execution_settings.cache_clear()
        with self.assertRaises(MainnetBlockedError):
            HyperliquidExecutionExchange()

    def test_signing_config_validation(self) -> None:
        good_key = "0x" + "ab" * 32
        good_addr = "0x" + "12" * 20
        k, a, v = validate_signing_config(private_key=good_key, account_address=good_addr, vault_address=None)
        self.assertEqual(k, good_key)
        self.assertEqual(a, good_addr)
        self.assertIsNone(v)

        with self.assertRaises(ValueError):
            validate_signing_config(private_key="not-a-key", account_address=good_addr)
        with self.assertRaises(ValueError):
            validate_signing_config(private_key=good_key, account_address="")

    def test_isolated_experimental_db_vs_production_paper_db(self) -> None:
        settings_exp = get_execution_settings()
        self.assertTrue(settings_exp.effective_database_url.endswith("exp_testnet.db"))

        os.environ["EXPERIMENTAL_PORTFOLIOS_ENABLED"] = "false"
        get_execution_settings.cache_clear()
        settings_prod = get_execution_settings()
        self.assertTrue(settings_prod.effective_database_url.endswith("prod_paper.db"))

    def test_four_portfolios_dedupe_btc_gate_tp_profile_and_ai_modulation(self) -> None:
        settings = get_execution_settings()
        # Independent deduplication across portfolios A, B, C, D for same signal_id
        for pid in ("A", "B", "C", "D"):
            sig = SignalIn(pair="BTC", side="BUY", entry=120.0, confidence=85, timeframe="15m", signal_id="sig-100", portfolio_id=pid, btc_5d_aligned=True)
            self.assertTrue(storage.claim_signal(sig))
            self.assertFalse(storage.claim_signal(sig))  # duplicate within same portfolio blocked

        # Portfolio C & D enforce BTC 5-day alignment
        sig_c_unaligned = SignalIn(pair="ETH", side="BUY", entry=120.0, confidence=85, timeframe="15m", portfolio_id="C", btc_5d_aligned=False)
        ok, reason = preflight_signal(sig_c_unaligned)
        self.assertFalse(ok)
        self.assertIn("BTC 5-day alignment", reason)

        sig_c_aligned = SignalIn(pair="ETH", side="BUY", entry=120.0, confidence=85, timeframe="15m", portfolio_id="C", btc_5d_aligned=True)
        ok2, _ = preflight_signal(sig_c_aligned)
        self.assertTrue(ok2)

        # TP profiles: A staggered 1R/2R/3R vs B/C/D single 3R
        tps_a = take_profit_levels(sig_c_aligned, 2.0, tp_profile=get_portfolio_spec("A", settings).tp_profile)
        tps_b = take_profit_levels(sig_c_aligned, 2.0, tp_profile=get_portfolio_spec("B", settings).tp_profile)
        self.assertEqual(len(tps_a), 3)
        self.assertEqual(len(tps_b), 1)
        self.assertEqual(tps_b[0]["r_multiple"], 3)
        self.assertEqual(tps_b[0]["close_percent"], 100)

        # Portfolio D AI risk modulation reduces risk (never increases)
        candles = _sample_candles()
        plan_full = build_execution_plan(
            sig_c_aligned, candles, 1000.0, 0, 0.0, 6.0, 5.0, "normal", settings, tp_profile="single_3r", size_multiplier=1.0
        )
        plan_half = build_execution_plan(
            sig_c_aligned, candles, 1000.0, 0, 0.0, 6.0, 5.0, "normal", settings, tp_profile="single_3r", size_multiplier=0.5
        )
        self.assertAlmostEqual(plan_half.risk_percent, plan_full.risk_percent * 0.5, places=4)

    def test_hyperliquid_price_precision_and_l2_spread(self) -> None:
        self.assertEqual(round_hyperliquid_price(95123.4567, sz_decimals=5), 95123.0)
        self.assertEqual(round_hyperliquid_price(0.12345678, sz_decimals=0), 0.12346)
        self.assertEqual(round_hyperliquid_price(2345.6789, sz_decimals=4), 2345.7)

        ex = HyperliquidExecutionExchange()

        async def _fake_post(payload: dict):
            if payload["type"] == "candleSnapshot":
                now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
                return [{"t": now_ms - 900_000, "o": "100", "h": "101", "l": "99", "c": "100.5", "v": "500"}]
            if payload["type"] == "l2Book":
                return {"levels": [[{"px": "100.0"}], [{"px": "100.2"}]]}
            if payload["type"] == "metaAndAssetCtxs":
                return [{"universe": [{"name": "BTC"}]}, [{"dayNtlVlm": "5000000"}]]
            return {}

        with patch.object(ex, "_post_info", side_effect=_fake_post):
            snap = asyncio.run(ex.get_market_snapshot("BTCUSDT", "15m", limit=10))
        self.assertEqual(snap.bid, 100.0)
        self.assertEqual(snap.ask, 100.2)
        self.assertAlmostEqual(snap.mark_price, 100.1)

    def test_failed_protective_stop_triggers_emergency_close(self) -> None:
        os.environ["EXECUTION_MODE"] = "live"
        os.environ["EXECUTION_LIVE_CONFIRM"] = "true"
        get_execution_settings.cache_clear()

        ex = HyperliquidExecutionExchange()
        closed_calls: list[tuple] = []

        class _FakeExchange:
            info = types.SimpleNamespace(name_to_asset=lambda c: 0, asset_to_sz_decimals={0: 3})

            def update_leverage(self, lev, coin, is_cross=True):
                return {"status": "ok"}

            def market_open(self, coin, is_buy, sz, slippage, cloid):
                return {"response": {"data": {"statuses": [{"filled": {"oid": 111, "avgPx": "100.0"}}]}}}

            def order(self, *args, **kwargs):
                raise RuntimeError("Simulated SL rejection")

            def market_close(self, coin, sz, slippage):
                closed_calls.append((coin, sz))
                return {"status": "closed"}

        sig = SignalIn(pair="BTC", side="BUY", entry=100.0, confidence=90, timeframe="15m", portfolio_id="A")
        plan = ExecutionPlan(
            signal=sig, portfolio_id="A", symbol="BTCUSDT", side=SignalSide.buy, entry=100.0, stop_loss=95.0,
            stop_distance=5.0, atr=1.0, atr_percent=1.0, structure_level=95.0, risk_percent=1.0, risk_amount=10.0,
            position_size=2.0, notional_value=200.0, leverage=2.0,
            take_profits=[{"target": 115.0, "r_multiple": 3, "close_percent": 100}],
            market_condition="normal", mode=TradeMode.live,
        )

        with patch.object(ex, "_signed_exchange", return_value=_FakeExchange()), \
             patch.object(ex, "_cloid", return_value="0xcloid"), \
             patch.object(ex, "_verify_exchange_leverage", new=AsyncMock(return_value=2)), \
             patch.object(ex, "_exchange_position_size", new=AsyncMock(side_effect=[2.0, 0.0])), \
             patch.object(ex, "_verify_protection_orders", new=AsyncMock(return_value={"stop_loss_active": False, "tp_orders_active": False, "all_protection_active": False})), \
             patch.object(ex, "cancel_open_orders", new=AsyncMock(return_value={"cancelled": 0})):
            res = asyncio.run(ex.place_order(plan))

        self.assertEqual(res["status"], "emergency_closed")
        self.assertTrue(res["emergency_close_result"]["closed"])
        self.assertEqual(len(closed_calls), 1)
        self.assertEqual(closed_calls[0][0], "BTC")

    def test_close_position_handles_oracle_rejection_partial_fills_and_retry_exhaustion(self) -> None:
        os.environ["EXECUTION_MODE"] = "live"
        os.environ["EXECUTION_LIVE_CONFIRM"] = "true"
        get_execution_settings.cache_clear()
        ex = HyperliquidExecutionExchange()

        # Case 1: Oracle rejection on all market_close attempts -> GTC fallback rests -> NEVER marked closed!
        class _OracleRejectExchange:
            def market_close(self, coin, sz, slippage):
                return {"response": {"data": {"statuses": [{"error": "Price too far from oracle asset=3"}]}}}

            def order(self, coin, is_buy, sz, limit_px, order_type, reduce_only=True):
                return {"response": {"data": {"statuses": [{"resting": {"oid": 999111}}]}}}

        with patch.object(ex, "_signed_exchange", return_value=_OracleRejectExchange()), \
             patch.object(ex, "_exchange_position_size", new=AsyncMock(return_value=0.00041)), \
             patch.object(ex, "_oracle_price", new=AsyncMock(return_value=(45600.0, 5))):
            res = asyncio.run(ex.close_position("BTCUSDT", 0.00041))

        self.assertEqual(res["status"], "unclosed_requires_intervention")
        self.assertFalse(res["closed"])
        self.assertAlmostEqual(res["remaining_size"], 0.00041)
        self.assertEqual(res["resting_reduce_only_oid"], 999111)

        # Case 2: Partial fill on attempt 1 (0.0004 -> 0.0002), full close on attempt 2 (0.0002 -> 0.0)
        class _PartialFillExchange:
            def market_close(self, coin, sz, slippage):
                return {"response": {"data": {"statuses": [{"filled": {"oid": 555, "avgPx": "1500.0"}}]}}}

        with patch.object(ex, "_signed_exchange", return_value=_PartialFillExchange()), \
             patch.object(ex, "_exchange_position_size", new=AsyncMock(side_effect=[0.0004, 0.0002, 0.0002, 0.0])):
            res2 = asyncio.run(ex.close_position("ETHUSDT", 0.0004))

        self.assertEqual(res2["status"], "filled")
        self.assertTrue(res2["closed"])
        self.assertEqual(res2["remaining_size"], 0.0)

    def test_mtm_drawdown_suspension_combined_risk_reconciliation_and_emergency_stop(self) -> None:
        # 1. MTM drawdown suspension auto-pauses portfolio B when DD >= 15%
        storage.record_mtm_snapshot(1000.0, 0.0, portfolio_id="B")
        snap = storage.record_mtm_snapshot(900.0, -70.0, portfolio_id="B")  # 830 / 1000 => 17% DD
        self.assertGreaterEqual(snap["drawdown_percent"], 15.0)
        sig_b = SignalIn(pair="BTC", side="BUY", entry=100.0, confidence=90, timeframe="15m", portfolio_id="B")
        ok, reason = preflight_signal(sig_b)
        self.assertFalse(ok)
        self.assertIn("suspended", reason)
        self.assertEqual(storage.get_status("B"), BotStatus.paused)
        # Portfolio A remains active and unaffected!
        self.assertEqual(storage.get_status("A"), BotStatus.active)

        # 2. MTM series accounting reconciliation helper
        dd_abs, dd_pct = compute_mtm_series_drawdown([1000.0, 1100.0, 935.0, 1050.0])
        self.assertAlmostEqual(dd_abs, 165.0)
        self.assertAlmostEqual(dd_pct, 15.0)

        # 3. Startup reconciliation detects orphaned exchange positions
        fake_ex = types.SimpleNamespace(
            account_summary=AsyncMock(return_value={"balance": 950.0, "unrealized_pnl": -10.0, "positions": [{"coin": "SOL", "size": 5.0}]}),
            recent_fills=AsyncMock(return_value=[]),
            cancel_open_orders=AsyncMock(return_value={"cancelled": 2}),
            close_position=AsyncMock(return_value={"status": "submitted"}),
        )
        rec = asyncio.run(reconcile_portfolio_on_startup("A", exchange=fake_ex))
        self.assertEqual(len(rec["orphaned_positions"]), 1)
        self.assertEqual(rec["orphaned_positions"][0]["coin"], "SOL")

        # 4. Emergency stop kills portfolio, cancels resting orders, and closes open positions
        emg = asyncio.run(emergency_stop_portfolio("A", exchange=fake_ex))
        self.assertEqual(emg["status"], "killed")
        self.assertEqual(storage.get_status("A"), BotStatus.killed)
        self.assertEqual(len(emg["closed_positions"]), 1)

    def test_dynamic_leverage_selects_1x_2x_3x_and_rejects_unsafe(self) -> None:
        from execution_bot.risk import select_dynamic_leverage

        # 1x: Risk-sized notional ($4,500 on $9,000 equity, 0.5% risk = $45, 1% stop) fits comfortably at 1x
        r1 = select_dynamic_leverage(
            account_balance=9000.0,
            notional_value=4500.0,
            entry_price=100.0,
            stop_distance=1.0,
            atr_percent=0.8,
            available_margin=9000.0,
            total_open_exposure=0.0,
        )
        self.assertEqual(r1.leverage, 1)
        self.assertAlmostEqual(r1.required_margin, 4500.0, places=2)

        # 2x: Tighter stop -> $11,250 notional on $9,000 equity. 1x needs $11,250 > usable $8,100; 2x needs $5,625 <= $8,100
        r2 = select_dynamic_leverage(
            account_balance=9000.0,
            notional_value=11250.0,
            entry_price=100.0,
            stop_distance=0.4,
            atr_percent=0.8,
            available_margin=9000.0,
            total_open_exposure=0.0,
        )
        self.assertEqual(r2.leverage, 2)
        self.assertAlmostEqual(r2.required_margin, 5625.0, places=2)

        # 3x: Even tighter stop -> $18,000 notional on $9,000 equity (available margin $7,000 -> usable $6,300).
        # 1x ($18k) & 2x ($9k) exceed usable $6,300; 3x ($6,000) fits safely!
        r3 = select_dynamic_leverage(
            account_balance=9000.0,
            notional_value=18000.0,
            entry_price=100.0,
            stop_distance=0.25,
            atr_percent=0.7,
            available_margin=7000.0,
            total_open_exposure=2000.0,
        )
        self.assertEqual(r3.leverage, 3)
        self.assertAlmostEqual(r3.required_margin, 6000.0, places=2)

        # Insufficient margin even at 3x -> must reject!
        with self.assertRaises(ValueError) as ctx_margin:
            select_dynamic_leverage(
                account_balance=9000.0,
                notional_value=18000.0,
                entry_price=100.0,
                stop_distance=0.25,
                atr_percent=0.7,
                available_margin=5000.0,  # usable=$4,500 < $6,000 needed at 3x
                total_open_exposure=0.0,
            )
        self.assertIn("No safe leverage available", str(ctx_margin.exception))

        # High volatility (ATR >= 4.0%) caps leverage at 1x -> rejects trade requiring 2x
        with self.assertRaises(ValueError) as ctx_vol:
            select_dynamic_leverage(
                account_balance=9000.0,
                notional_value=11250.0,
                entry_price=100.0,
                stop_distance=0.4,
                atr_percent=4.5,
                available_margin=9000.0,
                total_open_exposure=0.0,
            )
        self.assertIn("No safe leverage available", str(ctx_vol.exception))

        # Existing exposure pushes projected exposure > 3x equity ($27,000) -> rejects!
        with self.assertRaises(ValueError) as ctx_exp:
            select_dynamic_leverage(
                account_balance=9000.0,
                notional_value=12000.0,
                entry_price=100.0,
                stop_distance=0.35,
                atr_percent=0.7,
                available_margin=6000.0,
                total_open_exposure=16000.0,  # 16k + 12k = 28k > 27k (3x)
            )
        self.assertIn("projected portfolio exposure", str(ctx_exp.exception))

        # Position size is strictly risk-based and NEVER inflated by higher max_leverage
        settings_1x = get_execution_settings().model_copy(update={"base_risk_percent": 0.5, "max_risk_percent": 0.5, "max_leverage": 1})
        settings_3x = get_execution_settings().model_copy(update={"base_risk_percent": 0.5, "max_risk_percent": 0.5, "max_leverage": 3})
        candles = [Candle(open=99.0, high=101.0, low=98.0, close=100.0, volume=1000) for _ in range(30)]
        sig = SignalIn(pair="ETH", side="BUY", entry=100.0, confidence=85, timeframe="4h", portfolio_id="D")
        p1 = build_execution_plan(sig, candles, 9000.0, 0, 0.0, 1.0, 1.0, "normal", settings_1x, dynamic_leverage=True, available_margin=9000.0)
        p3 = build_execution_plan(sig, candles, 9000.0, 0, 0.0, 1.0, 1.0, "normal", settings_3x, dynamic_leverage=True, available_margin=9000.0)
        self.assertEqual(p1.leverage, 1.0)
        self.assertEqual(p3.leverage, 1.0)
        self.assertAlmostEqual(p1.position_size, p3.position_size, places=6)
        self.assertAlmostEqual(p3.risk_amount, 45.0, places=2)

    def test_exchange_leverage_set_verify_and_failure_blocks_entry(self) -> None:
        from swift_ai.discord_bot.embeds import build_execution_embed

        os.environ["EXECUTION_MODE"] = "live"
        os.environ["EXECUTION_LIVE_CONFIRM"] = "true"
        os.environ["MAX_LEVERAGE"] = "3"
        os.environ["HYPERLIQUID_WALLET_ADDRESS"] = "0x" + "1" * 40
        get_execution_settings.cache_clear()
        ex = HyperliquidExecutionExchange()

        sig = SignalIn(pair="ETH", side="BUY", entry=2000.0, confidence=85, timeframe="4h", portfolio_id="D")
        plan = ExecutionPlan(
            signal=sig, portfolio_id="D", symbol="ETHUSDT", side=SignalSide.buy, entry=2000.0, stop_loss=1992.0,
            stop_distance=8.0, atr=10.0, atr_percent=0.5, structure_level=1992.0, risk_percent=0.5, risk_amount=45.0,
            position_size=5.625, notional_value=11250.0, leverage=2.0, required_margin=5625.0,
            leverage_reason="Selected 2x",
            take_profits=[{"target": 2024.0, "r_multiple": 3, "close_percent": 100}],
            market_condition="normal", mode=TradeMode.live,
        )

        # Case 1: update_leverage returns error -> market_open is NEVER called
        market_open_called = {"count": 0}

        class _LevFailExchange:
            info = types.SimpleNamespace(name_to_asset=lambda c: 1, asset_to_sz_decimals={1: 4})

            def update_leverage(self, lev, coin, is_cross=True):
                return {"status": "err", "error": "Leverage rejected by exchange"}

            def market_open(self, *args, **kwargs):
                market_open_called["count"] += 1
                return {}

        with patch.object(ex, "_signed_exchange", return_value=_LevFailExchange()):
            with self.assertRaises(RuntimeError) as ctx_lev_err:
                asyncio.run(ex.place_order(plan))
        self.assertIn("rejected update_leverage", str(ctx_lev_err.exception))
        self.assertEqual(market_open_called["count"], 0)

        # Case 2: activeAssetData verification returns mismatch (1x instead of 2x) -> market_open is NEVER called
        class _LevOkExchange:
            info = types.SimpleNamespace(name_to_asset=lambda c: 1, asset_to_sz_decimals={1: 4})

            def update_leverage(self, lev, coin, is_cross=True):
                return {"status": "ok"}

            def market_open(self, *args, **kwargs):
                market_open_called["count"] += 1
                return {"response": {"data": {"statuses": [{"filled": {"oid": 701, "avgPx": "2000.0"}}]}}}

            def order(self, *args, **kwargs):
                return {"response": {"data": {"statuses": [{"resting": {"oid": 702}}]}}}

        with patch.object(ex, "_signed_exchange", return_value=_LevOkExchange()), \
             patch.object(ex, "_post_info", new=AsyncMock(return_value={"leverage": {"type": "cross", "value": 1}})):
            with self.assertRaises(RuntimeError) as ctx_mismatch:
                asyncio.run(ex.place_order(plan))
        self.assertIn("Exchange leverage mismatch", str(ctx_mismatch.exception))
        self.assertEqual(market_open_called["count"], 0)

        # Case 3: activeAssetData confirms 2x -> entry succeeds & Discord embed shows leverage, size, margin, dollar risk
        with patch.object(ex, "_signed_exchange", return_value=_LevOkExchange()), \
             patch.object(ex, "_cloid", return_value="0xcloid"), \
             patch.object(ex, "_post_info", new=AsyncMock(return_value={"leverage": {"type": "cross", "value": 2}})), \
             patch.object(ex, "_verify_protection_orders", new=AsyncMock(return_value={"stop_loss_active": True, "tp_orders_active": True, "all_protection_active": True})):
            ok_res = asyncio.run(ex.place_order(plan))

        self.assertEqual(ok_res["status"], "filled")
        self.assertEqual(ok_res["leverage"], 2)
        self.assertTrue(ok_res["verification"]["leverage_verified"])
        self.assertEqual(market_open_called["count"], 1)

        embed = build_execution_embed(
            "ETHUSDT",
            "BUY",
            ok_res["status"],
            {
                "fill_price": ok_res["fill_price"],
                "size": ok_res["size"],
                "stop_loss": ok_res["stop_loss"],
                "tp_3r": 2024.0,
                "stop_loss_active": True,
                "leverage": ok_res["leverage"],
                "leverage_verified": True,
                "required_margin": ok_res["required_margin"],
                "risk_amount": ok_res["risk_amount"],
                "risk_percent": 0.5,
            },
            paper_mode=False,
        )
        fields_map = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertIn("[TESTNET]", embed["title"])
        self.assertIn("2x (Verified)", fields_map["Leverage / Margin"])
        self.assertIn("$5,625.00", fields_map["Leverage / Margin"])
        self.assertIn("$45.00", fields_map["Expected Risk"])
        self.assertIn("0.50%", fields_map["Expected Risk"])
        self.assertIn("5.625", fields_map["Fill / Position Size"])


if __name__ == "__main__":
    unittest.main()
