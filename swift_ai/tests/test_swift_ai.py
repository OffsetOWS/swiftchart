"""Focused regression tests for the standalone Swift AI Decision Intelligence MVP."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest

import httpx
from pydantic import SecretStr

from swift_ai.config import SwiftAISettings
from swift_ai.counterfactual import (
    evaluate_counterfactual_from_verified_ledger,
    evaluate_counterfactual_replay,
)
from swift_ai.providers import (
    DecisionModelProvider,
    GeminiGenAIProvider,
    MockDecisionProvider,
    OpenRouterProvider,
    ProviderError,
    build_sanitized_prompt_payload,
)
from swift_ai.evidence import build_evidence_packet
from swift_ai.schemas import DeterministicEvidencePacket, LLMInterpretation, SignalInput
from swift_ai.service import SwiftAIDecisionService
from swift_ai.storage import DecisionStore

HI_SCHEMA = """
CREATE TABLE historical_observations (
    obs_id INTEGER NOT NULL,
    cohort TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    setup_family TEXT NOT NULL,
    direction TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    market_regime TEXT NOT NULL,
    btc_5d_aligned INTEGER,
    btc_24h_aligned INTEGER,
    btc_transition INTEGER,
    breadth_band TEXT,
    vol_band TEXT,
    decision_at TEXT NOT NULL,
    outcome_known_at TEXT NOT NULL,
    utc_day TEXT NOT NULL,
    filled INTEGER NOT NULL,
    net_r REAL NOT NULL,
    win INTEGER NOT NULL,
    hit_tp1 INTEGER NOT NULL,
    hit_tp2 INTEGER NOT NULL,
    full_sl INTEGER NOT NULL,
    hold_h REAL,
    mfe_r REAL,
    mae_r REAL,
    has_funding INTEGER NOT NULL,
    has_price_path INTEGER NOT NULL,
    PRIMARY KEY (cohort, obs_id)
);
"""


def _seed_historical_store(path: Path, *, count: int = 36, positive: bool = True, include_post_holdout: bool = True) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(HI_SCHEMA)
    start = datetime(2026, 10, 1, 0, 0, tzinfo=UTC)
    for i in range(count):
        dec = start + timedelta(days=i)
        known = dec + timedelta(hours=12)
        if positive:
            win = 1 if i % 3 != 0 else 0
            net_r = 1.4 if win else -1.0
        else:
            win = 1 if i % 4 == 0 else 0
            net_r = 0.8 if win else -1.0
        conn.execute(
            """
            INSERT INTO historical_observations VALUES (
                ?, 'verified_a1_wider', 'v1', 'trend_continuation', 'LONG', '4h', 'TRENDING_UP',
                1, 1, 0, 'MED', 'LOW_Q1_Q3', ?, ?, ?, 1, ?, ?, ?, 0, ?, 12.0, 1.8, -0.4, 1, 1
            )
            """,
            (
                i + 1,
                dec.isoformat(),
                known.isoformat(),
                dec.strftime("%Y-%m-%d"),
                net_r,
                win,
                win,
                0 if win else 1,
            ),
        )
    if include_post_holdout:
        # Post-Dec-10 holdout rows with extreme +50R that MUST NEVER be read
        for j in range(10):
            dec = datetime(2026, 12, 10 + j % 3, 4, 0, tzinfo=UTC)
            known = dec + timedelta(hours=4)
            conn.execute(
                """
                INSERT INTO historical_observations VALUES (
                    ?, 'verified_a1_wider', 'v1', 'trend_continuation', 'LONG', '4h', 'TRENDING_UP',
                    1, 1, 0, 'MED', 'LOW_Q1_Q3', ?, ?, ?, 1, 50.0, 1, 1, 1, 0, 4.0, 50.0, 0.0, 1, 1
                )
                """,
                (1000 + j, dec.isoformat(), known.isoformat(), dec.strftime("%Y-%m-%d")),
            )
    conn.commit()
    conn.close()


def _sample_signal(**overrides) -> SignalInput:
    base = dict(
        signal_id="sig-btc-001",
        opportunity_key="hyperliquid:BTCUSDT:4h:LONG:2026-12-01T00:00:00+00:00",
        symbol="BTCUSDT",
        timeframe="4h",
        direction="LONG",
        setup_family="trend_continuation",
        market_regime="TRENDING_UP",
        strategy_version="v1",
        confidence_score=82.0,
        entry_status="READY",
        strategy_decision="TRADE",
        entry_zone_low=94000.0,
        entry_zone_high=95000.0,
        stop_loss=92000.0,
        take_profit_1=97000.0,
        take_profit_2=99500.0,
        decision_at="2026-12-01T00:00:00+00:00",
        btc_5d_return=0.045,
        btc_24h_return=0.012,
        atr_percentile=0.45,
        same_direction_24h_signals=5,
        same_direction_open_exposure=2,
        btc_correlation_30bar=0.82,
    )
    base.update(overrides)
    return SignalInput(**base)


class _StaticProvider(DecisionModelProvider):
    provider_name = "test_stub"
    model_name = "stub-v1"
    is_mocked = True

    def __init__(self, result: LLMInterpretation | Exception) -> None:
        self._result = result
        self.calls = 0

    async def interpret(self, evidence: DeterministicEvidencePacket) -> LLMInterpretation:
        self.calls += 1
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


class SwiftAIRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.hi_db = self.tmp_dir / "hi.sqlite"
        self.ai_db = self.tmp_dir / "swift_ai.db"
        _seed_historical_store(self.hi_db, count=36, positive=True, include_post_holdout=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _settings(self, **overrides) -> SwiftAISettings:
        base = dict(
            swift_ai_enabled=True,
            swift_ai_provider="mock",
            swift_ai_db_path=str(self.ai_db),
            historical_intelligence_store_path=str(self.hi_db),
            historical_intelligence_min_filled=25,
            historical_intelligence_min_independent_blocks=6,
            historical_intelligence_min_active_days=8,
        )
        base.update(overrides)
        return SwiftAISettings(**base)

    def test_disabled_by_default_fails_closed_without_provider_call(self) -> None:
        default_settings = SwiftAISettings(
            swift_ai_db_path=str(self.ai_db),
            historical_intelligence_store_path=str(self.hi_db),
        )
        self.assertFalse(default_settings.swift_ai_enabled)
        stub = _StaticProvider(
            LLMInterpretation(action="ENTER", size_multiplier=1.0, rationale="Should never be called when disabled.")
        )
        service = SwiftAIDecisionService(default_settings, provider=stub)
        decision = asyncio.run(service.evaluate_signal(_sample_signal()))
        self.assertEqual(decision.action, "ABSTAIN")
        self.assertEqual(decision.size_multiplier, 0.0)
        self.assertEqual(decision.fail_closed_reason, "service_disabled")
        self.assertEqual(stub.calls, 0)

    def test_december_10_holdout_strictly_preserved(self) -> None:
        service = SwiftAIDecisionService(self._settings(), provider=MockDecisionProvider())
        # Even if queried after Dec 10, holdout rows (+50R) must never leak into stats
        decision = asyncio.run(
            service.evaluate_signal(_sample_signal(decision_at="2026-12-12T00:00:00+00:00"))
        )
        stats = decision.supporting_statistics
        self.assertEqual(stats["effective_cutoff_utc"], "2026-12-10T00:00:00+00:00")
        self.assertEqual(stats["denominators"]["filled_trades"], 36)
        self.assertLess(stats["historical_metrics"]["avg_modeled_net_r_per_filled"], 2.0)

    def test_insufficient_evidence_fails_closed_to_abstain(self) -> None:
        empty_hi = self.tmp_dir / "empty_hi.sqlite"
        _seed_historical_store(empty_hi, count=5, positive=True, include_post_holdout=False)
        stub = _StaticProvider(
            LLMInterpretation(action="ENTER", size_multiplier=1.0, rationale="Trying to force entry on tiny sample.")
        )
        service = SwiftAIDecisionService(
            self._settings(historical_intelligence_store_path=str(empty_hi)),
            provider=stub,
        )
        decision = asyncio.run(service.evaluate_signal(_sample_signal()))
        self.assertEqual(decision.action, "ABSTAIN")
        self.assertEqual(decision.fail_closed_reason, "insufficient_historical_evidence")
        self.assertEqual(stub.calls, 0)

    def test_invalid_trade_geometry_fails_closed_to_abstain(self) -> None:
        service = SwiftAIDecisionService(self._settings(), provider=MockDecisionProvider())
        # Stop loss above entry on a LONG signal is invalid geometry
        decision = asyncio.run(
            service.evaluate_signal(_sample_signal(stop_loss=99000.0))
        )
        self.assertEqual(decision.action, "ABSTAIN")
        self.assertEqual(decision.fail_closed_reason, "invalid_trade_geometry")

    def test_hallucinated_statistics_blocked_and_fails_closed(self) -> None:
        stub = _StaticProvider(
            LLMInterpretation(
                action="ENTER",
                size_multiplier=1.0,
                rationale="Entering because win rate is 91.7% and expectancy is +4.85R.",
            )
        )
        service = SwiftAIDecisionService(self._settings(), provider=stub)
        decision = asyncio.run(service.evaluate_signal(_sample_signal()))
        self.assertEqual(decision.action, "ABSTAIN")
        self.assertEqual(decision.size_multiplier, 0.0)
        self.assertEqual(decision.fail_closed_reason, "ungrounded_statistics")

    def test_provider_failure_fails_closed_and_persists(self) -> None:
        stub = _StaticProvider(ProviderError("Simulated upstream timeout"))
        service = SwiftAIDecisionService(self._settings(), provider=stub)
        decision = asyncio.run(service.evaluate_signal(_sample_signal()))
        self.assertEqual(decision.action, "ABSTAIN")
        self.assertEqual(decision.fail_closed_reason, "provider_error")
        stored = DecisionStore(self.ai_db).get_decision(decision.decision_id)
        self.assertIsNotNone(stored)
        self.assertEqual(stored.action, "ABSTAIN")

    def test_reduce_clamps_size_and_preserves_original_levels(self) -> None:
        stub = _StaticProvider(
            LLMInterpretation(
                action="REDUCE",
                size_multiplier=0.95,  # Above REDUCE ceiling (0.75) -> must clamp to 0.75
                rationale="Reducing position exposure due to elevated correlation risk.",
                risk_warnings=["High correlation with BTC."],
                reassessment_conditions=["Wait for correlation to ease."],
            )
        )
        sig = _sample_signal()
        service = SwiftAIDecisionService(self._settings(), provider=stub)
        decision = asyncio.run(service.evaluate_signal(sig))
        self.assertEqual(decision.action, "REDUCE")
        self.assertEqual(decision.size_multiplier, 0.75)
        self.assertEqual(decision.original_trade_levels.stop_loss, sig.stop_loss)
        self.assertEqual(decision.original_trade_levels.take_profit_1, sig.take_profit_1)
        self.assertEqual(decision.original_trade_levels.take_profit_2, sig.take_profit_2)

    def test_gemini_provider_uses_interactions_api_with_json_schema(self) -> None:
        captured: dict = {}

        class _FakeInteractions:
            def create(self, **kwargs):
                captured.update(kwargs)
                return types.SimpleNamespace(
                    output_text=(
                        '{"action":"ENTER","size_multiplier":1.0,'
                        '"rationale":"Positive matched cohort expectancy with aligned BTC trend.",'
                        '"risk_warnings":[],"reassessment_conditions":["Monitor BTC alignment."]}'
                    )
                )

        fake_client = types.SimpleNamespace(interactions=_FakeInteractions())
        settings = self._settings(swift_ai_provider="gemini", swift_ai_gemini_model="gemini-4-hydrogen")
        provider = GeminiGenAIProvider(settings, client=fake_client)
        self.assertFalse(provider.is_mocked)

        service = SwiftAIDecisionService(settings, provider=provider)
        decision = asyncio.run(service.evaluate_signal(_sample_signal()))
        self.assertEqual(decision.action, "ENTER")
        self.assertEqual(decision.provider, "gemini")
        self.assertFalse(decision.is_mocked)
        self.assertEqual(captured["model"], "gemini-4-hydrogen")
        self.assertEqual(captured["response_format"]["mime_type"], "application/json")
        self.assertFalse(captured["store"])

    def test_openrouter_provider_enforces_free_model_and_deny_data_collection(self) -> None:
        paid_settings = self._settings(
            swift_ai_provider="openrouter",
            swift_ai_openrouter_model="openai/gpt-4o",
            swift_ai_openrouter_allow_paid=False,
            openrouter_api_key=SecretStr("sk-or-test"),
        )
        service_paid = SwiftAIDecisionService(paid_settings, provider=OpenRouterProvider(paid_settings))
        dec_paid = asyncio.run(service_paid.evaluate_signal(_sample_signal()))
        self.assertEqual(dec_paid.action, "ABSTAIN")
        self.assertEqual(dec_paid.fail_closed_reason, "provider_error")

        captured_body: dict = {}

        def _handler(request: httpx.Request) -> httpx.Response:
            import json
            captured_body.update(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    '{"action":"WAIT","size_multiplier":0.0,'
                                    '"rationale":"Waiting for cleaner BTC alignment on next candle.",'
                                    '"risk_warnings":[],"reassessment_conditions":["Check next 4h close."],'
                                    '"reassessment_deadline_hours":4}'
                                )
                            }
                        }
                    ]
                },
            )

        free_settings = self._settings(
            swift_ai_provider="openrouter",
            swift_ai_openrouter_model="openrouter/free",
            openrouter_api_key=SecretStr("sk-or-test"),
        )
        async def _run_openrouter():
            async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
                provider = OpenRouterProvider(free_settings, http_client=client)
                service = SwiftAIDecisionService(free_settings, provider=provider)
                return await service.evaluate_signal(_sample_signal())

        dec_free = asyncio.run(_run_openrouter())
        self.assertEqual(dec_free.action, "WAIT")
        self.assertEqual(dec_free.provider, "openrouter")
        self.assertFalse(dec_free.is_mocked)
        self.assertEqual(captured_body["provider"]["data_collection"], "deny")

    def test_counterfactual_tracking_with_replay_crypto_and_persistence(self) -> None:
        stub = _StaticProvider(
            LLMInterpretation(
                action="REJECT",
                size_multiplier=0.0,
                rationale="Rejecting setup due to unfavorable macro risk.",
                risk_warnings=["Macro headwind"],
                reassessment_conditions=["Reassess after trend shift."],
            )
        )
        store = DecisionStore(self.ai_db)
        service = SwiftAIDecisionService(self._settings(), provider=stub, store=store)
        sig = _sample_signal(
            decision_at="2026-12-01T00:00:00+00:00",
            entry_zone_low=100.0,
            entry_zone_high=100.0,
            stop_loss=95.0,
            take_profit_1=105.0,
            take_profit_2=110.0,
        )
        decision = asyncio.run(service.evaluate_signal(sig))
        self.assertEqual(decision.action, "REJECT")
        pending = store.list_skipped_pending_counterfactual()
        self.assertEqual(len(pending), 1)

        # Replay candles: bar 1 enters at 100.0, bar 2 hits stop at 94.0 -> AVOIDED_LOSS
        candles = [
            {"timestamp": "2026-12-01T04:00:00+00:00", "open": 101.0, "high": 102.0, "low": 99.5, "close": 100.5},
            {"timestamp": "2026-12-01T08:00:00+00:00", "open": 100.5, "high": 101.0, "low": 94.0, "close": 94.5},
        ]
        cf = evaluate_counterfactual_replay(
            decision,
            candles,
            as_of="2026-12-03T08:00:00+00:00",
            first_delivery="2026-12-01T00:00:00+00:00",
        )
        self.assertEqual(cf.evaluation_source, "replay_crypto")
        self.assertEqual(cf.counterfactual_verdict, "AVOIDED_LOSS")
        self.assertLess(cf.pnl_r_multiple, 0.0)
        self.assertTrue(store.save_counterfactual(cf))
        self.assertEqual(len(store.list_skipped_pending_counterfactual()), 0)
        summary = store.counterfactual_summary()
        self.assertEqual(summary["total_evaluated"], 1)

        # Also verify ledger counterfactual helper
        cf_ledger = evaluate_counterfactual_from_verified_ledger(
            decision,
            ledger_status="CLOSED",
            validated_label="WIN",
            gross_r=1.5,
            net_r=1.42,
            mfe_r=2.1,
            mae_r=-0.2,
            holding_h=16.0,
        )
        self.assertEqual(cf_ledger.counterfactual_verdict, "MISSED_WIN")

    def test_gemini_free_tier_policy_blocks_paid_models_with_no_fallback(self) -> None:
        called = False

        class _NeverCalled:
            def create(self, **kwargs):
                nonlocal called
                called = True
                raise AssertionError("Paid model should be blocked before client call")

        paid_settings = self._settings(
            swift_ai_provider="gemini",
            swift_ai_gemini_model="gemini-4-carbon",
            swift_ai_gemini_allow_paid=False,
        )
        provider = GeminiGenAIProvider(paid_settings, client=types.SimpleNamespace(interactions=_NeverCalled()))
        service = SwiftAIDecisionService(paid_settings, provider=provider)
        decision = asyncio.run(service.evaluate_signal(_sample_signal()))
        self.assertFalse(called)
        self.assertEqual(decision.action, "ABSTAIN")
        self.assertEqual(decision.fail_closed_reason, "provider_error")
        self.assertTrue(any("provider_error:" in f for f in decision.validation_failures))

    def test_sanitized_prompt_excludes_raw_ids_and_future_outcomes(self) -> None:
        evidence = build_evidence_packet(_sample_signal(), settings=self._settings())
        payload = build_sanitized_prompt_payload(evidence)
        comp = payload["comparable_setups_summary"]
        self.assertNotIn("sample_winning_ids", comp)
        self.assertNotIn("sample_losing_ids", comp)
        raw_json = str(payload)
        for forbidden in ("actual_net_r", "ledger_status", "exit_at", "validated_label"):
            self.assertNotIn(forbidden, raw_json)

    def test_wait_requires_explicit_reassessment_deadline(self) -> None:
        # WAIT without reassessment_deadline_hours -> fail closed to ABSTAIN
        bad_wait = _StaticProvider(
            LLMInterpretation(
                action="WAIT",
                size_multiplier=0.0,
                rationale="Waiting for better confirmation without setting a deadline.",
                reassessment_conditions=["Wait for next candle."],
                reassessment_deadline_hours=None,
            )
        )
        service_bad = SwiftAIDecisionService(self._settings(), provider=bad_wait)
        dec_bad = asyncio.run(service_bad.evaluate_signal(_sample_signal()))
        self.assertEqual(dec_bad.action, "ABSTAIN")
        self.assertEqual(dec_bad.fail_closed_reason, "missing_wait_reassessment_deadline")
        self.assertIn("missing_wait_reassessment_deadline", dec_bad.validation_failures)
        self.assertIsNone(dec_bad.wait_reassessment_deadline_utc)

        # WAIT with explicit 4h deadline -> accepted with deterministic UTC deadline
        good_wait = _StaticProvider(
            LLMInterpretation(
                action="WAIT",
                size_multiplier=0.0,
                rationale="Waiting 4h for BTC alignment confirmation on next closed bar.",
                reassessment_conditions=["Check next closed 4h bar."],
                reassessment_deadline_hours=4,
            )
        )
        service_good = SwiftAIDecisionService(self._settings(), provider=good_wait)
        dec_good = asyncio.run(service_good.evaluate_signal(_sample_signal(decision_at="2026-12-01T00:00:00+00:00")))
        self.assertEqual(dec_good.action, "WAIT")
        self.assertEqual(dec_good.wait_reassessment_deadline_utc, "2026-12-01T04:00:00+00:00")

    def test_gemini_telemetry_persisted_in_sqlite(self) -> None:
        class _TelemetryInteractions:
            def create(self, **kwargs):
                return types.SimpleNamespace(
                    model="gemini-3.5-flash-lite-001",
                    usage=types.SimpleNamespace(total_input_tokens=412, total_output_tokens=98, total_tokens=510),
                    output_text=(
                        '{"action":"ENTER","size_multiplier":1.0,'
                        '"rationale":"Positive matched cohort expectancy with aligned BTC trend.",'
                        '"risk_warnings":[],"reassessment_conditions":["Monitor BTC alignment."],'
                        '"reassessment_deadline_hours":null}'
                    ),
                )

        settings = self._settings(swift_ai_provider="gemini", swift_ai_gemini_model="gemini-3.5-flash-lite")
        provider = GeminiGenAIProvider(settings, client=types.SimpleNamespace(interactions=_TelemetryInteractions()))
        store = DecisionStore(self.ai_db)
        service = SwiftAIDecisionService(settings, provider=provider, store=store)
        decision = asyncio.run(service.evaluate_signal(_sample_signal()))
        loaded = store.get_decision(decision.decision_id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.model_version, "gemini-3.5-flash-lite-001")
        self.assertEqual(loaded.prompt_tokens, 412)
        self.assertEqual(loaded.completion_tokens, 98)
        self.assertEqual(loaded.total_tokens, 510)
        self.assertIsNotNone(loaded.latency_ms)
        self.assertEqual(loaded.validation_failures, [])


if __name__ == "__main__":
    unittest.main()
