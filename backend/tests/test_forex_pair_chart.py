from __future__ import annotations

from datetime import UTC

import numpy as np
import pandas as pd
import pytest

from app.forex.config import SUPPORTED_FOREX_PAIRS
from app.forex.pair_analysis import (
    StatefulZoneEngine,
    ZoneRecord,
    _confirmation_is_recent,
    _entry_requirements_pass,
    _first_target,
    _has_remaining_target_space,
    _htf_context,
    _resolve_bias,
    _trigger_is_overextended,
    _zone_state,
    build_pair_chart_analysis,
    pair_chart_higher_timeframe,
    pair_display_name,
)


def _zone(
    *,
    side: str = "DEMAND",
    zone_id: str = "eurusd_1h_demand_20260801T0000",
    state: str = "ACTIVE",
    strength: float = 80,
    created_index: int = 0,
    role_reversed_from: str | None = None,
) -> ZoneRecord:
    timestamp = pd.Timestamp("2026-08-01T00:00:00Z")
    return ZoneRecord(
        zone_id=zone_id,
        symbol="EURUSD",
        timeframe="1H",
        side=side,
        low=1.1000,
        high=1.1010,
        created_index=created_index,
        created_at=timestamp,
        origin_index=0,
        origin_at=timestamp,
        origin_atr=0.001,
        base_strength=strength,
        displacement_atr=1.5,
        prominence_atr=0.2,
        state=state,
        strength=strength,
        role_reversed_from=role_reversed_from,
        last_exit_index=0,
        last_exit_at=timestamp,
    )


def _candle(index: int, *, open_: float, high: float, low: float, close: float) -> pd.Series:
    return pd.Series({
        "timestamp": pd.Timestamp("2026-08-01T00:00:00Z") + pd.Timedelta(hours=index),
        "open": open_, "high": high, "low": low, "close": close,
    })


def _frame(periods: int = 180, frequency: str = "h") -> pd.DataFrame:
    index = np.arange(periods)
    trend = 1.08 + index * 0.00035
    wave = np.sin(index / 5) * 0.0022
    close = trend + wave
    open_ = close - np.cos(index / 4) * 0.0004
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-07-01", periods=periods, freq=frequency, tz=UTC),
        "open": open_,
        "high": np.maximum(open_, close) + 0.0008,
        "low": np.minimum(open_, close) - 0.0008,
        "close": close,
        "volume": np.full(periods, 100),
    })


def test_pair_display_name_supports_gold_search_label():
    assert pair_display_name("XAUUSD") == "Gold / US Dollar"


def test_pair_chart_contract_contains_candles_zones_and_levels():
    frame = _frame()
    response = build_pair_chart_analysis(
        SUPPORTED_FOREX_PAIRS["EURUSD"],
        "1H",
        frame,
        frame.iloc[::4].reset_index(drop=True),
    )

    assert response.symbol == "EURUSD"
    assert response.timeframe == "1H"
    assert response.bias in {"BULLISH", "BEARISH", "NEUTRAL"}
    assert response.decision in {
        "LONG", "SHORT", "WAIT", "WAIT_FOR_RETEST", "WAIT_FOR_REJECTION", "NO_TRADE"
    }
    assert len(response.candles) == len(frame)
    assert response.buy_zones or response.sell_zones
    assert response.levels.target_1 is not None
    assert response.summary
    if response.levels.target_1 is not None and response.levels.target_2 is not None:
        if response.bias == "BULLISH":
            assert response.levels.target_2 > response.levels.target_1
        elif response.bias == "BEARISH":
            assert response.levels.target_2 < response.levels.target_1


