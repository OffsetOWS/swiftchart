from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pandas as pd

from app.forex.config import SUPPORTED_FOREX_PAIRS
from app.forex.pair_analysis import build_pair_chart_analysis
from app.forex.scanner import _atr


ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path("/private/tmp/swiftchart_validation_all_candles.json")
OUTPUT = ROOT / "analysis_outputs" / "forex_ta_stateful_validation_2026-08-18" / "validation_evidence.json"
PAIRS = ("XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD")
TIMEFRAMES = ("1H", "4H", "1D")


def frames(*, oanda_only: bool = False) -> dict[tuple[str, str], pd.DataFrame]:
    records = json.loads(SOURCE.read_text())
    if oanda_only:
        records = [row for row in records if row["provider"] == "oanda"]
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in records:
        grouped.setdefault((row["symbol"], row["timeframe"]), []).append(row)
    result = {}
    for key, rows in grouped.items():
        frame = (
            pd.DataFrame(rows)
            .sort_values(["candle_open_at", "fetched_at", "id"])
            .drop_duplicates(["symbol", "timeframe", "candle_open_at"], keep="last")
            .sort_values("candle_open_at")
            .copy()
        )
        frame.loc[:, "timestamp"] = pd.to_datetime(frame["candle_open_at"], utc=True)
        result[key] = frame.reset_index(drop=True)
    return result


def separated_touch_count(frame: pd.DataFrame, low: float, high: float) -> int:
    overlap = ((frame["low"] <= high) & (frame["high"] >= low)).tolist()
    return sum(value and (index == 0 or not overlap[index - 1]) for index, value in enumerate(overlap))


def inspect_zone(frame: pd.DataFrame, zone: dict, side: str) -> dict:
    working = frame.tail(240).reset_index(drop=True)
    atr = max(_atr(working), 1e-12)
    pivots = working.tail(120).reset_index().rename(columns={"index": "source_index"})
    boundary = zone["low"] if side == "buy" else zone["high"]
    column = "low" if side == "buy" else "high"
    if zone.get("role_reversed_from") and zone.get("created_at"):
        created_at = pd.Timestamp(zone["created_at"])
        eligible = pivots[pivots["timestamp"] >= created_at]
        anchor_row = eligible.iloc[0] if not eligible.empty else pivots.iloc[-1]
    else:
        anchor_row = pivots.iloc[(pivots[column].astype(float) - boundary).abs().argmin()]
    anchor = int(anchor_row["source_index"])
    after = working.iloc[anchor:]
    first_ten = working.iloc[anchor:min(len(working), anchor + 11)]
    if side == "buy":
        departure = (float(first_ten["high"].max()) - boundary) / atr
        adverse_closes = int((after["close"].astype(float) < zone["low"] - atr * 0.12).sum())
        max_adverse = max(0.0, (zone["low"] - float(after["close"].min())) / atr)
    else:
        departure = (boundary - float(first_ten["low"].min())) / atr
        adverse_closes = int((after["close"].astype(float) > zone["high"] + atr * 0.12).sum())
        max_adverse = max(0.0, (float(after["close"].max()) - zone["high"]) / atr)
    touches = separated_touch_count(after, zone["low"], zone["high"])
    bars_since = len(working) - 1 - anchor
    stale_actionable = adverse_closes > 0 and zone["state"] not in {"INVALIDATED", "BROKEN"}
    if adverse_closes > 0:
        classification = "WRONG_ZONE" if max_adverse >= 0.5 else "WEAK_ZONE"
    elif departure >= 1.0 and not stale_actionable and touches <= 4:
        classification = "GOOD_ZONE"
    elif departure < 0.45 or (stale_actionable and max_adverse >= 0.5):
        classification = "WRONG_ZONE"
    else:
        classification = "WEAK_ZONE"
    around = working.iloc[max(0, anchor - 2):min(len(working), anchor + 6)]
    return {
        "side": side,
        "zone": zone,
        "anchor_time": pd.Timestamp(anchor_row["timestamp"]).isoformat(),
        "bars_since_anchor": bars_since,
        "departure_atr_10_bars": round(departure, 2),
        "separated_touches": touches,
        "adverse_closes_since_anchor": adverse_closes,
        "max_adverse_atr": round(max_adverse, 2),
        "stale_actionable": stale_actionable,
        "classification": classification,
        "candles_around_anchor": [
            {
                "timestamp": pd.Timestamp(row.timestamp).isoformat(),
                "open": float(row.open), "high": float(row.high),
                "low": float(row.low), "close": float(row.close),
            }
            for row in around.itertuples()
        ],
    }


def quality_checks(frame_map: dict[tuple[str, str], pd.DataFrame]) -> dict:
    checks = {}
    seconds = {"1H": 3600, "4H": 14400, "1D": 86400}
    for key, frame in frame_map.items():
        timestamps = frame["timestamp"]
        deltas = timestamps.diff().dropna().dt.total_seconds()
        weekend_gaps = deltas > seconds[key[1]]
        checks[f"{key[0]}-{key[1]}"] = {
            "rows": len(frame),
            "unique_timestamps": int(timestamps.nunique()),
            "duplicate_timestamps": int(timestamps.duplicated().sum()),
            "incomplete_rows": int((frame["complete"] != 1).sum()),
            "ohlc_invalid_rows": int(((frame["high"] < frame[["open", "close"]].max(axis=1)) | (frame["low"] > frame[["open", "close"]].min(axis=1)) | (frame["high"] < frame["low"])).sum()),
            "first": timestamps.min().isoformat(),
            "last": timestamps.max().isoformat(),
            "unexpected_interval_count": int(((deltas != seconds[key[1]]) & ~weekend_gaps).sum()),
        }
    return checks


