"""Isolated SQLite persistence for Swift AI decisions and counterfactual tracking.

Design invariants:
- Strictly isolated database (never touches production `swiftchart.db` or `execution_bot.db`).
- Write-once immutable decisions (`INSERT OR IGNORE` on `decision_id`).
- WAL mode + busy timeout for safe concurrent reads.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from swift_ai.schemas import CounterfactualOutcome, DecisionRecord

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS swift_ai_decisions (
    decision_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    opportunity_key TEXT,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    decision_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    action TEXT NOT NULL,
    size_multiplier REAL NOT NULL,
    original_levels_json TEXT NOT NULL,
    rationale TEXT NOT NULL,
    supporting_stats_json TEXT NOT NULL,
    risk_warnings_json TEXT NOT NULL,
    evidence_quality TEXT NOT NULL,
    reassessment_conditions_json TEXT NOT NULL,
    wait_reassessment_deadline_utc TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    model_version TEXT,
    is_mocked INTEGER NOT NULL,
    latency_ms REAL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    validation_failures_json TEXT NOT NULL DEFAULT '[]',
    fail_closed_reason TEXT,
    evidence_fingerprint TEXT NOT NULL,
    evidence_snapshot_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_swift_ai_decisions_signal
    ON swift_ai_decisions (signal_id, decision_at);
CREATE INDEX IF NOT EXISTS idx_swift_ai_decisions_action
    ON swift_ai_decisions (action, decision_at);
CREATE INDEX IF NOT EXISTS idx_swift_ai_decisions_opp_key
    ON swift_ai_decisions (opportunity_key);

CREATE TABLE IF NOT EXISTS swift_ai_counterfactuals (
    decision_id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL,
    opportunity_key TEXT,
    decision_action TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    evaluation_source TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    status TEXT NOT NULL,
    result TEXT NOT NULL,
    pnl_r_multiple REAL,
    net_r REAL,
    mfe_r REAL,
    mae_r REAL,
    candles_to_resolution INTEGER,
    counterfactual_verdict TEXT NOT NULL,
    tracking_evidence_json TEXT NOT NULL,
    FOREIGN KEY (decision_id) REFERENCES swift_ai_decisions(decision_id)
);

CREATE INDEX IF NOT EXISTS idx_swift_ai_cf_verdict
    ON swift_ai_counterfactuals (counterfactual_verdict, decision_action);
"""