def test_zone_state_distinguishes_touch_sweep_reclaim_and_invalidation():
    base = pd.DataFrame([
        {"open": 1.1020, "high": 1.1030, "low": 1.1015, "close": 1.1025},
    ])
    touched = pd.concat([base, pd.DataFrame([{"open": 1.1020, "high": 1.1022, "low": 1.1008, "close": 1.1012}])], ignore_index=True)
    swept = pd.concat([base, pd.DataFrame([{"open": 1.1015, "high": 1.1020, "low": 1.0997, "close": 1.1005}])], ignore_index=True)
    reclaimed = pd.concat([base, pd.DataFrame([{"open": 1.1005, "high": 1.1020, "low": 1.0997, "close": 1.1015}])], ignore_index=True)
    invalidated = pd.concat([base, pd.DataFrame([{"open": 1.1005, "high": 1.1008, "low": 1.0980, "close": 1.0985}])], ignore_index=True)

    assert _zone_state(touched, 1.1000, 1.1010, "buy", 0.0010) == "TOUCHED"
    assert _zone_state(swept, 1.1000, 1.1010, "buy", 0.0010) == "SWEPT"
    assert _zone_state(reclaimed, 1.1000, 1.1010, "buy", 0.0010) == "RECLAIMED"
    assert _zone_state(invalidated, 1.1000, 1.1010, "buy", 0.0010) == "INVALIDATED"


def test_zone_stays_invalidated_after_price_returns():
    frame = pd.DataFrame([
        {"open": 1.1020, "high": 1.1030, "low": 1.1015, "close": 1.1025},
        {"open": 1.1000, "high": 1.1002, "low": 1.0980, "close": 1.0985},
        {"open": 1.0990, "high": 1.1015, "low": 1.0988, "close": 1.1005},
    ])

    assert _zone_state(frame, 1.1000, 1.1010, "buy", 0.0010) == "INVALIDATED"


def test_remaining_target_space_requires_at_least_one_risk_unit():
    assert _has_remaining_target_space("BULLISH", 1.1010, 1.1000, 1.1020)
    assert not _has_remaining_target_space("BULLISH", 1.1018, 1.1000, 1.1020)
    assert _has_remaining_target_space("BEARISH", 1.0990, 1.1000, 1.0980)
    assert not _has_remaining_target_space("BEARISH", 1.0982, 1.1000, 1.0980)


def test_zone_id_is_stable_for_the_same_origin_candle():
    engine = StatefulZoneEngine("XAUUSD", "1H", 0.01)
    origin = pd.Timestamp("2026-08-17T12:00:00Z")

    assert engine._zone_id("DEMAND", origin) == engine._zone_id("DEMAND", origin)
    assert engine._zone_id("DEMAND", origin).startswith("xauusd_1h_demand_20260817T1200")


def test_primary_zone_identity_survives_an_incremental_candle():
    frame = _frame()
    pair = SUPPORTED_FOREX_PAIRS["EURUSD"]
    first = build_pair_chart_analysis(pair, "1H", frame.iloc[:179], frame.iloc[:179:4])
    repeated = build_pair_chart_analysis(pair, "1H", frame.iloc[:179], frame.iloc[:179:4])
    advanced = build_pair_chart_analysis(pair, "1H", frame, frame.iloc[::4])

    assert first.buy_zones[0].zone_id == repeated.buy_zones[0].zone_id
    assert first.buy_zones[0].zone_id == advanced.buy_zones[0].zone_id


def test_contiguous_candles_count_as_one_touch_and_revisits_decay_strength():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    zone = _zone()
    engine._process_zone(zone, _candle(1, open_=1.1020, high=1.1022, low=1.1005, close=1.1008), 1, 0.001)
    first_strength = zone.strength
    engine._process_zone(zone, _candle(2, open_=1.1008, high=1.1012, low=1.1004, close=1.1007), 2, 0.001)
    engine._process_zone(zone, _candle(3, open_=1.1010, high=1.1020, low=1.1009, close=1.1015), 3, 0.001)
    engine._process_zone(zone, _candle(4, open_=1.1014, high=1.1015, low=1.1004, close=1.1008), 4, 0.001)

    assert zone.touch_count == 2
    assert zone.strength < first_strength


