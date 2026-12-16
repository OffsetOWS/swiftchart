"""Decision-time live market context extractor reusing existing scanner candles and active trades.

Zero additional exchange/provider requests. Uses strictly closed bars available at decision_at.
Missing or unreliable inputs remain None (mapped to UNKNOWN downstream, never silently favorable).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any


def _parse_ts(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00")
    if not text:
        return None
    if " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _closed_bars_from_df(df: Any, decision_at: datetime | None) -> list[tuple[datetime, float, float, float, float]]:
    """Extract strictly closed (timestamp, o, h, l, c) tuples from a pandas DataFrame or list of dicts."""
    if df is None:
        return []
    rows: list[tuple[datetime, float, float, float, float]] = []
    if hasattr(df, "to_dict"):
        records = df.to_dict("records")
    elif isinstance(df, (list, tuple)):
        records = list(df)
    else:
        return []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        ts = _parse_ts(rec.get("timestamp") or rec.get("opened_at") or rec.get("t"))
        if ts is None:
            continue
        # Require strictly closed 4h bar (open + 4h <= decision_at) when decision_at is known.
        if decision_at is not None and ts + timedelta(hours=4) > decision_at:
            continue
        try:
            o = float(rec.get("open", rec.get("o")))
            h = float(rec.get("high", rec.get("h")))
            l = float(rec.get("low", rec.get("l")))
            c = float(rec.get("close", rec.get("c")))
        except (TypeError, ValueError):
            continue
        if not (0 < l <= min(o, c) <= max(o, c) <= h):
            continue
        rows.append((ts, o, h, l, c))
    rows.sort(key=lambda item: item[0])
    return rows


def _atr_percentile_pit(bars: list[tuple[datetime, float, float, float, float]]) -> float | None:
    """Point-in-time trailing 14-bar ATR% percentile against up to 180 prior closed bars."""
    if len(bars) < 35:  # 14 for ATR + at least 20 prior ATR observations
        return None
    trs: list[float] = []
    atrp_hist: list[float] = []
    for i, (_ts, _o, h, l, c) in enumerate(bars):
        if i == 0:
            trs.append(h - l)
        else:
            pc = bars[i - 1][4]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        if i >= 13 and c > 0:
            atrp_hist.append((sum(trs[i - 13 : i + 1]) / 14.0) / c)
    if len(atrp_hist) < 21:
        return None
    current = atrp_hist[-1]
    prior = atrp_hist[:-1][-180:]
    return sum(1 for v in prior if v <= current) / len(prior)


def _trailing_corr_30bar(
    sym_bars: list[tuple[datetime, float, float, float, float]],
    btc_bars: list[tuple[datetime, float, float, float, float]],
    *,
    min_overlap: int = 12,
) -> float | None:
    """Trailing 30-bar Pearson log-return correlation between asset and BTC (strictly closed bars)."""
    if len(sym_bars) < min_overlap + 1 or len(btc_bars) < min_overlap + 1:
        return None
    sym_rets = {
        sym_bars[i][0]: math.log(sym_bars[i][4] / sym_bars[i - 1][4])
        for i in range(max(1, len(sym_bars) - 30), len(sym_bars))
        if sym_bars[i - 1][4] > 0 and sym_bars[i][4] > 0
    }
    btc_rets = {
        btc_bars[i][0]: math.log(btc_bars[i][4] / btc_bars[i - 1][4])
        for i in range(max(1, len(btc_bars) - 30), len(btc_bars))
        if btc_bars[i - 1][4] > 0 and btc_bars[i][4] > 0
    }
    common = [t for t in sym_rets if t in btc_rets]
    if len(common) < min_overlap:
        return None
    xs = [sym_rets[t] for t in common]
    ys = [btc_rets[t] for t in common]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 1e-18 or vy <= 1e-18:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(vx * vy)


def extract_live_decision_context(
    *,
    idea: Any,
    symbol_df: Any = None,
    btc_df: Any = None,
    active_trades: list[dict[str, Any]] | None = None,
    recent_signals_24h: list[dict[str, Any]] | None = None,
    same_direction_24h_signals_override: int | None = None,
    decision_at: str | datetime | None = None,
) -> dict[str, Any]:
    """Compute strictly decision-time analysis_context fields from in-memory scanner data."""
    data = idea.model_dump(mode="json") if hasattr(idea, "model_dump") else (dict(idea) if isinstance(idea, dict) else {})
    direction = str(data.get("direction") or "").strip().upper()
    dec_dt = _parse_ts(decision_at or data.get("decision_at") or data.get("created_at"))

    btc_bars = _closed_bars_from_df(btc_df, dec_dt)
    sym_bars = _closed_bars_from_df(symbol_df, dec_dt)

    btc_5d_return: float | None = None
    btc_24h_return: float | None = None
    if len(btc_bars) >= 7 and btc_bars[-7][4] > 0:
        btc_24h_return = btc_bars[-1][4] / btc_bars[-7][4] - 1.0
    if len(btc_bars) >= 31 and btc_bars[-31][4] > 0:
        btc_5d_return = btc_bars[-1][4] / btc_bars[-31][4] - 1.0

    atr_percentile = _atr_percentile_pit(sym_bars)
    btc_corr = _trailing_corr_30bar(sym_bars, btc_bars)

    same_dir_open: int | None = None
    if active_trades is not None and direction in {"LONG", "SHORT"}:
        same_dir_open = sum(
            1
            for row in active_trades
            if str(row.get("direction") or "").strip().upper() == direction
            and str(row.get("lifecycle_status") or "active").strip().lower() in {"active", "tp1_hit", "open"}
        )

    same_dir_24h: int | None = None
    if same_direction_24h_signals_override is not None:
        same_dir_24h = max(0, int(same_direction_24h_signals_override))
    elif recent_signals_24h is not None and direction in {"LONG", "SHORT"}:
        cutoff_24h = (dec_dt - timedelta(hours=24)) if dec_dt is not None else None
        count = 0
        for row in recent_signals_24h:
            if str(row.get("direction") or "").strip().upper() != direction:
                continue
            r_ts = _parse_ts(row.get("decision_at") or row.get("created_at"))
            if dec_dt is not None and r_ts is not None:
                if not (cutoff_24h <= r_ts <= dec_dt):  # type: ignore[operator]
                    continue
            count += 1
        same_dir_24h = count

    return {
        "decision_at": dec_dt.isoformat() if dec_dt is not None else None,
        "strategy_version": data.get("strategy_version"),
        "setup_family": data.get("setup_family"),
        "market_regime": data.get("market_regime"),
        "timeframe": str(data.get("timeframe") or "4h").lower(),
        "btc_5d_return": btc_5d_return,
        "btc_24h_return": btc_24h_return,
        "atr_percentile": atr_percentile,
        "btc_correlation_30bar": btc_corr,
        "same_direction_open_exposure": same_dir_open,
        "same_direction_24h_signals": same_dir_24h,
    }
