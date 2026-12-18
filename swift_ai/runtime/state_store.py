"""Isolated SQLite state store for Phase 4B runtime: dedupe, C2 queue, virtual benchmarks, and Discord message IDs."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

RUNTIME_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS processed_signals (
    signal_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    decision_at TEXT NOT NULL,
    btc_5d_aligned INTEGER,
    payload_json TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS c2_pending_entries (
    signal_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    stop_loss REAL NOT NULL,
    btc_5d_aligned INTEGER NOT NULL,
    d_action TEXT NOT NULL,
    d_size_multiplier REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    invalidation_reason TEXT,
    entry_price REAL,
    tp_3r REAL,
    signal_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_c2_pending_status ON c2_pending_entries(status, symbol);

CREATE TABLE IF NOT EXISTS virtual_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    entry_price REAL NOT NULL,
    stop_loss REAL NOT NULL,
    tp1 REAL NOT NULL,
    tp2 REAL NOT NULL,
    tp_profile TEXT NOT NULL,
    size_multiplier REAL NOT NULL DEFAULT 1.0,
    risk_percent REAL NOT NULL DEFAULT 0.5,
    status TEXT NOT NULL DEFAULT 'open',
    exit_price REAL,
    net_r REAL,
    exit_reason TEXT,
    opened_at TEXT NOT NULL,
    closed_at TEXT,
    UNIQUE(portfolio_id, signal_id)
);
CREATE INDEX IF NOT EXISTS idx_virtual_trades_portfolio ON virtual_trades(portfolio_id, status);

CREATE TABLE IF NOT EXISTS discord_live_messages (
    message_key TEXT PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper24h_run_state (
    run_key TEXT PRIMARY KEY,
    started_at_utc TEXT NOT NULL,
    deadline_utc TEXT NOT NULL,
    restart_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'RUNNING',
    report_path TEXT,
    updated_at TEXT NOT NULL
);
"""


