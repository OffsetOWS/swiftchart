"""Comprehensive unit tests for QR-09 Historical Intelligence V1 & Muse grounding validation."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.historical_intelligence import (
    RESEARCH_HOLDOUT_UTC,
    HistoricalIntelligenceService,
    HistoricalMatcher,
    HistoricalQuery,
    build_market_intelligence,
    compute_cohort_summary,
)

try:
    from app.services.ai_research.fallback import build_deterministic_research
    from app.services.ai_research.validator import validate_llm_research
except ModuleNotFoundError:
    import importlib.util, types
    _pkg = types.ModuleType("app.services.ai_research")
    _pkg.__path__ = [str(BACKEND / "app/services/ai_research")]
    sys.modules["app.services.ai_research"] = _pkg
    def _load(name: str):
        spec = importlib.util.spec_from_file_location(f"app.services.ai_research.{name}", BACKEND / f"app/services/ai_research/{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"app.services.ai_research.{name}"] = mod
        spec.loader.exec_module(mod)
        return mod
    _load("schemas")
    build_deterministic_research = _load("fallback").build_deterministic_research
    validate_llm_research = _load("validator").validate_llm_research

SCHEMA_SQL = """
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


def _make_test_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA_SQL)
    rows = []
    # 30 verified A1 SHORT observations spanning Nov 1 .. Nov 30 (10 independent 3-day blocks)
    for i in range(30):
        day = f"2026-11-{i + 1:02d}"
        win = 1 if i % 3 != 0 else 0  # 20 wins, 10 losses -> 66.7%
        net_r = 1.5 if win else -1.0
        ver = "039fae5e" if i < 15 else "c510294c"
        rows.append((
            1000 + i, "verified_a1_wider", ver, "trend_continuation", "SHORT", "4h", "TRENDING_DOWN",
            1, 1, 0, "HIGH", "LOW_Q1_Q3",
            f"{day}T04:00:00+00:00", f"{day}T16:00:00+00:00", day,
            1, net_r, win, win, 1 if i % 5 == 0 else 0, 0 if win else 1,
            24.0, 1.8 if win else 0.4, 0.3 if win else 1.0, 1, 1,
        ))
    # 5 unfilled observations in same cohort
    for i in range(5):
        day = f"2026-11-{i + 1:02d}"
        rows.append((
            2000 + i, "verified_a1_wider", "039fae5e", "trend_continuation", "SHORT", "4h", "TRENDING_DOWN",
            1, 1, 0, "HIGH", "LOW_Q1_Q3",
            f"{day}T08:00:00+00:00", f"{day}T20:00:00+00:00", day,
            0, 0.0, 0, 0, 0, 0, None, None, None, 0, 1,
        ))
    # 1 post-Dec-10 holdout row (MUST NEVER BE READ)
    rows.append((
        9999, "verified_a1_wider", "039fae5e", "trend_continuation", "SHORT", "4h", "TRENDING_DOWN",
        1, 1, 0, "HIGH", "LOW_Q1_Q3",
        "2026-12-11T04:00:00+00:00", "2026-12-11T16:00:00+00:00", "2026-12-11",
        1, 99.0, 1, 1, 1, 0, 12.0, 99.0, 0.0, 1, 1,
    ))
    # Modeled C2 rows (strictly separate from A1!)
    for i in range(30):
        day = f"2026-11-{i + 1:02d}"
        rows.append((
            3000 + i, "modeled_c2", "039fae5e", "trend_continuation", "SHORT", "4h", "TRENDING_DOWN",
            1, 1, 0, "HIGH", "LOW_Q1_Q3",
            f"{day}T04:00:00+00:00", f"{day}T16:00:00+00:00", day,
            1, 2.0 if i % 2 == 0 else -1.0, 1 if i % 2 == 0 else 0, 0, 1 if i % 2 == 0 else 0, 0 if i % 2 == 0 else 1,
            28.0, 2.5, 0.4, 1, 1,
        ))
    conn.executemany("INSERT INTO historical_observations VALUES (" + ",".join("?" for _ in range(26)) + ")", rows)
    conn.commit()
    conn.close()