def test_wick_sweeps_but_completed_body_breaks_and_role_reverses_support():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    wick_zone = _zone(zone_id="wick")
    engine.zones[wick_zone.zone_id] = wick_zone
    engine._process_zone(wick_zone, _candle(1, open_=1.1008, high=1.1012, low=1.0995, close=1.1004), 1, 0.001)
    assert wick_zone.state == "SWEPT"

    break_zone = _zone(zone_id="support")
    engine.zones[break_zone.zone_id] = break_zone
    engine._process_zone(break_zone, _candle(2, open_=1.1008, high=1.1009, low=1.0985, close=1.0990), 2, 0.001)
    reversed_zones = [zone for zone in engine.zones.values() if zone.role_reversed_from == "support"]
    assert break_zone.state == "BROKEN"
    assert len(reversed_zones) == 1
    assert reversed_zones[0].side == "SUPPLY"
    assert reversed_zones[0].state == "ROLE_REVERSED"


def test_sweep_reclaims_then_confirms_on_follow_through():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    zone = _zone()
    engine._process_zone(zone, _candle(1, open_=1.1008, high=1.1012, low=1.0995, close=1.1004), 1, 0.001)
    engine._process_zone(zone, _candle(2, open_=1.1005, high=1.1014, low=1.1004, close=1.1012), 2, 0.001)
    assert zone.state == "RECLAIMED"

    engine._process_zone(zone, _candle(3, open_=1.1012, high=1.1020, low=1.1011, close=1.1015), 3, 0.001)
    assert zone.state == "CONFIRMED"


def test_resistance_breaks_to_support_and_failed_reversal_invalidates():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    resistance = _zone(side="SUPPLY", zone_id="resistance")
    engine.zones[resistance.zone_id] = resistance
    engine._process_zone(resistance, _candle(1, open_=1.1002, high=1.1025, low=1.1001, close=1.1020), 1, 0.001)
    reversed_zone = next(zone for zone in engine.zones.values() if zone.role_reversed_from == "resistance")
    assert resistance.state == "BROKEN"
    assert reversed_zone.side == "DEMAND"

    engine._process_zone(reversed_zone, _candle(2, open_=1.1008, high=1.1009, low=1.0985, close=1.0990), 2, 0.001)
    assert reversed_zone.state == "INVALIDATED"


def test_three_independent_touches_weaken_zone():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    zone = _zone()
    for touch_index in (1, 3, 5):
        engine._process_zone(zone, _candle(touch_index, open_=1.1014, high=1.1015, low=1.1004, close=1.1008), touch_index, 0.001)
        engine._process_zone(zone, _candle(touch_index + 1, open_=1.1008, high=1.1020, low=1.1007, close=1.1015), touch_index + 1, 0.001)

    assert zone.touch_count == 3
    assert zone.state == "WEAKENED"
    assert zone.strength < zone.base_strength


def test_old_distant_untouched_zone_expires():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    zone = _zone(created_index=0)
    engine._process_zone(zone, _candle(170, open_=1.1100, high=1.1110, low=1.1090, close=1.1105), 170, 0.001)
    assert zone.state == "EXPIRED"


def test_primary_zone_replacement_requires_ten_point_margin():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    current = _zone(zone_id="current", strength=70)
    challenger = _zone(zone_id="challenger", strength=79)
    engine.zones = {current.zone_id: current, challenger.zone_id: challenger}
    engine.primary_ids["DEMAND"] = current.zone_id
    assert engine._select_primary("DEMAND", 1.1020, 0.001, "NEUTRAL").zone_id == "current"

    challenger.strength = 81
    assert engine._select_primary("DEMAND", 1.1020, 0.001, "NEUTRAL").zone_id == "challenger"


def test_new_role_reversal_uses_smaller_but_still_material_replacement_margin():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    current = _zone(zone_id="current", strength=70)
    reversal = _zone(zone_id="reversal", strength=76, role_reversed_from="broken_supply")
    engine.zones = {current.zone_id: current, reversal.zone_id: reversal}
    engine.primary_ids["DEMAND"] = current.zone_id

    assert engine._select_primary("DEMAND", 1.1020, 0.001, "NEUTRAL").zone_id == "reversal"


