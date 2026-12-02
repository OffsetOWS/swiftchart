"""Read-only closed outcomes, protected by the shared paid-plan dependency.

Only closed trades are returned, with the coin, direction, outcome and R before
fees and funding. Entries, stops, targets and anything still open stay behind
the paid plan.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Query, Response

from app.services.crypto_work import run_crypto_work
from app.services.trade_history import query_trade_history

router = APIRouter()

_CLOSED_RESULTS = {"WIN", "PARTIAL_WIN", "PARTIAL_LOSS", "LOSS", "BREAK_EVEN"}
_CACHE_SECONDS = 60
_cache: dict[str, object] = {"at": 0.0, "items": []}


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def public_outcome(record: dict) -> dict | None:
    if str(record.get("result") or "").upper() not in _CLOSED_RESULTS:
        return None
    gross = _finite(record.get("gross_r_multiple"))
    return {
        "id": record.get("id"),
        "symbol": record.get("symbol"),
        "direction": record.get("direction"),
        "result": str(record.get("result")).upper(),
        "tp1_hit_at": record.get("tp1_hit_at"),
        "tp2_hit_at": record.get("tp2_hit_at"),
        "sl_hit_at": record.get("sl_hit_at"),
        "closed_at": record.get("closed_at") or record.get("outcome_checked_at"),
        "gross_r_multiple": gross if gross is not None else _finite(record.get("pnl_r_multiple")),
    }


def _load_recent(limit: int) -> list[dict]:
    page = query_trade_history({}, page=1, limit=80, sort="desc")
    items = [item for item in (public_outcome(record) for record in page["records"]) if item]
    items.sort(key=lambda item: str(item.get("closed_at") or ""), reverse=True)
    return items[:limit]


@router.get("/public/recent-outcomes")
async def recent_outcomes(response: Response, limit: int = Query(default=6, ge=1, le=10)):
    now = time.monotonic()
    if now - float(_cache["at"]) > _CACHE_SECONDS:
        _cache["items"] = await run_crypto_work(_load_recent, 10)
        _cache["at"] = now
    response.headers["Cache-Control"] = "private, no-store"
    return {"records": list(_cache["items"])[:limit]}
