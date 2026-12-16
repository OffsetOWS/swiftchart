"""Additive SQLite persistence and causal 24-hour market breadth for Historical Intelligence V1.

Design invariants:
- Strictly additive schema (safe on live databases; never mutates existing rows).
- Write-once immutable decision-time context snapshots (INSERT OR IGNORE).
- Causal point-in-time 24h canonical signal breadth with deduplication and zero look-ahead.
- Never reconstructs historical decision contexts from current market conditions.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib
import json
import sqlite3
from typing import Any

SIGNAL_CONTEXT_SCHEMA_VERSION = "hi-context-v1"


def _parse_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def ensure_historical_intelligence_schema(connection: sqlite3.Connection) -> None:
    """Apply backward-compatible additive table and indexes for Historical Intelligence V1."""
    # Only create the trade_ideas breadth index when trade_ideas exists (e.g. full app DB).
    has_trade_ideas = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='trade_ideas'"
    ).fetchone()
    if has_trade_ideas:
        cols = {str(r[1]) for r in connection.execute("PRAGMA table_info(trade_ideas)").fetchall()}
        if {"direction", "strategy_decision", "entry_status", "created_at"}.issubset(cols):
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_trade_ideas_breadth_24h
                ON trade_ideas(direction, strategy_decision, entry_status, created_at)
                """
            )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS signal_decision_contexts (
            signal_id TEXT PRIMARY KEY,
            opportunity_key TEXT,
            trade_idea_id INTEGER,
            schema_version TEXT NOT NULL,
            strategy_version TEXT,
            decision_at TEXT NOT NULL,
            context_fingerprint TEXT NOT NULL,
            context_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_signal_decision_contexts_opp_key
        ON signal_decision_contexts(opportunity_key)
        """
    )
    connection.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_signal_decision_contexts_trade_id
        ON signal_decision_contexts(trade_idea_id)
        """
    )


