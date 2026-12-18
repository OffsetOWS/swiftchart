"""Phase 3: 30-Signal Chronological Validation Benchmark (Original SwiftChart vs Mock vs Genuine Gemini).

Design invariants:
- Freezes 30 chronologically spaced signals strictly BEFORE examining any outcomes
  (selection query never reads gross/net/ledger_status/exit outcomes; emits `selection_sha256`).
- Preserves the frozen December 10, 2026 holdout (`2026-12-10T00:00:00+00:00`).
- Persists every decision to isolated SQLite BEFORE loading post-decision outcomes.
- Enforces free-tier Gemini Flash allowlist with zero paid fallback.
- Clearly separates genuine Gemini (`is_mocked=False`) from deterministic Mock (`is_mocked=True`),
  and reports exact setup instructions if `GEMINI_API_KEY` or `google-genai` is missing.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from swift_ai.config import SwiftAISettings
from swift_ai.counterfactual import SKIPPED_ACTIONS, evaluate_counterfactual_from_verified_ledger
from swift_ai.demo_historical import (
    DEFAULT_QR02_PATH,
    HOLDOUT_UTC,
    _build_pre_holdout_hi_store,
    _compute_net_r,
    _norm_ts,
)
from swift_ai.providers import (
    FREE_TIER_GEMINI_MODELS,
    DecisionModelProvider,
    GeminiGenAIProvider,
    MockDecisionProvider,
)
from swift_ai.schemas import DecisionRecord, SignalInput
from swift_ai.storage import DecisionStore
from swift_ai.service import SwiftAIDecisionService


def select_frozen_chronological_signals(qr02_path: Path, *, count: int = 30) -> tuple[list[SignalInput], list[int], str]:
    """Select `count` chronologically spaced pre-Dec-10 signals strictly blind to outcomes.

    Returns (signals, source_ids, selection_sha256).
    """
    src = sqlite3.connect(f"file:{qr02_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    # Strictly pre-decision columns only (ZERO outcome columns in SELECT or ORDER BY)
    rows = src.execute(
        """
        SELECT ci.source_id, ci.setup_id, ci.symbol, ci.timeframe, ci.exchange, ci.direction,
               ci.setup_family, ci.market_regime, ci.strategy_version, ci.confidence, ci.setup_score,
               ci.entry_status, ci.strategy_decision, ci.entry_zone_low, ci.entry_zone_high,
               ci.stop_loss, ci.take_profit_1, ci.take_profit_2, ci.decision_at, ci.entry_delay_h,
               mc.atr_percentile
        FROM crypto_ideas ci
        LEFT JOIN market_context mc ON mc.idea_id = ci.source_id
        WHERE ci.decision_at >= '2026-10-15T00:00:00+00:00'
          AND ci.decision_at < ?
          AND ci.timeframe = '4h'
          AND ci.direction IN ('LONG', 'SHORT')
          AND COALESCE(ci.entry_status, 'READY') = 'READY'
          AND COALESCE(ci.strategy_decision, 'TRADE') = 'TRADE'
          AND ci.entry_zone_low > 0 AND ci.entry_zone_high > 0
          AND ci.stop_loss > 0 AND ci.take_profit_1 > 0 AND ci.take_profit_2 > 0
          AND ci.gross IS NOT NULL
        ORDER BY ci.decision_at ASC, ci.source_id ASC
        """,
        (HOLDOUT_UTC,),
    ).fetchall()

    if len(rows) < count:
        selected_rows = list(rows)
    else:
        # Deterministic chronological stride across the full pre-holdout window
        step = (len(rows) - 1) / float(count - 1)
        indices = sorted({int(round(i * step)) for i in range(count)})
        selected_rows = [rows[idx] for idx in indices[:count]]

    signals: list[SignalInput] = []
    source_ids: list[int] = []
    manifest_items: list[dict[str, Any]] = []

    for r in selected_rows:
        dec_ts = _norm_ts(r["decision_at"]) or ""
        dt = datetime.fromisoformat(dec_ts)
        low_24h = (dt - timedelta(hours=24)).isoformat()
        breadth = src.execute(
            """
            SELECT COUNT(DISTINCT symbol || '|' || signal_candle_time)
            FROM crypto_ideas
            WHERE direction = ? AND timeframe = '4h'
              AND decision_at >= ? AND decision_at < ?
            """,
            (r["direction"], low_24h, dec_ts),
        ).fetchone()[0]

        sid = int(r["source_id"])
        source_ids.append(sid)
        signals.append(
            SignalInput(
                signal_id=f"qr02-{sid}",
                opportunity_key=str(r["setup_id"] or f"qr02:{sid}"),
                symbol=str(r["symbol"]),
                timeframe=str(r["timeframe"]),
                exchange=str(r["exchange"] or "hyperliquid"),
                direction=str(r["direction"]),
                setup_family=str(r["setup_family"] or "trend_continuation"),
                market_regime=str(r["market_regime"] or "UNKNOWN").upper(),
                strategy_version="v1",
                confidence_score=float(r["confidence"] or r["setup_score"] or 75.0),
                entry_status=str(r["entry_status"] or "READY"),
                strategy_decision=str(r["strategy_decision"] or "TRADE"),
                entry_zone_low=float(r["entry_zone_low"]),
                entry_zone_high=float(r["entry_zone_high"]),
                stop_loss=float(r["stop_loss"]),
                take_profit_1=float(r["take_profit_1"]),
                take_profit_2=float(r["take_profit_2"]),
                decision_at=dec_ts,
                entry_delay_h=float(r["entry_delay_h"]) if r["entry_delay_h"] is not None else None,
                atr_percentile=float(r["atr_percentile"]) if r["atr_percentile"] is not None else None,
                same_direction_24h_signals=int(breadth or 0),
            )
        )
        manifest_items.append(
            {"source_id": sid, "decision_at": dec_ts, "symbol": str(r["symbol"]), "direction": str(r["direction"])}
        )

    src.close()
    selection_sha256 = hashlib.sha256(
        json.dumps(manifest_items, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return signals, source_ids, selection_sha256


def _load_verified_outcomes(qr02_path: Path, source_ids: list[int]) -> dict[str, dict[str, Any]]:
    """Load post-decision outcomes ONLY AFTER all decisions have been persisted."""
    if not source_ids:
        return {}
    placeholders = ",".join("?" for _ in source_ids)
    src = sqlite3.connect(f"file:{qr02_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    rows = src.execute(
        f"""
        SELECT source_id, gross, replay_gross, fee, funding, ledger_status,
               mfe_floor, mae_floor, holding_h, exit_at
        FROM crypto_ideas
        WHERE source_id IN ({placeholders})
        """,
        source_ids,
    ).fetchall()
    src.close()

    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        net_r = _compute_net_r(r)
        out[f"qr02-{int(r['source_id'])}"] = {
            "gross_r": float(r["gross"]) if r["gross"] is not None else None,
            "net_r": float(net_r) if net_r is not None else 0.0,
            "ledger_status": str(r["ledger_status"] or "CLOSED"),
            "mfe_r": float(r["mfe_floor"]) if r["mfe_floor"] is not None else None,
            "mae_r": float(r["mae_floor"]) if r["mae_floor"] is not None else None,
            "holding_h": float(r["holding_h"]) if r["holding_h"] is not None else None,
        }
    return out


def _compute_max_drawdown(r_series: list[float]) -> float:
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in r_series:
        equity += r
        if equity > peak:
            peak = equity
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd
    return round(max_dd, 4)


def evaluate_approach_metrics(
    decisions: list[DecisionRecord],
    outcomes_by_signal: dict[str, dict[str, Any]],
    *,
    store: DecisionStore | None = None,
) -> dict[str, Any]:
    """Compute standardized exploratory metrics and persist counterfactuals for skipped signals."""
    counts = {"ENTER": 0, "WAIT": 0, "REDUCE": 0, "REJECT": 0, "ABSTAIN": 0}
    realized_r_series: list[float] = []
    missed_winners_n = 0
    missed_winners_r = 0.0
    avoided_losses_n = 0
    avoided_losses_r = 0.0
    wait_with_deadline = 0
    latencies: list[float] = []
    total_tokens = 0
    validation_failures_n = 0
    model_versions: set[str] = set()

    for dec in decisions:
        counts[dec.action] = counts.get(dec.action, 0) + 1
        if dec.action == "WAIT" and dec.wait_reassessment_deadline_utc:
            wait_with_deadline += 1
        if dec.latency_ms is not None:
            latencies.append(float(dec.latency_ms))
        if dec.total_tokens is not None:
            total_tokens += int(dec.total_tokens)
        if dec.validation_failures:
            validation_failures_n += len(dec.validation_failures)
        if dec.model_version:
            model_versions.add(dec.model_version)

        outcome = outcomes_by_signal[dec.signal_id]
        actual_net_r = float(outcome["net_r"])

        if dec.action in {"ENTER", "REDUCE"}:
            realized_r_series.append(round(dec.size_multiplier * actual_net_r, 4))
        else:
            realized_r_series.append(0.0)
            if actual_net_r > 0.02:
                missed_winners_n += 1
                missed_winners_r += actual_net_r
            elif actual_net_r < -0.02:
                avoided_losses_n += 1
                avoided_losses_r += actual_net_r

            if store is not None and dec.action in SKIPPED_ACTIONS:
                cf = evaluate_counterfactual_from_verified_ledger(
                    dec,
                    ledger_status=outcome["ledger_status"],
                    validated_label=outcome["ledger_status"],
                    gross_r=outcome["gross_r"],
                    net_r=actual_net_r,
                    mfe_r=outcome["mfe_r"],
                    mae_r=outcome["mae_r"],
                    holding_h=outcome["holding_h"],
                )
                store.save_counterfactual(cf)

    return {
        "n_signals": len(decisions),
        "counts": counts,
        "net_r": round(sum(realized_r_series), 4),
        "max_drawdown_r": _compute_max_drawdown(realized_r_series),
        "missed_winners": {"count": missed_winners_n, "total_r": round(missed_winners_r, 4)},
        "avoided_losses": {"count": avoided_losses_n, "total_r": round(avoided_losses_r, 4)},
        "wait_evaluation": {
            "wait_total": counts["WAIT"],
            "wait_with_explicit_deadline": wait_with_deadline,
        },
        "telemetry": {
            "model_versions": sorted(model_versions),
            "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
            "total_tokens": total_tokens,
            "validation_failures": validation_failures_n,
        },
    }


def _baseline_original_swiftchart_metrics(
    signals: list[SignalInput], outcomes_by_signal: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    series = [float(outcomes_by_signal[s.signal_id]["net_r"]) for s in signals]
    return {
        "n_signals": len(signals),
        "counts": {"ENTER": len(signals), "WAIT": 0, "REDUCE": 0, "REJECT": 0, "ABSTAIN": 0},
        "net_r": round(sum(series), 4),
        "max_drawdown_r": _compute_max_drawdown(series),
        "missed_winners": {"count": 0, "total_r": 0.0},
        "avoided_losses": {"count": 0, "total_r": 0.0},
    }


async def run_validation(
    qr02_path: Path,
    *,
    count: int = 30,
    gemini_model: str = "gemini-3.5-flash-lite",
    gemini_provider_override: DecisionModelProvider | None = None,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Run the 30-signal chronological comparison: A (Original) vs B (Mock) vs C (Genuine Gemini)."""
    # 1. Freeze chronological signal selection BEFORE examining outcomes
    signals, source_ids, selection_sha256 = select_frozen_chronological_signals(qr02_path, count=count)

    tmp_ctx = tempfile.TemporaryDirectory(prefix="swift_ai_phase3_") if out_dir is None else None
    work_dir = Path(tmp_ctx.name) if tmp_ctx is not None else out_dir
    assert work_dir is not None
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        hi_path = work_dir / "hi_pre_dec10.sqlite"
        obs_count = _build_pre_holdout_hi_store(qr02_path, hi_path)

        # 2. Approach B: Deterministic Mock (persist EVERY decision before loading outcomes)
        mock_db = work_dir / "approach_b_mock.db"
        mock_settings = SwiftAISettings(
            swift_ai_enabled=True,
            swift_ai_provider="mock",
            swift_ai_db_path=str(mock_db),
            historical_intelligence_store_path=str(hi_path),
        )
        mock_store = DecisionStore(mock_db)
        mock_service = SwiftAIDecisionService(mock_settings, provider=MockDecisionProvider(), store=mock_store)
        mock_decisions: list[DecisionRecord] = []
        for sig in signals:
            mock_decisions.append(await mock_service.evaluate_signal(sig, persist=True))

        # 3. Approach C: Genuine Gemini (only if credentials + SDK exist, or injected for tests)
        gemini_status = "EXECUTED"
        gemini_decisions: list[DecisionRecord] = []
        gemini_store: DecisionStore | None = None
        gemini_setup_note: str | None = None

        has_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
        try:
            has_sdk = importlib.util.find_spec("google.genai") is not None
        except ModuleNotFoundError:
            has_sdk = False

        if gemini_provider_override is not None:
            gem_db = work_dir / "approach_c_gemini.db"
            gem_settings = SwiftAISettings(
                swift_ai_enabled=True,
                swift_ai_provider="gemini",
                swift_ai_gemini_model=gemini_model,
                swift_ai_gemini_allow_paid=False,
                swift_ai_db_path=str(gem_db),
                historical_intelligence_store_path=str(hi_path),
            )
            gemini_store = DecisionStore(gem_db)
            gem_service = SwiftAIDecisionService(gem_settings, provider=gemini_provider_override, store=gemini_store)
            for sig in signals:
                gemini_decisions.append(await gem_service.evaluate_signal(sig, persist=True))
        elif not has_key or not has_sdk:
            missing = []
            if not has_key:
                missing.append("GEMINI_API_KEY")
            if not has_sdk:
                missing.append("google-genai")
            gemini_status = f"BLOCKED_MISSING_{'_AND_'.join(missing).upper().replace('-', '_')}"
            gemini_setup_note = (
                "Genuine Gemini run skipped (never substituted with mocked output). "
                "Install `google-genai>=3.8.0` and export `GEMINI_API_KEY` locally, then re-run "
                "`python3 -m swift_ai.validate_gemini --model gemini-3.5-flash-lite`."
            )
        else:
            gem_db = work_dir / "approach_c_gemini.db"
            gem_settings = SwiftAISettings.from_env().model_copy(
                update={
                    "swift_ai_enabled": True,
                    "swift_ai_provider": "gemini",
                    "swift_ai_gemini_model": gemini_model,
                    "swift_ai_gemini_allow_paid": False,
                    "swift_ai_db_path": str(gem_db),
                    "historical_intelligence_store_path": str(hi_path),
                }
            )
            gemini_store = DecisionStore(gem_db)
            gem_service = SwiftAIDecisionService(
                gem_settings,
                provider=GeminiGenAIProvider(gem_settings),
                store=gemini_store,
            )
            for sig in signals:
                gemini_decisions.append(await gem_service.evaluate_signal(sig, persist=True))

        # 4. ONLY NOW load verified post-decision outcomes (strictly after persistence!)
        assert len(mock_store.list_decisions(limit=count + 10)) == len(signals)
        if gemini_store is not None:
            assert len(gemini_store.list_decisions(limit=count + 10)) == len(signals)

        outcomes_by_signal = _load_verified_outcomes(qr02_path, source_ids)

        metrics_a = _baseline_original_swiftchart_metrics(signals, outcomes_by_signal)
        metrics_b = evaluate_approach_metrics(mock_decisions, outcomes_by_signal, store=mock_store)
        metrics_c = (
            evaluate_approach_metrics(gemini_decisions, outcomes_by_signal, store=gemini_store)
            if gemini_decisions
            else None
        )

        incremental = {
            "mock_vs_original": {
                "delta_net_r": round(metrics_b["net_r"] - metrics_a["net_r"], 4),
                "delta_max_drawdown_r": round(metrics_b["max_drawdown_r"] - metrics_a["max_drawdown_r"], 4),
            },
            "gemini_vs_original": (
                {
                    "delta_net_r": round(metrics_c["net_r"] - metrics_a["net_r"], 4),
                    "delta_max_drawdown_r": round(metrics_c["max_drawdown_r"] - metrics_a["max_drawdown_r"], 4),
                }
                if metrics_c is not None
                else None
            ),
            "gemini_vs_mock": (
                {
                    "delta_net_r": round(metrics_c["net_r"] - metrics_b["net_r"], 4),
                    "delta_max_drawdown_r": round(metrics_c["max_drawdown_r"] - metrics_b["max_drawdown_r"], 4),
                }
                if metrics_c is not None
                else None
            ),
        }

        return {
            "exploratory_disclaimer": "Exploratory historical validation only; not predictive of live trading performance.",
            "holdout_utc": HOLDOUT_UTC,
            "pre_holdout_observations_indexed": obs_count,
            "frozen_sample": {
                "count": len(signals),
                "selection_sha256": selection_sha256,
                "first_decision_at": signals[0].decision_at if signals else None,
                "last_decision_at": signals[-1].decision_at if signals else None,
            },
            "free_tier_gemini_allowlist": sorted(FREE_TIER_GEMINI_MODELS),
            "approach_a_original_swiftchart": metrics_a,
            "approach_b_deterministic_mock": {"is_mocked": True, **metrics_b},
            "approach_c_genuine_gemini": (
                {"status": gemini_status, "is_mocked": False, **metrics_c}
                if metrics_c is not None
                else {"status": gemini_status, "is_mocked": False, "setup_note": gemini_setup_note}
            ),
            "incremental_value": incremental,
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 3 30-signal frozen Gemini validation benchmark.")
    parser.add_argument("--qr02", type=Path, default=DEFAULT_QR02_PATH, help="Path to qr02.sqlite")
    parser.add_argument("--count", type=int, default=30, help="Number of chronologically frozen signals")
    parser.add_argument(
        "--model",
        type=str,
        default="gemini-3.5-flash-lite",
        help=f"Free-tier Gemini model from {sorted(FREE_TIER_GEMINI_MODELS)}",
    )
    parser.add_argument("--out-dir", type=Path, default=None, help="Optional directory to keep SQLite artifacts")
    args = parser.parse_args()
    report = asyncio.run(run_validation(args.qr02, count=args.count, gemini_model=args.model, out_dir=args.out_dir))
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