def test_daily_context_is_unavailable_instead_of_self_confirming():
    response = build_pair_chart_analysis(SUPPORTED_FOREX_PAIRS["EURUSD"], "1D", _frame(frequency="D"), None)
    assert _htf_context(None) == "UNAVAILABLE"
    assert response.htf_context == "UNAVAILABLE"
    assert "unavailable" in response.bias_reason


def test_pair_chart_higher_timeframe_hierarchy():
    assert pair_chart_higher_timeframe("1H") == "4H"
    assert pair_chart_higher_timeframe("4H") == "1D"
    assert pair_chart_higher_timeframe("1D") is None


def test_meaningful_support_break_can_change_short_term_bias():
    frame = _frame()
    latest_break = {
        "direction": "BEARISH",
        "timestamp": pd.Timestamp(frame.iloc[-1]["timestamp"]),
    }
    bias, confidence, changed_at, reason = _resolve_bias(frame, "BULLISH", latest_break)
    assert bias == "BEARISH"
    assert confidence >= 0.6
    assert changed_at is not None
    assert "structural break bearish" in reason


def test_primary_identity_churn_is_bounded_on_smooth_structure():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    engine.run(_frame(), "BULLISH")
    assert engine.metrics.zone_identity_changes < 20


def test_old_confirmation_cannot_manufacture_a_late_entry():
    frame = _frame(periods=20)
    zone = _zone(state="CONFIRMED")
    zone.state_changed_at = pd.Timestamp(frame.iloc[-6]["timestamp"])
    assert not _confirmation_is_recent(frame, zone)

    zone.state_changed_at = pd.Timestamp(frame.iloc[-2]["timestamp"])
    assert _confirmation_is_recent(frame, zone)


def test_usdcad_historical_bad_entry_is_rejected_as_trigger_overextension():
    # 2026-07-10 06:00 UTC: price was 0.82 ATR beyond the completed trigger.
    assert _trigger_is_overextended("BEARISH", 1.41558, 1.4163101857142857, 0.0008878571428571228)
    assert not _entry_requirements_pass(
        "BEARISH", "BEARISH", _zone(side="SUPPLY", state="CONFIRMED"),
        confirmation_recent=True, confirmation_crossed=True,
        overextended=True, target_space_ok=True,
    )


def test_nzdusd_historical_bad_entry_is_rejected_by_opposing_htf():
    # 2026-07-03 01:00 UTC: bullish 4H setup opposed a bearish 1D context.
    assert not _entry_requirements_pass(
        "BULLISH", "BEARISH", _zone(state="CONFIRMED"),
        confirmation_recent=True, confirmation_crossed=True,
        overextended=False, target_space_ok=True,
    )


def test_usdchf_historical_bad_entry_requires_confirmation_after_reclaim():
    # 2026-08-10 06:00 UTC ended in RECLAIMED, not CONFIRMED.
    assert not _entry_requirements_pass(
        "BEARISH", "BEARISH", _zone(side="SUPPLY", state="RECLAIMED"),
        confirmation_recent=True, confirmation_crossed=True,
        overextended=False, target_space_ok=True,
    )


def test_euraud_historical_bad_entry_is_rejected_without_directional_htf():
    # 2026-07-06 02:00 UTC had neutral HTF context.
    assert not _entry_requirements_pass(
        "BULLISH", "NEUTRAL", _zone(state="CONFIRMED"),
        confirmation_recent=True, confirmation_crossed=True,
        overextended=False, target_space_ok=True,
    )


@pytest.mark.parametrize(
    ("case", "bias", "htf"),
    [
        ("AUDUSD_1H_former_good", "BULLISH", "BEARISH"),
        ("AUDUSD_4H_unresolved", "BULLISH", "BEARISH"),
        ("GBPJPY_1H_unresolved", "BEARISH", "NEUTRAL"),
    ],
)
def test_all_other_evaluated_entries_are_accounted_for_by_htf_gate(case, bias, htf):
    assert case
    assert not _entry_requirements_pass(
        bias, htf, _zone(state="CONFIRMED"),
        confirmation_recent=True, confirmation_crossed=True,
        overextended=False, target_space_ok=True,
    )