def compute_decision_context_fingerprint(context: dict[str, Any]) -> str:
    """Deterministic SHA-256 fingerprint (24 hex chars) of a decision-time context payload."""
    canonical = json.dumps(context, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def count_causal_24h_canonical_signals(
    connection: sqlite3.Connection,
    *,
    direction: str,
    decision_at_utc: str | datetime,
    timeframe: str | None = "4h",
) -> int:
    """Count distinct canonical actionable (TRADE + READY) signals in [decision_at - 24h, decision_at].

    Matches QR-08 causal 24h directional market breadth:
    - Uses indexed range prefilter on trade_ideas(direction, strategy_decision, entry_status, created_at).
    - Parses exact UTC timestamps in Python to handle both 'YYYY-MM-DD HH:MM:SS' and ISO-8601 strings
      without any look-ahead leakage (strictly window_start <= row_ts <= dec_dt).
    - Deduplicates repeated scans by opportunity_key (falling back to symbol|tf|dir|candle_or_hour).
    - Keeps active open exposure completely separate.
    """
    direction_u = str(direction or "").strip().upper()
    if direction_u not in {"LONG", "SHORT"}:
        return 0
    dec_dt = _parse_utc(decision_at_utc)
    if dec_dt is None:
        return 0

    window_start = dec_dt - timedelta(hours=24)
    # Broad ASCII-safe bounds for SQLite index scan covering both space and 'T' timestamp formats.
    sql_low = (window_start - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    sql_high = (dec_dt + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S+99:99")

    cols = {str(r[1]) for r in connection.execute("PRAGMA table_info(trade_ideas)").fetchall()}
    has_opp_key = "opportunity_key" in cols
    has_candle_time = "signal_candle_time" in cols

    opp_expr = "opportunity_key" if has_opp_key else "NULL AS opportunity_key"
    candle_expr = "signal_candle_time" if has_candle_time else "NULL AS signal_candle_time"

    params: list[Any] = [direction_u, sql_low, sql_high]
    tf_clause = ""
    if timeframe:
        tf_clause = "AND LOWER(timeframe) = ?"
        params.append(str(timeframe).strip().lower())

    rows = connection.execute(
        f"""
        SELECT symbol, timeframe, direction, created_at, {opp_expr}, {candle_expr}
        FROM trade_ideas
        WHERE UPPER(direction) = ?
          AND UPPER(COALESCE(strategy_decision, '')) = 'TRADE'
          AND UPPER(COALESCE(entry_status, '')) = 'READY'
          AND created_at >= ?
          AND created_at <= ?
          {tf_clause}
        """,
        params,
    ).fetchall()

    seen_keys: set[str] = set()
    for row in rows:
        row_ts = _parse_utc(row[3])
        if row_ts is None or row_ts < window_start or row_ts > dec_dt:
            continue
        opp_key = str(row[4] or "").strip()
        if opp_key:
            canon = opp_key
        else:
            sym = str(row[0] or "").strip().upper()
            tf = str(row[1] or "").strip().lower()
            d = str(row[2] or "").strip().upper()
            candle_part = str(row[5] or "").strip() or row_ts.strftime("%Y-%m-%dT%H")
            canon = f"{sym}|{tf}|{d}|{candle_part}"
        seen_keys.add(canon)
    return len(seen_keys)


def save_decision_context(
    connection: sqlite3.Connection,
    *,
    signal_id: str,
    context: dict[str, Any],
    opportunity_key: str | None = None,
    trade_idea_id: int | None = None,
    strategy_version: str | None = None,
    decision_at: str | datetime | None = None,
) -> str:
    """Persist immutable original decision-time context (write-once via INSERT OR IGNORE).

    Returns the context_fingerprint of the stored snapshot (or existing snapshot if already saved).
    """
    ensure_historical_intelligence_schema(connection)
    sig_id = str(signal_id or "").strip()
    if not sig_id:
        raise ValueError("signal_id is required to persist decision context.")

    dec_dt = _parse_utc(decision_at or context.get("decision_at")) or datetime.now(UTC)
    dec_iso = dec_dt.isoformat()
    strat_ver = str(strategy_version or context.get("strategy_version") or "").strip() or None

    payload = dict(context)
    payload["decision_at"] = dec_iso
    if strat_ver is not None:
        payload["strategy_version"] = strat_ver
    payload["schema_version"] = SIGNAL_CONTEXT_SCHEMA_VERSION

    fp = compute_decision_context_fingerprint(payload)
    payload["context_fingerprint"] = fp

    now_iso = datetime.now(UTC).isoformat()
    connection.execute(
        """
        INSERT OR IGNORE INTO signal_decision_contexts (
            signal_id, opportunity_key, trade_idea_id, schema_version,
            strategy_version, decision_at, context_fingerprint, context_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            sig_id,
            (str(opportunity_key).strip() or None) if opportunity_key is not None else None,
            int(trade_idea_id) if trade_idea_id is not None else None,
            SIGNAL_CONTEXT_SCHEMA_VERSION,
            strat_ver,
            dec_iso,
            fp,
            json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str),
            now_iso,
        ),
    )
    row = connection.execute(
        "SELECT context_fingerprint FROM signal_decision_contexts WHERE signal_id = ?",
        (sig_id,),
    ).fetchone()
    return str(row[0]) if row else fp


def load_decision_context(
    connection: sqlite3.Connection,
    *,
    signal_id: str | None = None,
    opportunity_key: str | None = None,
    trade_idea_id: int | None = None,
) -> dict[str, Any] | None:
    """Load the immutable original decision-time context snapshot, or None if not persisted.

    Never reconstructs missing historical contexts from current market conditions.
    """
    has_table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='signal_decision_contexts'"
    ).fetchone()
    if not has_table:
        return None

    row = None
    if signal_id and str(signal_id).strip():
        row = connection.execute(
            "SELECT context_json, schema_version, context_fingerprint, decision_at, strategy_version "
            "FROM signal_decision_contexts WHERE signal_id = ?",
            (str(signal_id).strip(),),
        ).fetchone()
    if row is None and opportunity_key and str(opportunity_key).strip():
        row = connection.execute(
            "SELECT context_json, schema_version, context_fingerprint, decision_at, strategy_version "
            "FROM signal_decision_contexts WHERE opportunity_key = ? ORDER BY created_at ASC LIMIT 1",
            (str(opportunity_key).strip(),),
        ).fetchone()
    if row is None and trade_idea_id is not None:
        row = connection.execute(
            "SELECT context_json, schema_version, context_fingerprint, decision_at, strategy_version "
            "FROM signal_decision_contexts WHERE trade_idea_id = ? ORDER BY created_at ASC LIMIT 1",
            (int(trade_idea_id),),
        ).fetchone()
    if row is None:
        return None

    try:
        parsed = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    parsed.setdefault("schema_version", str(row[1]))
    parsed.setdefault("context_fingerprint", str(row[2]))
    parsed.setdefault("decision_at", str(row[3]))
    if row[4] is not None:
        parsed.setdefault("strategy_version", str(row[4]))
    return parsed