class RuntimeStateStore:
    """Persistent WAL-mode SQLite store for restart recovery and virtual benchmark comparison."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(RUNTIME_SCHEMA_SQL)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def claim_processed_signal(
        self,
        *,
        signal_id: str,
        symbol: str,
        direction: str,
        decision_at: str,
        btc_5d_aligned: bool | None,
        payload: dict[str, Any],
    ) -> bool:
        """Persistently claim a signal_id (returns False if already processed — restart-safe dedupe)."""
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO processed_signals
                (signal_id, symbol, direction, decision_at, btc_5d_aligned, payload_json, processed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    signal_id,
                    symbol,
                    direction,
                    decision_at,
                    None if btc_5d_aligned is None else (1 if btc_5d_aligned else 0),
                    json.dumps(payload, default=str),
                    now,
                ),
            )
            return cur.rowcount == 1

    def enqueue_c2_pending(
        self,
        *,
        signal_id: str,
        symbol: str,
        direction: str,
        stop_loss: float,
        btc_5d_aligned: bool,
        d_action: str,
        d_size_multiplier: float,
        signal_payload: dict[str, Any],
    ) -> bool:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO c2_pending_entries
                (signal_id, symbol, direction, stop_loss, btc_5d_aligned, d_action, d_size_multiplier,
                 status, signal_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?, ?)
                """,
                (
                    signal_id,
                    symbol,
                    direction,
                    stop_loss,
                    1 if btc_5d_aligned else 0,
                    d_action,
                    d_size_multiplier,
                    json.dumps(signal_payload, default=str),
                    now,
                    now,
                ),
            )
            return cur.rowcount == 1

    def list_pending_c2(self, symbol: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if symbol:
                rows = conn.execute(
                    "SELECT * FROM c2_pending_entries WHERE status = 'PENDING' AND symbol = ? ORDER BY created_at ASC",
                    (symbol.upper(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM c2_pending_entries WHERE status = 'PENDING' ORDER BY created_at ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    def update_c2_status(
        self,
        signal_id: str,
        *,
        status: str,
        invalidation_reason: str | None = None,
        entry_price: float | None = None,
        tp_3r: float | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE c2_pending_entries
                SET status = ?, invalidation_reason = ?, entry_price = ?, tp_3r = ?, updated_at = ?
                WHERE signal_id = ?
                """,
                (status, invalidation_reason, entry_price, tp_3r, now, signal_id),
            )

    def open_virtual_trade(
        self,
        *,
        portfolio_id: str,
        signal_id: str,
        symbol: str,
        direction: str,
        entry_price: float,
        stop_loss: float,
        tp1: float,
        tp2: float,
        tp_profile: str,
        size_multiplier: float = 1.0,
        risk_percent: float = 0.5,
    ) -> bool:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO virtual_trades
                (portfolio_id, signal_id, symbol, direction, entry_price, stop_loss, tp1, tp2,
                 tp_profile, size_multiplier, risk_percent, status, opened_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (
                    portfolio_id,
                    signal_id,
                    symbol,
                    direction,
                    entry_price,
                    stop_loss,
                    tp1,
                    tp2,
                    tp_profile,
                    size_multiplier,
                    risk_percent,
                    now,
                ),
            )
            return cur.rowcount == 1

    def list_virtual_trades(self, portfolio_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if portfolio_id:
            clauses.append("portfolio_id = ?")
            params.append(portfolio_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM virtual_trades {where} ORDER BY id ASC", params).fetchall()
        return [dict(r) for r in rows]

    def close_virtual_trade(self, trade_id: int, *, exit_price: float, net_r: float, exit_reason: str) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE virtual_trades
                SET status = 'closed', exit_price = ?, net_r = ?, exit_reason = ?, closed_at = ?
                WHERE id = ? AND status = 'open'
                """,
                (exit_price, round(float(net_r), 4), exit_reason, now, trade_id),
            )

    def portfolio_virtual_summary(self, portfolio_id: str, *, starting_balance_usd: float = 9000.0) -> dict[str, Any]:
        trades = self.list_virtual_trades(portfolio_id=portfolio_id)
        open_t = [t for t in trades if t["status"] == "open"]
        closed_t = [t for t in trades if t["status"] == "closed" and t["net_r"] is not None]
        wins = [t for t in closed_t if float(t["net_r"]) > 0]
        losses = [t for t in closed_t if float(t["net_r"]) < 0]
        total_r = round(sum(float(t["net_r"]) for t in closed_t), 4)
        realized_usd = round(
            sum(float(t["net_r"]) * (float(t.get("risk_percent") or 0.5) / 100.0) * starting_balance_usd for t in closed_t),
            2,
        )
        decided = len(wins) + len(losses)
        return {
            "portfolio_id": portfolio_id,
            "starting_equity_usd": round(starting_balance_usd, 2),
            "equity_usd": round(starting_balance_usd + realized_usd, 2),
            "realized_pnl_usd": realized_usd,
            "total_trades": len(trades),
            "open_trades": len(open_t),
            "closed_trades": len(closed_t),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate_pct": round(100.0 * len(wins) / decided, 2) if decided else 0.0,
            "net_r": total_r,
        }

    def get_live_message(self, message_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM discord_live_messages WHERE message_key = ?",
                (message_key,),
            ).fetchone()
        return dict(row) if row else None

    def set_live_message(self, message_key: str, channel_id: int, message_id: int) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO discord_live_messages (message_key, channel_id, message_id, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (message_key, int(channel_id), int(message_id), now),
            )

    def get_or_init_paper24h_run(self, *, duration_hours: float = 24.0, report_path: str = "") -> dict[str, Any]:
        """Persist 24h validation start & deadline so PM2 restarts never reset the 24h window."""
        now = datetime.now(UTC)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM paper24h_run_state WHERE run_key = 'paper24h'").fetchone()
            if row:
                new_restarts = int(row["restart_count"]) + 1
                conn.execute(
                    "UPDATE paper24h_run_state SET restart_count = ?, updated_at = ? WHERE run_key = 'paper24h'",
                    (new_restarts, now.isoformat()),
                )
                out = dict(row)
                out["restart_count"] = new_restarts
                return out
            from datetime import timedelta

            deadline = now + timedelta(hours=duration_hours)
            conn.execute(
                """
                INSERT INTO paper24h_run_state (run_key, started_at_utc, deadline_utc, restart_count, status, report_path, updated_at)
                VALUES ('paper24h', ?, ?, 0, 'RUNNING', ?, ?)
                """,
                (now.isoformat(), deadline.isoformat(), report_path, now.isoformat()),
            )
            return {
                "run_key": "paper24h",
                "started_at_utc": now.isoformat(),
                "deadline_utc": deadline.isoformat(),
                "restart_count": 0,
                "status": "RUNNING",
                "report_path": report_path,
                "updated_at": now.isoformat(),
            }

    def mark_paper24h_status(self, status: str) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE paper24h_run_state SET status = ?, updated_at = ? WHERE run_key = 'paper24h'",
                (status, now),
            )
