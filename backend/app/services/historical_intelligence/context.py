"""Decision-time market intelligence context builder (strictly non-filtering, zero leakage)."""

from __future__ import annotations

from typing import Any


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        out = float(val)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def _norm_direction(direction: Any) -> str:
    d = str(direction or "").strip().upper()
    if d in {"LONG", "BUY", "BULLISH"}:
        return "LONG"
    if d in {"SHORT", "SELL", "BEARISH"}:
        return "SHORT"
    return "UNKNOWN"


def classify_breadth_band(same_direction_24h_count: int | None) -> str | None:
    if same_direction_24h_count is None:
        return None
    if same_direction_24h_count >= 10:
        return "HIGH"
    if same_direction_24h_count >= 4:
        return "MED"
    return "LOW"


def classify_volatility_band(atr_percentile: float | None) -> str | None:
    if atr_percentile is None:
        return None
    return "HIGH_Q4" if atr_percentile >= 0.75 else "LOW_Q1_Q3"


def build_market_intelligence(
    *,
    direction: str,
    btc_5d_return: float | None = None,
    btc_24h_return: float | None = None,
    atr_percentile: float | None = None,
    same_direction_24h_signals: int | None = None,
    same_direction_open_exposure: int | None = None,
    btc_correlation_30bar: float | None = None,
) -> dict[str, Any]:
    """Build structured decision-time market context without altering signal admission or scores."""
    norm_dir = _norm_direction(direction)
    sgn = 1.0 if norm_dir == "LONG" else (-1.0 if norm_dir == "SHORT" else 0.0)

    r5 = _to_float(btc_5d_return)
    r24 = _to_float(btc_24h_return)
    atrp = _to_float(atr_percentile)
    corr = _to_float(btc_correlation_30bar)

    btc_5d_aligned: bool | None = (sgn * r5 > 0.0) if (sgn != 0.0 and r5 is not None) else None
    btc_24h_aligned: bool | None = (sgn * r24 > 0.0) if (sgn != 0.0 and r24 is not None) else None

    if r5 is not None and r24 is not None:
        transition_status = "TRANSITION" if (r5 * r24 < 0.0) else "ALIGNED_TREND"
    else:
        transition_status = "UNKNOWN"

    breadth_band = classify_breadth_band(same_direction_24h_signals)
    vol_band = classify_volatility_band(atrp)

    warnings: list[str] = []
    if btc_5d_aligned is False:
        warnings.append("BTC 5-day trend opposes trade direction.")
    if transition_status == "TRANSITION":
        warnings.append("Short-term 24-hour BTC move opposes trailing 5-day BTC trend.")
    if vol_band == "HIGH_Q4":
        warnings.append("Asset trailing volatility is in the top historical quartile.")
    if same_direction_open_exposure is not None and same_direction_open_exposure >= 10:
        warnings.append(
            f"High concurrent same-direction exposure ({same_direction_open_exposure} active positions); correlated macro reversals can cluster losses."
        )
    if corr is not None and corr >= 0.70:
        warnings.append(
            f"Elevated trailing BTC return correlation ({corr:.2f}); price moves have historically tracked BTC closely."
        )

    return {
        "direction": norm_dir,
        "btc_5d_alignment": (
            "ALIGNED" if btc_5d_aligned is True else ("OPPOSED" if btc_5d_aligned is False else "UNKNOWN")
        ),
        "btc_24h_alignment": (
            "ALIGNED" if btc_24h_aligned is True else ("OPPOSED" if btc_24h_aligned is False else "UNKNOWN")
        ),
        "btc_5d_return_pct": round(r5 * 100.0, 2) if r5 is not None else None,
        "btc_24h_return_pct": round(r24 * 100.0, 2) if r24 is not None else None,
        "trend_transition_status": transition_status,
        "market_breadth_band": breadth_band or "UNKNOWN",
        "same_direction_24h_signals": same_direction_24h_signals,
        "volatility_context": vol_band or "UNKNOWN",
        "atr_percentile": round(atrp, 3) if atrp is not None else None,
        "same_direction_open_exposure": same_direction_open_exposure,
        "btc_correlation_30bar": round(corr, 3) if corr is not None else None,
        "warnings": warnings,
    }
