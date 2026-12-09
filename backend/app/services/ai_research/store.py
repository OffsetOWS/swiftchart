"""Shared SQLite WAL cache and usage/budget ledger for AI Research reports."""

from __future__ import annotations

from contextlib import closing
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

from app.config import get_settings
from app.services.ai_research.schemas import AI_RESEARCH_SCHEMA_VERSION, AIResearchEnvelope

BUSY_TIMEOUT_SECONDS = 5.0


class AIResearchStore:
    """Thread-safe SQLite store shared across all Scan and Sentinel users."""

    def __init__(self, db_path: str | Path | None = None):
        self._explicit_path = Path(db_path) if db_path else None
        self._lock = threading.Lock()
        self._initialized_path: Path | None = None

    def _resolve_path(self) -> Path:
        if self._explicit_path is not None:
            return self._explicit_path
        settings = get_settings()
        if settings.ai_research_database:
            return Path(settings.ai_research_database)
        url = settings.database_url
        if url.startswith("sqlite:///"):
            return Path(url.replace("sqlite:///", "", 1))
        return Path("./swiftchart.db")

    def _connect(self) -> sqlite3.Connection:
        path = self._resolve_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        if self._initialized_path != path:
            with self._lock:
                if self._initialized_path != path:
                    self._init_schema(conn)
                    self._initialized_path = path
        return conn

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_research_reports (
                signal_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                status TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT,
                is_ai_generated INTEGER NOT NULL DEFAULT 0,
                payload TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ai_research_reports_lookup
            ON ai_research_reports (source, symbol, timeframe, updated_at DESC)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_research_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL,
                day_key TEXT NOT NULL,
                source TEXT NOT NULL,
                signal_id TEXT NOT NULL,
                model TEXT,
                provider TEXT NOT NULL,
                outcome TEXT NOT NULL,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                error_note TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ai_research_usage_day
            ON ai_research_usage (day_key, created_at)
            """
        )
        conn.commit()

    def get_report(self, signal_id: str, *, fingerprint: str | None = None) -> AIResearchEnvelope | None:
        with closing(self._connect()) as conn:
            if fingerprint:
                row = conn.execute(
                    "SELECT payload FROM ai_research_reports WHERE signal_id = ? AND fingerprint = ?",
                    (signal_id, fingerprint),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT payload FROM ai_research_reports WHERE signal_id = ?",
                    (signal_id,),
                ).fetchone()
        if not row:
            return None
        try:
            env = AIResearchEnvelope.model_validate(json.loads(row["payload"]))
            if env.schema_version != AI_RESEARCH_SCHEMA_VERSION:
                return None
            return env.model_copy(update={"cached": True})
        except Exception:
            return None

    def save_report(self, envelope: AIResearchEnvelope) -> None:
        now = time.time()
        payload = envelope.model_dump_json()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO ai_research_reports (
                    signal_id, source, symbol, timeframe, fingerprint,
                    status, provider, model, is_ai_generated, payload, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(signal_id) DO UPDATE SET
                    fingerprint = excluded.fingerprint,
                    status = excluded.status,
                    provider = excluded.provider,
                    model = excluded.model,
                    is_ai_generated = excluded.is_ai_generated,
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (
                    envelope.signal_id,
                    envelope.source,
                    envelope.symbol,
                    envelope.timeframe,
                    envelope.fingerprint,
                    envelope.status,
                    envelope.provider,
                    envelope.model,
                    1 if envelope.is_ai_generated else 0,
                    payload,
                    now,
                    now,
                ),
            )

    def record_usage(
        self,
        *,
        source: str,
        signal_id: str,
        model: str | None,
        provider: str,
        outcome: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        estimated_cost_usd: float = 0.0,
        latency_ms: int = 0,
        error_note: str | None = None,
    ) -> None:
        now = time.time()
        day_key = datetime.fromtimestamp(now, tz=UTC).strftime("%Y-%m-%d")
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO ai_research_usage (
                    created_at, day_key, source, signal_id, model, provider, outcome,
                    prompt_tokens, completion_tokens, total_tokens, estimated_cost_usd, latency_ms, error_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    day_key,
                    source,
                    signal_id,
                    model,
                    provider,
                    outcome,
                    int(prompt_tokens),
                    int(completion_tokens),
                    int(total_tokens),
                    float(estimated_cost_usd),
                    int(latency_ms),
                    error_note[:300] if error_note else None,
                ),
            )

    def count_recent_openrouter_calls(self, *, window_seconds: int = 60) -> int:
        cutoff = time.time() - window_seconds
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM ai_research_usage WHERE provider = 'openrouter' AND outcome != 'cache_hit' AND created_at >= ?",
                (cutoff,),
            ).fetchone()
        return int(row["n"]) if row else 0

    def count_daily_openrouter_calls(self, day_key: str | None = None) -> int:
        day = day_key or datetime.now(UTC).strftime("%Y-%m-%d")
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM ai_research_usage WHERE provider = 'openrouter' AND outcome != 'cache_hit' AND day_key = ?",
                (day,),
            ).fetchone()
        return int(row["n"]) if row else 0

    def usage_summary(self) -> dict[str, Any]:
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        with closing(self._connect()) as conn:
            totals = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_events,
                    SUM(CASE WHEN provider = 'openrouter' AND outcome != 'cache_hit' THEN 1 ELSE 0 END) AS openrouter_calls,
                    SUM(CASE WHEN outcome = 'ai_completed' THEN 1 ELSE 0 END) AS ai_completed,
                    SUM(CASE WHEN outcome = 'cache_hit' THEN 1 ELSE 0 END) AS cache_hits,
                    SUM(CASE WHEN outcome LIKE 'fallback%' THEN 1 ELSE 0 END) AS fallbacks,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
                FROM ai_research_usage
                """
            ).fetchone()
            today_row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN provider = 'openrouter' AND outcome != 'cache_hit' THEN 1 ELSE 0 END) AS openrouter_calls_today,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens_today,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_today_usd
                FROM ai_research_usage
                WHERE day_key = ?
                """,
                (today,),
            ).fetchone()
            cached_count = conn.execute("SELECT COUNT(*) AS n FROM ai_research_reports").fetchone()["n"]

        return {
            "cached_reports": int(cached_count or 0),
            "total_events": int(totals["total_events"] or 0),
            "openrouter_calls": int(totals["openrouter_calls"] or 0),
            "openrouter_calls_today": int(today_row["openrouter_calls_today"] or 0),
            "ai_completed": int(totals["ai_completed"] or 0),
            "cache_hits": int(totals["cache_hits"] or 0),
            "fallbacks": int(totals["fallbacks"] or 0),
            "prompt_tokens": int(totals["prompt_tokens"] or 0),
            "completion_tokens": int(totals["completion_tokens"] or 0),
            "total_tokens": int(totals["total_tokens"] or 0),
            "total_tokens_today": int(today_row["total_tokens_today"] or 0),
            "estimated_cost_usd": round(float(totals["estimated_cost_usd"] or 0.0), 6),
            "estimated_cost_today_usd": round(float(today_row["estimated_cost_today_usd"] or 0.0), 6),
        }