def test_overlapping_candidate_is_dormant_then_recovers_after_primary_fails():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    primary = _zone(zone_id="primary", state="ACTIVE", strength=80)
    backup = _zone(zone_id="backup", state="ACTIVE", strength=76)

    assert engine._add_zone(primary)
    assert engine._add_zone(backup)
    assert backup.suppressed_by == primary.zone_id
    assert engine._select_primary("DEMAND", 1.1020, 0.001, "NEUTRAL").zone_id == primary.zone_id

    primary.state = "BROKEN"
    assert engine._select_primary("DEMAND", 1.1020, 0.001, "NEUTRAL").zone_id == backup.zone_id


def test_dormant_candidate_invalidates_without_false_break_or_role_reversal():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    primary = _zone(zone_id="primary", state="ACTIVE", strength=80)
    backup = _zone(zone_id="backup", state="ACTIVE", strength=76)
    engine._add_zone(primary)
    engine._add_zone(backup)

    engine._process_zone(
        backup,
        _candle(1, open_=1.1008, high=1.1009, low=1.0985, close=1.0990),
        1,
        0.001,
    )

    assert backup.state == "INVALIDATED"
    assert not engine.break_history
    assert not [zone for zone in engine.zones.values() if zone.role_reversed_from == backup.zone_id]


def test_terminal_and_dormant_zones_cannot_duplicate_visible_output_or_oscillate():
    engine = StatefulZoneEngine("EURUSD", "1H", 0.0001)
    primary = _zone(zone_id="primary", state="ACTIVE", strength=80)
    backup = _zone(zone_id="backup", state="ACTIVE", strength=76)
    invalidated = _zone(zone_id="invalidated", state="INVALIDATED", strength=99)
    engine._add_zone(primary)
    engine._add_zone(backup)
    engine.zones[invalidated.zone_id] = invalidated

    selections = [
        engine._select_primary("DEMAND", 1.1020, 0.001, "NEUTRAL").zone_id
        for _ in range(5)
    ]
    assert selections == [primary.zone_id] * 5
    assert invalidated.zone_id not in selections
    assert len(set(selections)) == 1


def test_nearer_opposing_structure_is_tp1_and_can_fail_one_r_gate():
    buy = _zone(zone_id="buy", state="CONFIRMED")
    sell = _zone(zone_id="sell", side="SUPPLY", state="ACTIVE")
    sell.low, sell.high = 1.1016, 1.1020
    target = _first_target("BULLISH", 1.1010, 0.0010, buy, sell)

    assert target == sell.low
    assert not _has_remaining_target_space("BULLISH", 1.1011, 1.1000, target)


def test_stale_or_unconfirmed_state_cannot_enter_even_when_other_gates_pass():
    for state, recent in (("ACTIVE", True), ("CONFIRMED", False)):
        assert not _entry_requirements_pass(
            "BULLISH", "BULLISH", _zone(state=state),
            confirmation_recent=recent, confirmation_crossed=True,
            overextended=False, target_space_ok=True,
        )


def test_timeframe_recomputation_produces_timeframe_specific_zone_identity():
    frame = _frame()
    pair = SUPPORTED_FOREX_PAIRS["EURUSD"]
    one_hour = build_pair_chart_analysis(pair, "1H", frame, frame.iloc[::4].reset_index(drop=True))
    four_hour = build_pair_chart_analysis(pair, "4H", frame, frame.iloc[::4].reset_index(drop=True))
    one_ids = {zone.zone_id for zone in [*one_hour.buy_zones, *one_hour.sell_zones]}
    four_ids = {zone.zone_id for zone in [*four_hour.buy_zones, *four_hour.sell_zones]}

    assert one_hour.timeframe == "1H"
    assert four_hour.timeframe == "4H"
    assert one_ids and four_ids
    assert one_ids.isdisjoint(four_ids)
