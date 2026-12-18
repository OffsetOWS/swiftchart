"""Unified Mark-to-Market (MTM) portfolio accounting for consistent drawdown tracking.

Reconciles Phase 3B decision-time realized DD with QR-08 4h-grid MTM DD:
  MTM equity(t) = realized_balance(t) + sum(unrealized_pnl of open positions at t)
  MTM drawdown(t) = max(0, (peak_mtm_equity - mtm_equity(t)) / peak_mtm_equity * 100)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class MTMSnapshot:
    timestamp: str
    realized_balance: float
    unrealized_pnl: float
    mtm_equity: float
    peak_mtm_equity: float
    drawdown_percent: float


def compute_mtm_equity(realized_balance: float, unrealized_pnl: float = 0.0) -> float:
    return round(float(realized_balance) + float(unrealized_pnl), 6)


def compute_drawdown_percent(peak_equity: float, current_equity: float) -> float:
    if peak_equity <= 0:
        return 0.0
    if current_equity >= peak_equity:
        return 0.0
    return round((peak_equity - current_equity) / peak_equity * 100.0, 4)


def compute_mtm_series_drawdown(equities: Iterable[float]) -> tuple[float, float]:
    """Return (max_drawdown_abs, max_drawdown_pct) over an ordered MTM equity series."""
    peak: float | None = None
    max_dd_abs = 0.0
    max_dd_pct = 0.0
    for eq in equities:
        val = float(eq)
        if peak is None or val > peak:
            peak = val
        dd_abs = peak - val
        if dd_abs > max_dd_abs:
            max_dd_abs = dd_abs
        if peak > 0:
            dd_pct = (dd_abs / peak) * 100.0
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct
    return round(max_dd_abs, 6), round(max_dd_pct, 4)