def rolling_xau_states(frame_map: dict[tuple[str, str], pd.DataFrame]) -> dict:
    frame = frame_map[("XAUUSD", "1H")]
    higher = frame_map[("XAUUSD", "4H")]
    events = []
    previous = None
    previous_bias = None
    previous_decision = None
    previous_zone_ids = None
    bias_changes = decision_changes = zone_identity_changes = 0
    for end in range(max(80, len(frame) - 220), len(frame) + 1):
        partial = frame.iloc[:end].tail(240).reset_index(drop=True)
        cutoff = partial.iloc[-1]["timestamp"]
        partial_higher = higher[higher["timestamp"] <= cutoff].tail(240).reset_index(drop=True)
        if len(partial_higher) < 25:
            continue
        response = build_pair_chart_analysis(SUPPORTED_FOREX_PAIRS["XAUUSD"], "1H", partial, partial_higher).model_dump(mode="json")
        buy = response["buy_zones"][0] if response["buy_zones"] else None
        sell = response["sell_zones"][0] if response["sell_zones"] else None
        signature = (
            response["bias"], response["decision"],
            buy["zone_id"] if buy else None, buy["state"] if buy else None,
            sell["zone_id"] if sell else None, sell["state"] if sell else None,
        )
        zone_ids = (buy["zone_id"] if buy else None, sell["zone_id"] if sell else None)
        if previous_bias is not None and response["bias"] != previous_bias:
            bias_changes += 1
        if previous_decision is not None and response["decision"] != previous_decision:
            decision_changes += 1
        if previous_zone_ids is not None and zone_ids != previous_zone_ids:
            zone_identity_changes += 1
        if signature != previous:
            events.append({"time": pd.Timestamp(cutoff).isoformat(), "signature": signature})
            previous = signature
        previous_bias = response["bias"]
        previous_decision = response["decision"]
        previous_zone_ids = zone_ids
    return {
        "events": events,
        "metrics": {
            "zone_signature_changes": max(0, len(events) - 1),
            "zone_identity_changes": zone_identity_changes,
            "decision_changes": decision_changes,
            "bias_changes": bias_changes,
        },
    }


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    frame_map = frames(oanda_only=True)
    mixed_frame_map = frames()
    analyses = []
    classifications = Counter()
    for pair in PAIRS:
        for timeframe in TIMEFRAMES:
            frame = frame_map[(pair, timeframe)].tail(240).reset_index(drop=True)
            higher_tf = {"1H": "4H", "4H": "1D", "1D": None}[timeframe]
            higher = frame_map[(pair, higher_tf)].tail(240).reset_index(drop=True) if higher_tf else None
            response = build_pair_chart_analysis(SUPPORTED_FOREX_PAIRS[pair], timeframe, frame, higher).model_dump(mode="json")
            zones = []
            for zone in response["buy_zones"]:
                inspected = inspect_zone(frame, zone, "buy")
                zones.append(inspected); classifications[inspected["classification"]] += 1
            for zone in response["sell_zones"]:
                inspected = inspect_zone(frame, zone, "sell")
                zones.append(inspected); classifications[inspected["classification"]] += 1
            analyses.append({"pair": pair, "timeframe": timeframe, "response": response, "zone_reviews": zones})
    provider_mixing_sensitivity = []
    for pair in PAIRS:
        for timeframe in TIMEFRAMES:
            higher_tf = {"1H": "4H", "4H": "1D", "1D": None}[timeframe]
            pre_fix = build_pair_chart_analysis(
                SUPPORTED_FOREX_PAIRS[pair], timeframe,
                mixed_frame_map[(pair, timeframe)].tail(240).reset_index(drop=True),
                mixed_frame_map[(pair, higher_tf)].tail(240).reset_index(drop=True) if higher_tf else None,
            ).model_dump(mode="json")
            oanda = next(item["response"] for item in analyses if item["pair"] == pair and item["timeframe"] == timeframe)
            provider_mixing_sensitivity.append({
                "pair": pair, "timeframe": timeframe,
                "pre_fix_mixed_bias": pre_fix["bias"], "oanda_bias": oanda["bias"],
                "pre_fix_mixed_decision": pre_fix["decision"], "oanda_decision": oanda["decision"],
                "pre_fix_mixed_price": pre_fix["current_price"], "oanda_price": oanda["current_price"],
                "same_outputs": pre_fix["bias"] == oanda["bias"] and pre_fix["decision"] == oanda["decision"],
            })
    stability_totals = {
        key: sum(item["response"]["stability"].get(key, 0) for item in analyses)
        for key in (
            "zones_created", "zone_replacements", "zones_role_reversed",
            "zones_invalidated", "zones_expired", "zone_identity_changes",
            "zone_signature_changes",
        )
    }
    stability_totals["average_zone_lifetime_bars"] = round(
        sum(item["response"]["stability"].get("average_zone_lifetime_bars", 0) for item in analyses) / len(analyses), 2
    )
    output = {
        "source": str(SOURCE),
        "data_quality": quality_checks(frame_map),
        "analyses": analyses,
        "classification_counts": dict(classifications),
        "stability_totals": stability_totals,
        "xau_rolling_events": rolling_xau_states(frame_map),
        "provider_mixing_sensitivity": provider_mixing_sensitivity,
    }
    OUTPUT.write_text(json.dumps(output, indent=2))
    print(json.dumps({"classification_counts": dict(classifications), "analyses": len(analyses), "output": str(OUTPUT)}, indent=2))


if __name__ == "__main__":
    main()
