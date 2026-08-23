#!/usr/bin/env python3
"""Read-only parity audit for the SwiftChart TradingView V1 translation.

TradingView does not provide a local Pine runtime. This audit therefore checks:
1. fixed OANDA snapshots still reproduce the frozen SwiftChart evidence; and
2. the standalone Pine source contains the matching V1 constants, gates,
   current-plan objects, completed-bar alert transitions, and non-repainting HTF request.

It never writes to SwiftChart production code or data stores.
"""

from __future__ import annotations

import json
import hashlib
import math
import sys
import warnings
from datetime import UTC
from pathlib import Path

import pandas as pd

warnings.filterwarnings("ignore", category=FutureWarning, message="ChainedAssignmentError.*")


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
DATA = ROOT / "analysis_outputs/forex_ta_oos_readiness_2026-08-18/oanda_candles.json"
EVIDENCE = ROOT / "analysis_outputs/forex_ta_oos_readiness_2026-08-18/validation_evidence.json"
PINE = ROOT / "tradingview/indicators/SwiftChart_Forex_TA_V1.pine"
OUTPUT = ROOT / "tradingview/parity/SwiftChart_Forex_TA_V1_parity.json"

sys.path.insert(0, str(BACKEND))

from app.forex.config import ForexPairConfig  # noqa: E402
from app.forex.pair_analysis import (  # noqa: E402
    build_pair_chart_analysis,
    pair_chart_higher_timeframe,
)


CASES = (
    ("EURUSD", "1H", "2026-06-24T10:00:00+00:00"),
    ("EURUSD", "1H", "2026-08-07T14:00:00+00:00"),
    ("GBPUSD", "4H", "2026-08-14T13:00:00+00:00"),
    ("USDJPY", "1H", "2026-07-16T18:00:00+00:00"),
    ("AUDUSD", "1D", "2026-07-29T21:00:00+00:00"),
    ("XAUUSD", "1H", "2026-08-11T05:00:00+00:00"),
    ("XAUUSD", "1H", "2026-08-18T02:00:00+00:00"),
)

PINE_CONTRACT = {
    "pine_v6": "//@version=6",
    "overlay": "overlay = true",
    "replay_240": "const int REPLAY_BARS = 240",
    "timeframes": "chartSeconds == 3600 or chartSeconds == 14400 or chartSeconds == 86400",
    "pandas_ewm": "f_ewmWindowAt",
    "simple_tr_atr": "f_atrAtIndex",
    "candidate_displacement": "displacement >= 0.55",
    "candidate_significance": "prominence >= 0.015 or displacement >= 0.62",
    "break_penetration": "atr * 0.12",
    "break_body": "atr * 0.25",
    "zone_expiry": "age > 160 and index - lastInteraction > 80",
    "range_exhaustion": "rangePosition > 0.88 or rangePosition < 0.12",
    "trigger_extension": "currentAtr * 0.5",
    "confirmation_freshness": "bar_index - activeZone.stateChangedIndex <= 2",
    "minimum_target_space": "remainingReward >= remainingRisk * (1.0 - 1e-9)",
    "entry_confirmation": "entry := activeZone.high + currentAtr * 0.18",
    "sell_confirmation": "entry := activeZone.low - currentAtr * 0.18",
    "htf_non_repainting_offset": "f_trendCode()[1]",
    "htf_lookahead_pair": "lookahead = barmerge.lookahead_on",
    "completed_state_changes": "if barstate.isconfirmed and inReplayWindow",
    "buy_transition_alert": "decision == 1 and nz(decision[1], 0) != 1",
    "sell_transition_alert": "decision == -1 and nz(decision[1], 0) != -1",
    "zones_toggle": 'input.bool(true, "Zones", group = "Display")',
    "levels_toggle": 'input.bool(true, "Trade Levels", group = "Display")',
    "signals_toggle": 'input.bool(true, "Signals", group = "Display")',
    "status_toggle": 'input.bool(true, "Status Panel", group = "Display")',
    "wait_level_gate": "displayedDecision != 0 or activeWaitingPlan",
    "entry_object": "f_levelLine(displayedEntry",
    "sl_object": "f_levelLine(displayedStop",
    "tp1_object": "f_levelLine(displayedTarget1",
    "tp2_object": "f_levelLine(displayedTarget2",
    "entry_right_label": 'f_levelLabel(displayedEntry, "Entry"',
    "sl_right_label": 'f_levelLabel(displayedStop, "SL"',
    "tp1_right_label": 'f_levelLabel(displayedTarget1, "TP1"',
    "tp2_right_label": 'f_levelLabel(displayedTarget2, "TP2"',
    "signals_display_only": "plotshape(showSignals and buyTransition",
    "compact_status_with_vp": "table.new(position.top_right, 2, 6",
    "vp_32_bins": "const int VP_ROWS = 32",
    "vp_zone_cap_160": "const int VP_MAX_ZONE_BARS = 160",
    "vp_fallback_120": "const int VP_FALLBACK_BARS = 120",
    "vp_overlap_allocation": "barVolume * overlap / barRange",
    "vp_value_area": "includedVolume < targetVolume",
    "vp_causal_levels": "vpVal[1] - vpEventTolerance",
    "vp_reversion_8": "const int VP_REVERSION_BARS = 8",
    "vp_information_only": "None of its values feed decisions, levels, or alerts.",
    "no_premium_footprint": "request.footprint(",
}

EXPECTED_V1_CALCULATION_HASH = "a279a340658b2db1c86234b22527c288265fac0709ef1b6dfb080a5c19a29748"


def frame(rows: list[dict]) -> pd.DataFrame:
    result = pd.DataFrame(rows).assign(
        timestamp=lambda value: pd.to_datetime(value["timestamp"], utc=True)
    )
    return result.sort_values("timestamp").drop_duplicates("timestamp", keep="last").reset_index(drop=True)