def _base_evidence_bundle(hist_ctx: dict) -> dict:
    return {
        "source": "scan",
        "quantitative_trade": {
            "symbol": "SOLUSDT",
            "timeframe": "4h",
            "direction": "Short",
            "exchange": "hyperliquid",
            "market_regime": "TRENDING_DOWN",
            "higher_timeframe_bias": "HTF_BEARISH",
            "setup_family": "trend_continuation",
            "setup_score": 74,
            "entry_zone": [140.0, 142.0],
            "stop_loss": 148.0,
            "take_profit_1": 130.0,
            "take_profit_2": 120.0,
            "rr1": 1.6,
            "rr2": 3.0,
        },
        "target_execution": {"execution_mode": "two_stage_50_50"},
        "historical_performance_context": hist_ctx,
    }


class HistoricalIntelligenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "hi_test.sqlite"
        _make_test_db(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_disabled_flag_preserves_existing_behavior(self) -> None:
        svc = HistoricalIntelligenceService(enabled=False, store_path=self.db_path)
        res = svc.evaluate_signal(direction="SHORT", timeframe="4h", setup_family="trend_continuation")
        self.assertIsNone(res)

    def test_exact_matching_and_statistical_calculations(self) -> None:
        matcher = HistoricalMatcher(self.db_path, min_filled=25, min_independent_blocks=6, min_active_days=8)
        res = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
                market_regime="TRENDING_DOWN",
                btc_5d_aligned=1,
                btc_transition=0,
                breadth_band="HIGH",
                vol_band="LOW_Q1_Q3",
            )
        )
        self.assertEqual(res["matched_level"], 1)
        s = res["summary"]
        self.assertEqual(s["status"], "SUFFICIENT")
        self.assertEqual(s["denominators"]["total_opportunities"], 35)
        self.assertEqual(s["denominators"]["filled_trades"], 30)
        self.assertAlmostEqual(s["metrics"]["fill_rate_pct"], 85.7, places=1)
        self.assertAlmostEqual(s["metrics"]["positive_outcome_frequency_pct"], 66.7, places=1)
        self.assertAlmostEqual(s["metrics"]["avg_modeled_net_r_per_filled"], 0.667, places=3)
        self.assertEqual(s["metrics"]["profit_factor"], 3.0)
        self.assertIn("not calibrated future probabilities", s["disclaimer"])

    def test_temporal_leakage_and_holdout_prevention(self) -> None:
        matcher = HistoricalMatcher(self.db_path, min_filled=5, min_independent_blocks=2, min_active_days=3)
        # Query at Nov 10 12:00 -> only outcomes known BEFORE Nov 10 12:00 (Nov 1..9 = 9 filled)
        early = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-11-10T12:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
            )
        )
        self.assertEqual(early["summary"]["denominators"]["filled_trades"], 9)
        self.assertEqual(early["summary"]["observation_date_range_utc"][1], "2026-11-09")

        # Query AFTER Dec 10 holdout -> MUST still cap at RESEARCH_HOLDOUT_UTC and exclude row 9999 (net_r=99.0)!
        post_holdout = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-15T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
            )
        )
        self.assertEqual(post_holdout["effective_cutoff_utc"], RESEARCH_HOLDOUT_UTC)
        self.assertEqual(post_holdout["summary"]["denominators"]["filled_trades"], 30)
        self.assertLess(post_holdout["summary"]["metrics"]["total_modeled_net_r"], 30.0)

    def test_hierarchical_fallback_and_insufficient_evidence(self) -> None:
        matcher = HistoricalMatcher(self.db_path, min_filled=25, min_independent_blocks=6, min_active_days=8)
        # Query with non-existent vol_band="HIGH_Q4" -> falls back from Level 1 to Level 2!
        res = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
                market_regime="TRENDING_DOWN",
                btc_5d_aligned=1,
                btc_transition=0,
                breadth_band="HIGH",
                vol_band="HIGH_Q4",
            )
        )
        self.assertEqual(res["matched_level"], 2)
        self.assertEqual(res["summary"]["status"], "SUFFICIENT")

        # Query for LONG -> 0 rows -> INSUFFICIENT_EVIDENCE with percentages withheld
        insuff = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="LONG",
                timeframe="4h",
                setup_family="trend_continuation",
            )
        )
        self.assertEqual(insuff["summary"]["status"], "INSUFFICIENT_EVIDENCE")
        self.assertTrue(insuff["summary"]["percentages_withheld"])
        self.assertIsNone(insuff["summary"]["metrics"])

    def test_version_and_modeled_outcome_separation(self) -> None:
        matcher = HistoricalMatcher(self.db_path, min_filled=10, min_independent_blocks=3, min_active_days=5)
        v1 = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
                strategy_version="039fae5e",
            )
        )
        self.assertEqual(v1["summary"]["denominators"]["filled_trades"], 15)

        svc = HistoricalIntelligenceService(
            enabled=True, store_path=self.db_path, min_filled=25, min_independent_blocks=6, min_active_days=8
        )
        out = svc.evaluate_signal(
            direction="SHORT",
            timeframe="4h",
            setup_family="trend_continuation",
            market_regime="TRENDING_DOWN",
            query_timestamp_utc="2026-12-05T00:00:00+00:00",
            btc_5d_return=-0.04,
            btc_24h_return=-0.01,
            atr_percentile=0.30,
            same_direction_24h_signals=14,
            include_modeled_research=True,
        )
        assert out is not None
        self.assertEqual(out["recorded_production_a1"]["outcome_kind"], "verified_production")
        self.assertEqual(out["modeled_research_separate"]["modeled_c2"]["outcome_kind"], "modeled_research")
        self.assertNotEqual(
            out["recorded_production_a1"]["summary"]["metrics"]["positive_outcome_frequency_pct"],
            out["modeled_research_separate"]["modeled_c2"]["summary"]["metrics"]["positive_outcome_frequency_pct"],
        )

    def test_missing_features_handled_gracefully(self) -> None:
        ctx = build_market_intelligence(direction="SHORT")
        self.assertEqual(ctx["btc_5d_alignment"], "UNKNOWN")
        self.assertEqual(ctx["trend_transition_status"], "UNKNOWN")
        self.assertEqual(ctx["market_breadth_band"], "UNKNOWN")
        self.assertEqual(ctx["warnings"], [])

    def test_live_context_extraction_no_leakage_and_no_beta_claim(self) -> None:
        from datetime import datetime, timedelta, timezone
        from app.services.historical_intelligence import extract_live_decision_context

        t0 = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
        btc_rows, sym_rows = [], []
        price_b, price_s = 100000.0, 100.0
        for i in range(45):
            dt = t0 + timedelta(hours=4 * i)
            step = (0.994 if i % 2 == 0 else 1.001) if i < 40 else 1.50  # Huge future jump after bar 39!
            price_b *= step
            price_s *= step * 0.9995
            btc_rows.append({"timestamp": dt, "open": price_b, "high": price_b * 1.005, "low": price_b * 0.995, "close": price_b})
            sym_rows.append({"timestamp": dt, "open": price_s, "high": price_s * 1.01, "low": price_s * 0.99, "close": price_s})
        dec_at = t0 + timedelta(hours=4 * 40)  # Bars 0..39 closed; bar 40+ MUST be excluded!
        ctx = extract_live_decision_context(
            idea={"direction": "SHORT", "timeframe": "4h", "setup_family": "trend_continuation", "market_regime": "TRENDING_DOWN"},
            symbol_df=sym_rows,
            btc_df=btc_rows,
            active_trades=[{"direction": "SHORT", "lifecycle_status": "active"}] * 12,
            recent_signals_24h=[{"direction": "SHORT", "decision_at": (dec_at - timedelta(hours=2)).isoformat()}] * 11,
            decision_at=dec_at,
        )
        self.assertLess(ctx["btc_5d_return"], 0.0)
        self.assertLess(ctx["btc_24h_return"], 0.0)
        self.assertGreater(ctx["btc_correlation_30bar"], 0.9)
        self.assertEqual(ctx["same_direction_open_exposure"], 12)
        self.assertEqual(ctx["same_direction_24h_signals"], 11)
        self.assertIsNotNone(ctx["atr_percentile"])

        mc = build_market_intelligence(
            direction="SHORT",
            btc_5d_return=ctx["btc_5d_return"],
            btc_24h_return=ctx["btc_24h_return"],
            btc_correlation_30bar=ctx["btc_correlation_30bar"],
            same_direction_open_exposure=ctx["same_direction_open_exposure"],
        )
        for w in mc["warnings"]:
            self.assertNotIn("beta", w.lower())

    def test_dropped_conditions_production_isolation_and_cache_fingerprint(self) -> None:
        svc = HistoricalIntelligenceService(
            enabled=True, store_path=self.db_path, min_filled=25, min_independent_blocks=6, min_active_days=8
        )
        # Default production call omits modeled_research_separate and discloses dropped vol_band
        out1 = svc.evaluate_signal(
            direction="SHORT", timeframe="4h", setup_family="trend_continuation",
            market_regime="TRENDING_DOWN", query_timestamp_utc="2026-12-05T00:00:00+00:00",
            btc_5d_return=-0.03, btc_24h_return=-0.01, atr_percentile=0.85, same_direction_24h_signals=14,
        )
        assert out1 is not None
        self.assertNotIn("modeled_research_separate", out1)
        self.assertEqual(out1["recorded_production_a1"]["dropped_conditions"], ["vol_band"])
        self.assertTrue(any("dropped contextual conditions: vol_band" in l for l in out1["recorded_production_a1"]["summary"]["limitations"]))

        # Different market context produces a different cache fingerprint
        out2 = svc.evaluate_signal(
            direction="SHORT", timeframe="4h", setup_family="trend_continuation",
            market_regime="TRENDING_DOWN", query_timestamp_utc="2026-12-05T00:00:00+00:00",
            btc_5d_return=-0.03, btc_24h_return=+0.02, atr_percentile=0.30, same_direction_24h_signals=14,
        )
        self.assertNotEqual(svc.context_fingerprint(out1), svc.context_fingerprint(out2))

    def test_signal_invariance_enabled_vs_disabled(self) -> None:
        raw_signal = {
            "symbol": "SOLUSDT", "direction": "Short", "timeframe": "4h",
            "entry_zone": [140.0, 142.0], "stop_loss": 148.0, "take_profit_1": 130.0, "take_profit_2": 120.0,
            "setup_score": 74, "strategy_decision": "TRADE", "entry_status": "READY",
        }
        snapshot_before = json.dumps(raw_signal, sort_keys=True)
        svc_on = HistoricalIntelligenceService(enabled=True, store_path=self.db_path)
        svc_off = HistoricalIntelligenceService(enabled=False, store_path=self.db_path)
        _ = svc_off.evaluate_signal(direction="SHORT", timeframe="4h", query_timestamp_utc="2026-12-05T00:00:00+00:00")
        _ = svc_on.evaluate_signal(direction="SHORT", timeframe="4h", query_timestamp_utc="2026-12-05T00:00:00+00:00")
        self.assertEqual(json.dumps(raw_signal, sort_keys=True), snapshot_before)

    def test_ai_numerical_consistency_and_fallback(self) -> None:
        svc = HistoricalIntelligenceService(
            enabled=True, store_path=self.db_path, min_filled=25, min_independent_blocks=6, min_active_days=8
        )
        hist_ok = svc.evaluate_signal(
            direction="SHORT",
            timeframe="4h",
            setup_family="trend_continuation",
            market_regime="TRENDING_DOWN",
            query_timestamp_utc="2026-12-05T00:00:00+00:00",
            btc_5d_return=-0.03,
            btc_24h_return=-0.01,
        )
        bundle = _base_evidence_bundle(hist_ok)

        # 1. Fabricated historical win rate (91.4%) must be REJECTED
        bad_json = json.dumps({
            "paragraphs": [
                "SOLUSDT trades in a downtrending 4H structure with bearish higher-timeframe alignment supporting this short continuation into the $140–$142 entry band.",
                "Historically, comparable setups achieved a fabricated 91.4% win rate with +2.85R average return across prior cycles, reinforcing the current trade structure.",
                "Execution scales 50% at TP1 ($130, 1.6R) and retains a 50% runner toward TP2 ($120, 3.0R), with structural stop protection placed at $148 to cap adverse risk.",
            ]
        })
        rep, issues = validate_llm_research(bad_json, bundle)
        self.assertIsNone(rep)
        self.assertTrue(any("91.4%" in i or "2.85R" in i for i in issues))

        # 2. Calibrated future probability phrasing must be REJECTED
        prob_json = json.dumps({
            "paragraphs": [
                "SOLUSDT trades in a downtrending 4H structure with bearish higher-timeframe alignment supporting this short continuation into the $140–$142 entry band.",
                "Comparable past observations give this trade a 66.7% probability of winning with a +0.667R expected payoff based on prior fills.",
                "Execution scales 50% at TP1 ($130, 1.6R) and retains a 50% runner toward TP2 ($120, 3.0R), with structural stop protection placed at $148 to cap adverse risk.",
            ]
        })
        rep2, issues2 = validate_llm_research(prob_json, bundle)
        self.assertIsNone(rep2)
        self.assertTrue(any("calibrated future probabilities" in i for i in issues2))

        # 3. Deterministic fallback produces trader-friendly multi-asset narrative without repeating card decimals
        det = build_deterministic_research(bundle)
        self.assertIn("multi-asset", det.narrative.lower())
        self.assertIn("solusdt-only", det.narrative.lower())
        self.assertIn("do not predict future results", det.narrative.lower())
        self.assertNotIn("66.7%", det.narrative)
        self.assertEqual(hist_ok["recorded_production_a1"]["summary"]["metrics"]["positive_outcome_frequency_pct"], 66.7)

        # 4. Under INSUFFICIENT_EVIDENCE, deterministic fallback withholds percentages
        hist_insuff = svc.evaluate_signal(
            direction="LONG",
            timeframe="4h",
            setup_family="trend_continuation",
            query_timestamp_utc="2026-12-05T00:00:00+00:00",
        )
        det_insuff = build_deterministic_research(_base_evidence_bundle(hist_insuff))
        self.assertIn("too few filled setups", det_insuff.narrative.lower())
        self.assertNotIn("%", det_insuff.paragraphs[-1])

    def test_causal_24h_breadth_deduplication_and_no_leakage(self) -> None:
        from app.services.historical_intelligence import (
            count_causal_24h_canonical_signals,
            ensure_historical_intelligence_schema,
            extract_live_decision_context,
        )

        app_db = Path(self.tmp.name) / "app_breadth.sqlite"
        conn = sqlite3.connect(app_db)
        conn.execute(
            """
            CREATE TABLE trade_ideas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                exchange TEXT NOT NULL,
                direction TEXT NOT NULL,
                strategy_decision TEXT,
                entry_status TEXT,
                opportunity_key TEXT,
                signal_candle_time TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        ensure_historical_intelligence_schema(conn)
        # Verify additive breadth index exists
        idx_names = {r[1] for r in conn.execute("PRAGMA index_list(trade_ideas)").fetchall()}
        self.assertIn("idx_trade_ideas_breadth_24h", idx_names)

        rows = [
            # 1. Valid SHORT (space timestamp) + duplicate scan with same opportunity_key -> counts once
            ("SOLUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "READY", "opp-sol-1", "2026-11-20T12:00:00Z", "2026-11-20 12:05:00"),
            ("SOLUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "READY", "opp-sol-1", "2026-11-20T12:00:00Z", "2026-11-20 12:15:00"),
            # 2. Valid SHORT (ISO timestamp) without opportunity_key, duplicated -> counts once via fallback key
            ("ETHUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "READY", None, "2026-11-20T16:00:00Z", "2026-11-20T16:01:00+00:00"),
            ("ETHUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "READY", "", "2026-11-20T16:00:00Z", "2026-11-20T16:10:00+00:00"),
            # 3. Valid SHORT right at exact -24h boundary -> included
            ("AVAXUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "READY", "opp-avax-1", None, "2026-11-19 20:00:00"),
            # Excluded: 24h01m old
            ("LINKUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "READY", "opp-old", None, "2026-11-19 19:59:00"),
            # Excluded: 1m in the future (look-ahead!)
            ("ARBUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "READY", "opp-future", None, "2026-11-20T20:01:00+00:00"),
            # Excluded: SHADOW / PENDING / opposite direction / different timeframe
            ("SUIUSDT", "4h", "hyperliquid", "SHORT", "SHADOW", "READY", "opp-shadow", None, "2026-11-20 18:00:00"),
            ("OPUSDT", "4h", "hyperliquid", "SHORT", "TRADE", "PENDING", "opp-pending", None, "2026-11-20 18:00:00"),
            ("BTCUSDT", "4h", "hyperliquid", "LONG", "TRADE", "READY", "opp-long", None, "2026-11-20 18:00:00"),
            ("DOGEUSDT", "1h", "hyperliquid", "SHORT", "TRADE", "READY", "opp-1h", None, "2026-11-20 18:00:00"),
        ]
        conn.executemany(
            "INSERT INTO trade_ideas(symbol, timeframe, exchange, direction, strategy_decision, entry_status, opportunity_key, signal_candle_time, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()

        dec_ts = "2026-11-20T20:00:00+00:00"
        breadth = count_causal_24h_canonical_signals(conn, direction="SHORT", decision_at_utc=dec_ts, timeframe="4h")
        self.assertEqual(breadth, 3)

        # Active open exposure stays completely separate from causal 24h breadth
        ctx = extract_live_decision_context(
            idea={"direction": "SHORT", "timeframe": "4h"},
            active_trades=[{"direction": "SHORT", "lifecycle_status": "active"}] * 9,
            same_direction_24h_signals_override=breadth,
            decision_at=dec_ts,
        )
        self.assertEqual(ctx["same_direction_24h_signals"], 3)
        self.assertEqual(ctx["same_direction_open_exposure"], 9)
        conn.close()

    def test_decision_context_persistence_immutable_and_restart_cache_miss(self) -> None:
        from app.services.historical_intelligence import (
            SIGNAL_CONTEXT_SCHEMA_VERSION,
            load_decision_context,
            save_decision_context,
        )

        app_db = Path(self.tmp.name) / "app_persist.sqlite"
        conn = sqlite3.connect(app_db)
        orig_ctx = {
            "decision_at": "2026-11-20T20:00:00+00:00",
            "strategy_version": "039fae5e",
            "setup_family": "trend_continuation",
            "market_regime": "TRENDING_DOWN",
            "timeframe": "4h",
            "btc_5d_return": -0.042,
            "btc_24h_return": -0.015,
            "atr_percentile": 0.31,
            "btc_correlation_30bar": 0.88,
            "same_direction_open_exposure": 4,
            "same_direction_24h_signals": 12,
        }
        fp1 = save_decision_context(
            conn,
            signal_id="scan:hyperliquid:SOLUSDT:4h:SHORT:opp-1",
            context=orig_ctx,
            opportunity_key="opp-1",
            trade_idea_id=42,
        )
        # Attempt overwrite with different "current" market conditions -> MUST remain immutable
        mutated_ctx = dict(orig_ctx, btc_5d_return=+0.15, same_direction_24h_signals=99)
        fp2 = save_decision_context(
            conn,
            signal_id="scan:hyperliquid:SOLUSDT:4h:SHORT:opp-1",
            context=mutated_ctx,
            opportunity_key="opp-1",
            trade_idea_id=42,
        )
        conn.commit()
        conn.close()
        self.assertEqual(fp1, fp2)

        # Simulate process restart + cache miss by opening a brand-new connection
        conn2 = sqlite3.connect(app_db)
        for kwargs in (
            {"signal_id": "scan:hyperliquid:SOLUSDT:4h:SHORT:opp-1"},
            {"opportunity_key": "opp-1"},
            {"trade_idea_id": 42},
        ):
            loaded = load_decision_context(conn2, **kwargs)
            assert loaded is not None
            self.assertEqual(loaded["btc_5d_return"], -0.042)
            self.assertEqual(loaded["same_direction_24h_signals"], 12)
            self.assertEqual(loaded["strategy_version"], "039fae5e")
            self.assertEqual(loaded["schema_version"], SIGNAL_CONTEXT_SCHEMA_VERSION)
            self.assertEqual(loaded["context_fingerprint"], fp1)

        # Legacy signal with no persisted snapshot returns None (never reconstructs from current market)
        self.assertIsNone(load_decision_context(conn2, signal_id="scan:legacy:BTCUSDT:4h:LONG"))
        conn2.close()

    def test_strategy_version_mapping_wider_fallback_and_v4_isolation(self) -> None:
        matcher = HistoricalMatcher(self.db_path, min_filled=10, min_independent_blocks=3, min_active_days=5)

        # 1. Exact commit hash matches strictly
        exact = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
                strategy_version="039fae5e",
                cohort="verified_a1_wider",
            )
        )
        self.assertEqual(exact["version_match_mode"], "exact_version")
        self.assertEqual(exact["strategy_version_filter"], "039fae5e")
        self.assertNotIn("strategy_version", exact["dropped_conditions"])

        # 2. Live A1 tag ('v1') on wider cohort falls back with explicit label & disclosure
        wider_v1 = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
                strategy_version="v1",
                cohort="verified_a1_wider",
            )
        )
        self.assertEqual(wider_v1["version_match_mode"], "wider_a1_fallback")
        self.assertEqual(wider_v1["requested_strategy_version"], "v1")
        self.assertIsNone(wider_v1["strategy_version_filter"])
        self.assertIn("strategy_version", wider_v1["dropped_conditions"])
        self.assertEqual(wider_v1["summary"]["status"], "SUFFICIENT")
        self.assertTrue(any("not an exact version match" in l for l in wider_v1["summary"]["limitations"]))

        # 3. Incompatible setup_family ('breakout') is NEVER silently pooled with trend_continuation
        diff_fam = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="breakout",
                strategy_version="v1",
                cohort="verified_a1_wider",
            )
        )
        self.assertEqual(diff_fam["summary"]["status"], "INSUFFICIENT_EVIDENCE")
        self.assertIsNone(diff_fam["summary"]["metrics"])

        # 4. Incompatible future strategy version ('v4') NEVER falls back to A1 history
        v4_res = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
                strategy_version="v4",
                cohort="verified_a1_wider",
            )
        )
        self.assertEqual(v4_res["version_match_mode"], "exact_version_unmatched")
        self.assertEqual(v4_res["summary"]["status"], "INSUFFICIENT_EVIDENCE")
        self.assertIsNone(v4_res["summary"]["metrics"])

        # 5. Strict cohort NEVER silently widens 'v1'
        strict_v1 = matcher.match(
            HistoricalQuery(
                query_timestamp_utc="2026-12-05T00:00:00+00:00",
                direction="SHORT",
                timeframe="4h",
                setup_family="trend_continuation",
                strategy_version="v1",
                cohort="verified_a1_strict",
            )
        )
        self.assertEqual(strict_v1["version_match_mode"], "exact_version_unmatched")
        self.assertEqual(strict_v1["summary"]["status"], "INSUFFICIENT_EVIDENCE")

    def test_get_or_schedule_hits_hi_fingerprint_cache(self) -> None:
        try:
            import asyncio
            from app.config import Settings
            from app.services.ai_research.service import AIResearchService
            from app.services.ai_research.store import AIResearchStore
        except ModuleNotFoundError:
            self.skipTest("pydantic_settings not installed in bare unittest env")

        store = AIResearchStore(db_path=Path(self.tmp.name) / "ai_hi_cache.db")
        settings = Settings(
            openrouter_enabled=False,
            historical_intelligence_enabled=True,
            historical_intelligence_store_path=str(self.db_path),
            historical_intelligence_min_filled=10,
            historical_intelligence_min_independent_blocks=3,
            historical_intelligence_min_active_days=5,
        )
        svc = AIResearchService(settings=settings, store=store)
        idea = {
            "symbol": "SOLUSDT",
            "exchange": "hyperliquid",
            "timeframe": "4h",
            "direction": "Short",
            "entry_zone": [140.0, 142.0],
            "stop_loss": 148.0,
            "take_profit_1": 130.0,
            "take_profit_2": 120.0,
            "risk_reward_ratio": 2.5,
            "setup_score": 76,
            "setup_family": "trend_continuation",
            "market_regime": "TRENDING_DOWN",
            "strategy_version": "v1",
            "strategy_decision": "TRADE",
            "entry_status": "READY",
            "created_at": "2026-12-05T00:00:00+00:00",
        }
        ctx = {
            "decision_at": "2026-12-05T00:00:00+00:00",
            "strategy_version": "v1",
            "setup_family": "trend_continuation",
            "market_regime": "TRENDING_DOWN",
            "timeframe": "4h",
            "btc_5d_return": -0.04,
            "btc_24h_return": -0.01,
        }
        env1 = asyncio.run(svc.generate_for_signal(idea, source="scan", analysis_context=ctx))
        env2 = asyncio.run(svc.get_or_schedule(idea, source="scan", analysis_context=ctx))
        assert env1 is not None and env2 is not None
        self.assertTrue(env2.cached)
        self.assertIsNotNone(env2.historical_performance_context)
        self.assertEqual(env2.fingerprint, env1.fingerprint)


if __name__ == "__main__":
    unittest.main()
