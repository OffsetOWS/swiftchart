from __future__ import annotations

import json
import math
from pathlib import Path


FIXTURES = Path(__file__).parent / "fixtures/volume_profile_v2_cases.json"


def build_profile(bars: list[dict], rows: int, mintick: float, value_area_percent: float) -> dict:
    profile_low = min(float(bar["low"]) for bar in bars)
    profile_high = max(float(bar["high"]) for bar in bars)
    base = math.floor(profile_low / mintick) * mintick
    span = max(profile_high - base, mintick)
    row_ticks = max(1, math.ceil(span / (rows * mintick)))
    row_size = row_ticks * mintick
    totals = [0.0] * rows
    ups = [0.0] * rows
    downs = [0.0] * rows

    for bar in bars:
        volume = float(bar["volume"] or 0.0)
        if volume <= 0:
            continue
        low = float(bar["low"])
        high = float(bar["high"])
        up_bar = float(bar["close"]) >= float(bar["open"])
        if high <= low:
            index = max(0, min(rows - 1, math.floor((float(bar["close"]) - base) / row_size)))
            totals[index] += volume
            (ups if up_bar else downs)[index] += volume
            continue
        first = max(0, min(rows - 1, math.floor((low - base) / row_size)))
        last = max(0, min(rows - 1, math.floor((high - base) / row_size)))
        for index in range(first, last + 1):
            bin_low = base + index * row_size
            bin_high = bin_low + row_size
            overlap = max(0.0, min(high, bin_high) - max(low, bin_low))
            allocated = volume * overlap / (high - low)
            totals[index] += allocated
            (ups if up_bar else downs)[index] += allocated

    total = sum(totals)
    if total <= 0:
        return {"available": False, "poc": None, "vah": None, "val": None, "delta_percent": None}

    profile_mid = (profile_low + profile_high) / 2
    maximum = max(totals)
    tied = [index for index, value in enumerate(totals) if value == maximum]
    poc_index = min(tied, key=lambda index: (abs(base + (index + 0.5) * row_size - profile_mid), -index))

    low_index = high_index = poc_index
    included = totals[poc_index]
    target = total * value_area_percent / 100
    while included < target and (low_index > 0 or high_index < rows - 1):
        below = totals[low_index - 1] if low_index > 0 else -1.0
        above = totals[high_index + 1] if high_index < rows - 1 else -1.0
        if above >= below and high_index < rows - 1:
            high_index += 1
            included += max(0.0, above)
        elif low_index > 0:
            low_index -= 1
            included += max(0.0, below)

    return {
        "available": True,
        "poc": base + (poc_index + 0.5) * row_size,
        "vah": base + (high_index + 1) * row_size,
        "val": base + low_index * row_size,
        "delta_percent": (sum(ups) - sum(downs)) / total * 100,
    }


def detect_events(previous: dict, previous_close: float, bar: dict, tolerance: float) -> dict:
    return {
        "bullish_val_rejection": bar["low"] <= previous["val"] - tolerance and bar["close"] >= previous["val"] and bar["close"] > bar["open"],
        "bearish_vah_rejection": bar["high"] >= previous["vah"] + tolerance and bar["close"] <= previous["vah"] and bar["close"] < bar["open"],
        "bullish_reentry": previous_close < previous["val"] - tolerance and previous["val"] <= bar["close"] <= previous["vah"],
        "bearish_reentry": previous_close > previous["vah"] + tolerance and previous["val"] <= bar["close"] <= previous["vah"],
    }


def track_reversion(case: dict, max_bars: int = 8) -> str:
    for index, bar in enumerate(case["bars"]):
        if bar["low"] <= case["target"] <= bar["high"]:
            return "reverted"
        cancelled = bar["close"] < case["boundary"] - case["tolerance"] if case["direction"] == 1 else bar["close"] > case["boundary"] + case["tolerance"]
        if cancelled:
            return "cancelled"
        if index + 1 >= max_bars:
            return "expired"
    return "active"


def assert_optional_float(actual: float | None, expected: float | None) -> None:
    if expected is None:
        assert actual is None
    else:
        assert actual is not None and math.isclose(actual, expected, abs_tol=1e-12)


def test_profile_fixtures() -> None:
    fixtures = json.loads(FIXTURES.read_text())
    for case in fixtures["profile_cases"]:
        actual = build_profile(case["bars"], case["rows"], case["mintick"], case["value_area_percent"])
        expected = case["expected"]
        assert actual["available"] is expected["available"], case["name"]
        for field in ("poc", "vah", "val", "delta_percent"):
            assert_optional_float(actual[field], expected[field])


def test_boundary_event_fixtures() -> None:
    fixtures = json.loads(FIXTURES.read_text())
    for case in fixtures["event_cases"]:
        assert detect_events(case["previous"], case["previous_close"], case["bar"], case["tolerance"]) == case["expected"], case["name"]


def test_reversion_fixtures() -> None:
    fixtures = json.loads(FIXTURES.read_text())
    for case in fixtures["reversion_cases"]:
        assert track_reversion(case) == case["expected"], case["name"]