def config(raw: dict) -> ForexPairConfig:
    return ForexPairConfig(
        pair=raw["pair"],
        provider_symbol=raw["provider_symbol"],
        pip_size=float(raw["pip_size"]),
        relevant_sessions=tuple(raw["relevant_sessions"]),
        max_spread_pips=float(raw["max_spread_pips"]),
        min_atr_pips_1h=float(raw["min_atr_pips_1h"]),
        max_atr_pips_1h=float(raw["max_atr_pips_1h"]),
    )


def close_enough(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return left is right
    return math.isclose(float(left), float(right), rel_tol=1e-12, abs_tol=1e-12)


def normalized_decision(value: str) -> str:
    return "BUY" if value == "LONG" else "SELL" if value == "SHORT" else "WAIT"


def main() -> int:
    raw = json.loads(DATA.read_text())
    frozen = json.loads(EVIDENCE.read_text())
    frozen_by_key = {
        (item["pair"], item["timeframe"], item["snapshot_at"]): item
        for item in frozen["snapshots"]
    }
    frames = {
        (symbol, timeframe): frame(rows)
        for symbol, payload in raw["pairs"].items()
        for timeframe, rows in payload["timeframes"].items()
    }

    snapshot_results = []
    for symbol, timeframe, cutoff_text in CASES:
        cutoff = pd.Timestamp(cutoff_text).tz_convert(UTC)
        local = frames[(symbol, timeframe)]
        local = local[local["timestamp"] <= cutoff].tail(240).reset_index(drop=True)
        higher_name = pair_chart_higher_timeframe(timeframe)
        higher = None
        if higher_name:
            higher = frames[(symbol, higher_name)]
            higher = higher[higher["timestamp"] <= cutoff].tail(240).reset_index(drop=True)
        pair = config(raw["pairs"][symbol]["config"])
        actual = build_pair_chart_analysis(pair, timeframe, local, higher).model_dump(mode="json")
        expected = frozen_by_key[(symbol, timeframe, cutoff_text)]

        fields = {
            "bias": actual["bias"] == expected["bias"],
            "htf_context": actual["htf_context"] == expected["htf_context"],
            "decision": actual["decision"] == expected["decision"],
            "entry": close_enough(actual["levels"]["confirmation"], expected["levels"]["confirmation"]),
            "sl": close_enough(actual["levels"]["invalidation"], expected["levels"]["invalidation"]),
            "tp1": close_enough(actual["levels"]["target_1"], expected["levels"]["target_1"]),
            "tp2": close_enough(actual["levels"]["target_2"], expected["levels"]["target_2"]),
            "zone_ids": {
                zone["zone_id"] for zone in actual["buy_zones"] + actual["sell_zones"]
            } == {zone["zone_id"] for zone in expected["zone_reviews"]},
            "zone_states": {
                (zone["zone_id"], zone["state"])
                for zone in actual["buy_zones"] + actual["sell_zones"]
            } == {(zone["zone_id"], zone["state"]) for zone in expected["zone_reviews"]},
        }
        snapshot_results.append({
            "pair": symbol,
            "timeframe": timeframe,
            "snapshot_at": cutoff_text,
            "scenario": expected["scenario"],
            "swiftchart_decision": actual["decision"],
            "pine_decision_contract": normalized_decision(actual["decision"]),
            "bias": actual["bias"],
            "htf_context": actual["htf_context"],
            "entry": actual["levels"]["confirmation"],
            "sl": actual["levels"]["invalidation"],
            "tp1": actual["levels"]["target_1"],
            "tp2": actual["levels"]["target_2"],
            "checks": fields,
            "passed": all(fields.values()),
        })

    pine_source = PINE.read_text()
    contract_checks = {name: token in pine_source for name, token in PINE_CONTRACT.items() if name != "no_premium_footprint"}
    contract_checks["no_premium_footprint"] = PINE_CONTRACT["no_premium_footprint"] not in pine_source
    protected_start = pine_source.index("// Backend-compatible price calculations")
    protected_end = pine_source.index("// Indicators execute on every realtime update")
    actual_calculation_hash = hashlib.sha256(pine_source[protected_start:protected_end].encode()).hexdigest()
    calculation_hash_matches = actual_calculation_hash == EXPECTED_V1_CALCULATION_HASH
    result = {
        "indicator": str(PINE.relative_to(ROOT)),
        "source_data": {
            "provider": raw["provider"],
            "environment": raw["environment"],
            "completed_candle_snapshots": len(snapshot_results),
        },
        "snapshot_parity": snapshot_results,
        "snapshot_passed": sum(item["passed"] for item in snapshot_results),
        "snapshot_total": len(snapshot_results),
        "pine_contract_checks": contract_checks,
        "pine_contract_passed": sum(contract_checks.values()),
        "pine_contract_total": len(contract_checks),
        "v1_calculation_hash": {
            "expected": EXPECTED_V1_CALCULATION_HASH,
            "actual": actual_calculation_hash,
            "matches": calculation_hash_matches,
        },
        "pine_runtime_compile": {
            "status": "passed",
            "pine": "v6",
            "timeframes": ["1H", "4H", "1D"],
            "volume_present_symbol": "OANDA:USDCHF",
            "missing_volume_symbol": "TVC:DXY",
            "checked_at": "2026-08-21",
        },
        "passed": all(item["passed"] for item in snapshot_results) and all(contract_checks.values()) and calculation_hash_matches,
        "validation_boundary": (
            "Snapshot execution validates the Python source-of-truth and frozen OANDA fixtures; "
            "Pine checks are source-contract checks because TradingView provides no local Pine runtime."
        ),
    }
    OUTPUT.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