class DecisionStore:
    """Isolated SQLite store for immutable Swift AI decisions and counterfactual outcomes."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            existing = {r["name"] for r in conn.execute("PRAGMA table_info(swift_ai_decisions)").fetchall()}
            additions = {
                "wait_reassessment_deadline_utc": "TEXT",
                "model_version": "TEXT",
                "latency_ms": "REAL",
                "prompt_tokens": "INTEGER",
                "completion_tokens": "INTEGER",
                "total_tokens": "INTEGER",
                "validation_failures_json": "TEXT NOT NULL DEFAULT '[]'",
            }
            for col, col_def in additions.items():
                if col not in existing:
                    conn.execute(f"ALTER TABLE swift_ai_decisions ADD COLUMN {col} {col_def}")

    def save_decision(self, record: DecisionRecord) -> bool:
        """Persist a decision write-once. Returns True if inserted, False if already present."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO swift_ai_decisions (
                    decision_id, schema_version, signal_id, opportunity_key,
                    symbol, timeframe, direction, strategy_version,
                    decision_at, created_at, action, size_multiplier,
                    original_levels_json, rationale, supporting_stats_json,
                    risk_warnings_json, evidence_quality, reassessment_conditions_json,
                    wait_reassessment_deadline_utc, provider, model, model_version,
                    is_mocked, latency_ms, prompt_tokens, completion_tokens, total_tokens,
                    validation_failures_json, fail_closed_reason,
                    evidence_fingerprint, evidence_snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.decision_id,
                    record.schema_version,
                    record.signal_id,
                    record.opportunity_key,
                    record.symbol,
                    record.timeframe,
                    record.direction,
                    record.strategy_version,
                    record.decision_at,
                    record.created_at,
                    record.action,
                    record.size_multiplier,
                    record.original_trade_levels.model_dump_json(),
                    record.rationale,
                    json.dumps(record.supporting_statistics, sort_keys=True, default=str),
                    json.dumps(record.risk_warnings, default=str),
                    record.evidence_quality,
                    json.dumps(record.reassessment_conditions, default=str),
                    record.wait_reassessment_deadline_utc,
                    record.provider,
                    record.model,
                    record.model_version,
                    1 if record.is_mocked else 0,
                    record.latency_ms,
                    record.prompt_tokens,
                    record.completion_tokens,
                    record.total_tokens,
                    json.dumps(record.validation_failures, default=str),
                    record.fail_closed_reason,
                    record.evidence_fingerprint,
                    json.dumps(record.evidence_snapshot, sort_keys=True, default=str),
                ),
            )
            return cur.rowcount == 1

    def get_decision(self, decision_id: str) -> DecisionRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM swift_ai_decisions WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
        return self._row_to_decision(row) if row else None

    def list_decisions(self, *, action: str | None = None, limit: int = 100) -> list[DecisionRecord]:
        with self._connect() as conn:
            if action:
                rows = conn.execute(
                    "SELECT * FROM swift_ai_decisions WHERE action = ? ORDER BY decision_at ASC LIMIT ?",
                    (action, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM swift_ai_decisions ORDER BY decision_at ASC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [self._row_to_decision(r) for r in rows]

    def list_skipped_pending_counterfactual(self, limit: int = 100) -> list[DecisionRecord]:
        """Return WAIT/REJECT/ABSTAIN decisions that do not yet have a counterfactual outcome."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT d.* FROM swift_ai_decisions d
                LEFT JOIN swift_ai_counterfactuals c ON c.decision_id = d.decision_id
                WHERE d.action IN ('WAIT', 'REJECT', 'ABSTAIN')
                  AND c.decision_id IS NULL
                ORDER BY d.decision_at ASC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [self._row_to_decision(r) for r in rows]

    def save_counterfactual(self, outcome: CounterfactualOutcome) -> bool:
        """Persist a counterfactual outcome for a skipped decision (write-once)."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO swift_ai_counterfactuals (
                    decision_id, signal_id, opportunity_key, decision_action,
                    evaluated_at, evaluation_source, rule_version, status, result,
                    pnl_r_multiple, net_r, mfe_r, mae_r, candles_to_resolution,
                    counterfactual_verdict, tracking_evidence_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    outcome.decision_id,
                    outcome.signal_id,
                    outcome.opportunity_key,
                    outcome.decision_action,
                    outcome.evaluated_at,
                    outcome.evaluation_source,
                    outcome.rule_version,
                    outcome.status,
                    outcome.result,
                    outcome.pnl_r_multiple,
                    outcome.net_r,
                    outcome.mfe_r,
                    outcome.mae_r,
                    outcome.candles_to_resolution,
                    outcome.counterfactual_verdict,
                    json.dumps(outcome.tracking_evidence, sort_keys=True, default=str),
                ),
            )
            return cur.rowcount == 1

    def get_counterfactual(self, decision_id: str) -> CounterfactualOutcome | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM swift_ai_counterfactuals WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
        if not row:
            return None
        return CounterfactualOutcome(
            decision_id=row["decision_id"],
            signal_id=row["signal_id"],
            opportunity_key=row["opportunity_key"],
            decision_action=row["decision_action"],
            evaluated_at=row["evaluated_at"],
            evaluation_source=row["evaluation_source"],
            rule_version=row["rule_version"],
            status=row["status"],
            result=row["result"],
            pnl_r_multiple=row["pnl_r_multiple"],
            net_r=row["net_r"],
            mfe_r=row["mfe_r"],
            mae_r=row["mae_r"],
            candles_to_resolution=row["candles_to_resolution"],
            counterfactual_verdict=row["counterfactual_verdict"],
            tracking_evidence=json.loads(row["tracking_evidence_json"] or "{}"),
        )

    def counterfactual_summary(self) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT decision_action, counterfactual_verdict, COUNT(*) AS n,
                       ROUND(AVG(COALESCE(net_r, pnl_r_multiple)), 4) AS avg_r
                FROM swift_ai_counterfactuals
                GROUP BY decision_action, counterfactual_verdict
                ORDER BY decision_action, counterfactual_verdict
                """
            ).fetchall()
        return {
            "total_evaluated": sum(int(r["n"]) for r in rows),
            "breakdown": [dict(r) for r in rows],
        }

    @staticmethod
    def _row_to_decision(row: sqlite3.Row) -> DecisionRecord:
        return DecisionRecord(
            schema_version=row["schema_version"],
            decision_id=row["decision_id"],
            signal_id=row["signal_id"],
            opportunity_key=row["opportunity_key"],
            symbol=row["symbol"],
            timeframe=row["timeframe"],
            direction=row["direction"],
            strategy_version=row["strategy_version"],
            decision_at=row["decision_at"],
            created_at=row["created_at"],
            action=row["action"],
            size_multiplier=float(row["size_multiplier"]),
            original_trade_levels=json.loads(row["original_levels_json"]),
            rationale=row["rationale"],
            supporting_statistics=json.loads(row["supporting_stats_json"] or "{}"),
            risk_warnings=json.loads(row["risk_warnings_json"] or "[]"),
            evidence_quality=row["evidence_quality"],
            reassessment_conditions=json.loads(row["reassessment_conditions_json"] or "[]"),
            wait_reassessment_deadline_utc=row["wait_reassessment_deadline_utc"],
            provider=row["provider"],
            model=row["model"],
            model_version=row["model_version"],
            is_mocked=bool(row["is_mocked"]),
            latency_ms=row["latency_ms"],
            prompt_tokens=row["prompt_tokens"],
            completion_tokens=row["completion_tokens"],
            total_tokens=row["total_tokens"],
            validation_failures=json.loads(row["validation_failures_json"] or "[]"),
            fail_closed_reason=row["fail_closed_reason"],
            evidence_fingerprint=row["evidence_fingerprint"],
            evidence_snapshot=json.loads(row["evidence_snapshot_json"] or "{}"),
        )
