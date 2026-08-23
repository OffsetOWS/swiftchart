from __future__ import annotations

from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
from typing import Any


class ConversationStore:
    """Dedicated state store for the trading-agent bot only."""

    def __init__(self, path: Path, *, max_messages: int = 40) -> None:
        self.path = Path(path)
        self.max_messages = max_messages
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _ensure_schema(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS trading_agent_sessions (
                    session_key TEXT PRIMARY KEY,
                    messages_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS trading_agent_market_context (
                    session_key TEXT NOT NULL,
                    market_key TEXT NOT NULL,
                    context_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_key, market_key)
                )
                """
            )

    def get_history(self, session_key: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT messages_json FROM trading_agent_sessions WHERE session_key = ?",
                (session_key,),
            ).fetchone()
        if row is None:
            return []
        try:
            messages = json.loads(row["messages_json"])
        except (TypeError, json.JSONDecodeError):
            return []
        return messages if isinstance(messages, list) else []

    def replace_history(self, session_key: str, messages: list[dict[str, Any]]) -> None:
        bounded = messages[-self.max_messages :]
        payload = json.dumps(bounded, ensure_ascii=False, default=str)
        updated_at = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO trading_agent_sessions (session_key, messages_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(session_key) DO UPDATE SET
                    messages_json = excluded.messages_json,
                    updated_at = excluded.updated_at
                """,
                (session_key, payload, updated_at),
            )

    def reset(self, session_key: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM trading_agent_sessions WHERE session_key = ?",
                (session_key,),
            )
            connection.execute(
                "DELETE FROM trading_agent_market_context WHERE session_key = ?",
                (session_key,),
            )

    def get_market_context(self, session_key: str, market_key: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT context_json FROM trading_agent_market_context
                WHERE session_key = ? AND market_key = ?
                """,
                (session_key, market_key),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(row["context_json"])
        except (TypeError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def replace_market_context(
        self,
        session_key: str,
        market_key: str,
        context: dict[str, Any],
    ) -> None:
        payload = json.dumps(context, ensure_ascii=False, sort_keys=True, default=str)
        updated_at = datetime.now(UTC).replace(microsecond=0).isoformat()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO trading_agent_market_context
                    (session_key, market_key, context_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(session_key, market_key) DO UPDATE SET
                    context_json = excluded.context_json,
                    updated_at = excluded.updated_at
                """,
                (session_key, market_key, payload, updated_at),
            )
