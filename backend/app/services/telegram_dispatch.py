from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import json
import math
import os
import random
from uuid import uuid4
from app.strategy.geometry import check_plan
from typing import Iterable

from app.models.schemas import TradeIdea
from app.utils.database import get_connection


DISPATCH_PENDING = "PENDING"
DISPATCH_ATTEMPTED = "ATTEMPTED"
DISPATCH_SUCCEEDED = "SUCCEEDED"
DISPATCH_PARTIAL = "PARTIAL"
DISPATCH_FAILED_RETRYABLE = "FAILED_RETRYABLE"
DISPATCH_SUPPRESSED_DEDUPE = "SUPPRESSED_DEDUPE"
DISPATCH_PARTIAL_FINAL = "PARTIAL_FINAL"
DISPATCH_FAILED_PERMANENT = "FAILED_PERMANENT"

RECIPIENT_PENDING = "PENDING"
RECIPIENT_ATTEMPTED = "ATTEMPTED"
RECIPIENT_SENT = "SENT"
RECIPIENT_FAILED_RETRYABLE = "FAILED_RETRYABLE"
RECIPIENT_SUPPRESSED_DEDUPE = "SUPPRESSED_DEDUPE"
RECIPIENT_FAILED_PERMANENT = "FAILED_PERMANENT"


@dataclass(frozen=True)
class TelegramDispatchCandidate:
    dispatch_id: int
    trade_idea_id: int
    opportunity_key: str
    idea: TradeIdea
    recipient_chat_ids: tuple[int, ...]
    first_attempt: bool
    token: str


def _now(value: datetime | None = None) -> datetime:
    current = value or datetime.now(UTC)
    return current if current.tzinfo else current.replace(tzinfo=UTC)


def _iso(value: datetime | None = None) -> str:
    return _now(value).astimezone(UTC).replace(microsecond=0).isoformat()


def _parse_dt(value: str | datetime | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return _now(value) if isinstance(value, datetime) else None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _json_list(value: str | list | None) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return []
    return [str(item) for item in parsed] if isinstance(parsed, list) else []


def _idea_from_row(row: dict) -> TradeIdea:
    return TradeIdea(
        symbol=str(row["symbol"]),
        timeframe=str(row["timeframe"]),
        exchange=str(row["exchange"]),
        source=str(row["exchange"]),
        direction="Long" if str(row["direction"]).upper() == "LONG" else "Short",
        market_regime=row.get("market_regime"),
        higher_timeframe_bias=row.get("higher_timeframe_bias") or "HTF_NEUTRAL",
        history_created_at=_parse_dt(row.get("created_at")),
        tracking_deadline=__import__("app.services.crypto_exit_policy", fromlist=["deadline"]).deadline(row["created_at"],row["timeframe"]),
        market_volume_24h=row.get("market_volume_24h"),
        price_decimals=row.get("price_decimals"),
        setup_score=row.get("setup_score"),
        setup_grade=row.get("setup_grade"),
        entry_zone=(float(row["entry_zone_low"]), float(row["entry_zone_high"])),
        stop_loss=float(row["stop_loss"]),
        take_profit_1=float(row["take_profit_1"]),
        take_profit_2=float(row["take_profit_2"]),
        risk_reward_ratio=float(row["risk_reward"]),
        confidence_score=float(row["confidence"]),
        reason=str(row["reason"]),
        invalid_condition=str(row["invalidation"]),
        regime_score=row.get("regime_score"),
        regime_label=row.get("regime_label"),
        trend_alignment=row.get("trend_alignment"),
        regime_confidence_adjustment=float(row.get("regime_confidence_adjustment") or 0),
        reversal_confirmations=_json_list(row.get("reversal_confirmations")),
        regime_explanation=row.get("regime_explanation"),
        entry_status=row.get("entry_status") or "READY",
        signal_candle_time=_parse_dt(row.get("signal_candle_time")),
        setup_family=row.get("setup_family"),
        strategy_version=row.get("strategy_version"),
        edge_status=row.get("edge_status"),
        strategy_decision=row.get("strategy_decision"),
        v2_decision_reason=row.get("v2_decision_reason"),
        regime_confidence=row.get("regime_confidence"),
        entry_quality_status=row.get("entry_quality_status"),
        entry_quality_score=row.get("entry_quality_score"),
        entry_quality_reason=row.get("entry_quality_reason"),
        outcome_tracking_mode=row.get("outcome_tracking_mode"),
        v2_evaluated_at=_parse_dt(row.get("v2_evaluated_at")),
        opportunity_key=row.get("opportunity_key"),
        retest_confirmed_at=_parse_dt(row.get("retest_confirmed_at")),
        executable_at=_parse_dt(row.get("executable_at")),
        production_rule_accepted=(bool(row["production_rule_accepted"]) if row.get("production_rule_accepted") is not None else None),
        strict_trend_short_eligible=(bool(row["strict_trend_short_eligible"]) if row.get("strict_trend_short_eligible") is not None else None),
        strict_trigger_type=row.get("strict_trigger_type"),
        strict_confirmation_type=row.get("strict_confirmation_type"),
        strict_trigger_candle_time=_parse_dt(row.get("strict_trigger_candle_time")),
        strict_trigger_candle_completed=(bool(row["strict_trigger_candle_completed"]) if row.get("strict_trigger_candle_completed") is not None else None),
    )


def canonical_dispatch_cutoff() -> datetime:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT canonical_started_at FROM telegram_dispatch_config WHERE id = 1"
        ).fetchone()
    if row is None:
        raise RuntimeError("Telegram canonical dispatch cutoff is not initialized")
    return _parse_dt(row["canonical_started_at"]) or datetime.now(UTC)


LIVE = ("PENDING", "ATTEMPTED", "FAILED_RETRYABLE", "PARTIAL")
MAX_SENDS = 5


def ensure_obligation(c, trade_id):
    """Called inside the trade SAVEPOINT, including WAIT -> READY promotion."""
    row = c.execute("""SELECT t.strategy_version,t.strategy_decision,t.entry_status,
        t.opportunity_key,t.executable_at,t.expires_at,t.score_evaluation_id,
        cfg.rollout_max_id FROM trade_ideas t
        JOIN telegram_dispatch_config cfg ON cfg.id=1 WHERE t.id=?""", (trade_id,)).fetchone()
    if row is None or row["rollout_max_id"] is None:
        raise RuntimeError("Delivery migration incomplete")
    if not (row["strategy_version"] and row["strategy_decision"] == "TRADE"
            and row["entry_status"] == "READY"):
        return
    if not row["opportunity_key"] or not row["executable_at"]:
        raise ValueError("Missing canonical delivery identity")
    stamp = _iso()
    historical = trade_id <= row["rollout_max_id"]
    c.execute("""INSERT INTO telegram_dispatches
        (trade_idea_id,opportunity_key,status,eligible_at,created_at,updated_at,
         score_evaluation_id,deadline,terminal_reason,release_id)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(trade_idea_id) DO UPDATE SET
            duplicate_preventions=duplicate_preventions+1,
            score_evaluation_id=CASE WHEN attempt_count=0 THEN
                COALESCE(excluded.score_evaluation_id,score_evaluation_id) ELSE score_evaluation_id END,
            deadline=CASE WHEN attempt_count=0 THEN excluded.deadline ELSE deadline END
        WHERE opportunity_key=excluded.opportunity_key""",
        (trade_id, row["opportunity_key"], "SUPPRESSED" if historical else "PENDING",
         row["executable_at"], stamp, stamp, row["score_evaluation_id"], row["expires_at"],
         "PRE_ROLLOUT" if historical else None, os.getenv("RELEASE_SHA")))
    if c.execute("SELECT changes()").fetchone()[0] != 1:
        raise RuntimeError("Delivery identity conflict")


def _reason(row, current):
    if not row or row["opportunity_key"] != row["dispatch_key"]:
        return "IDENTITY_MISMATCH"
    try:
        if not row["executable_at"] or _parse_dt(row["executable_at"]) < _parse_dt(row["cutoff"]):
            return "BEFORE_CUTOFF"
        if any(x and _parse_dt(x) <= current for x in (row["expires_at"], row["deadline"])):
            return "EXPIRED"
    except (ValueError, TypeError):
        return "INVALID_TIMESTAMP"
    if not (row["strategy_version"] and row["strategy_decision"] == "TRADE"
            and row["entry_status"] == "READY" and row["lifecycle_status"] == "active"
            and row["result"] == "OPEN" and row["status"] in ("PENDING", "OPEN")
            and not any(row[k] for k in ("entry_triggered_at", "closed_at", "tp1_hit_at",
                                          "tp2_hit_at", "sl_hit_at", "expired_at"))):
        return "NO_LONGER_ACTIONABLE"
    verdict = check_plan(row)
    return None if verdict.valid else verdict.reason


def _signal(c, dispatch_id):
    row = c.execute("""SELECT t.*,d.opportunity_key dispatch_key,d.deadline,
        cfg.canonical_started_at cutoff FROM telegram_dispatches d
        JOIN trade_ideas t ON t.id=d.trade_idea_id
        JOIN telegram_dispatch_config cfg ON cfg.id=1 WHERE d.id=?""", (dispatch_id,)).fetchone()
    return dict(row) if row else None


def _finish(c, recipient_id, status, reason, stamp):
    c.execute("""UPDATE telegram_dispatch_recipients SET status=?,terminal_reason=?,
                 next_attempt_at=NULL,updated_at=? WHERE id=?""", (status,reason,stamp,recipient_id))


def _suppress(c, dispatch_id, reason, stamp):
    status = "EXPIRED" if reason == "EXPIRED" else "SUPPRESSED"
    c.execute("""UPDATE telegram_dispatch_recipients SET status=?,terminal_reason=?,
        next_attempt_at=NULL,updated_at=? WHERE dispatch_id=? AND
        (status IN ('PENDING','FAILED_RETRYABLE') OR
         (status='ATTEMPTED' AND send_started_at IS NULL AND claim_token IS NOT NULL))""",
        (status, reason, stamp, dispatch_id))
    if c.execute("SELECT 1 FROM telegram_dispatch_recipients WHERE dispatch_id=?", (dispatch_id,)).fetchone():
        _refresh_dispatch(c, dispatch_id, stamp)
    else:
        c.execute("UPDATE telegram_dispatches SET status=?,terminal_reason=?,updated_at=? WHERE id=?",
                  (status,reason,stamp,dispatch_id))


def claim_telegram_dispatches(subscriber_chat_ids: Iterable[int], *, limit=50, now=None,
                              attempted_retry_after_seconds=300) -> list[TelegramDispatchCandidate]:
    current = _now(now)
    stamp = _iso(current)
    ttl = timedelta(seconds=max(1, min(300, attempted_retry_after_seconds)))
    lease = _iso(current + ttl)
    candidates = []
    subscribers = {int(chat_id) for chat_id in subscriber_chat_ids}
    with get_connection() as c:
        c.execute("BEGIN IMMEDIATE")
        subscribers.difference_update(int(r[0]) for r in c.execute(
            "SELECT chat_id FROM telegram_dispatch_recipient_blocks WHERE cleared_at IS NULL"))
        # Select from the outbox, even after tracking has closed the trade.
        rows = c.execute("""SELECT d.* FROM telegram_dispatches d
            WHERE d.status IN ('PENDING','ATTEMPTED','FAILED_RETRYABLE','PARTIAL') AND
            (d.recipients_initialized_at IS NULL OR datetime(d.deadline)<=datetime(?) OR EXISTS (
                SELECT 1 FROM telegram_dispatch_recipients r WHERE r.dispatch_id=d.id AND
                (r.status='PENDING' OR
                (r.status='FAILED_RETRYABLE' AND COALESCE(datetime(r.next_attempt_at),'')<=datetime(?)) OR
                (r.status='ATTEMPTED' AND COALESCE(datetime(r.lease_until),'')<=datetime(?)))))
            ORDER BY d.id LIMIT ?""", (stamp,stamp,stamp,min(250,max(1,int(limit))))).fetchall()
        for d in rows:
            did = d["id"]
            row = _signal(c, did)
            reason = _reason(row, current)
            # Unfenced legacy attempts and lost acknowledgements are never replayed.
            c.execute("""UPDATE telegram_dispatch_recipients SET status='UNKNOWN_PROVIDER_RESULT',
                terminal_reason='LEASE_LOST_AFTER_SEND',updated_at=?
                WHERE dispatch_id=? AND status='ATTEMPTED' AND (claim_token IS NULL OR send_started_at IS NOT NULL)
                AND COALESCE(datetime(lease_until),'')<=datetime(?)""",(stamp,did,stamp))
            if reason:
                _suppress(c,did,reason,stamp)
                continue
            try:
                idea = _idea_from_row(row)
            except (TypeError, ValueError, OverflowError):
                _suppress(c,did,"INVALID_PAYLOAD",stamp)
                continue
            if not d["recipients_initialized_at"]:
                if not subscribers:
                    _suppress(c,did,"NO_ELIGIBLE_RECIPIENTS",stamp)
                    continue
                c.executemany("""INSERT INTO telegram_dispatch_recipients
                    (dispatch_id,chat_id,status,created_at,updated_at) VALUES(?,?,'PENDING',?,?)
                    ON CONFLICT(dispatch_id,chat_id) DO NOTHING""",
                    [(did,str(chat),stamp,stamp) for chat in sorted(subscribers)])
                c.execute("UPDATE telegram_dispatches SET recipients_initialized_at=? WHERE id=?", (stamp,did))
            token = uuid4().hex
            claimed = []
            recipients = c.execute("""SELECT * FROM telegram_dispatch_recipients WHERE dispatch_id=?
                AND (status='PENDING' OR (status='FAILED_RETRYABLE' AND COALESCE(datetime(next_attempt_at),'')<=datetime(?))
                 OR (status='ATTEMPTED' AND COALESCE(datetime(lease_until),'')<=datetime(?))) ORDER BY id""",
                (did,stamp,stamp)).fetchall()
            for r in recipients:
                if r["sent_at"] is not None:
                    _finish(c,r["id"],"SENT","EXISTING_ACK",stamp)
                    continue
                if int(r["chat_id"]) not in subscribers:
                    _finish(c,r["id"],"SUPPRESSED","RECIPIENT_INELIGIBLE",stamp)
                    continue
                if r["send_count"] >= MAX_SENDS:
                    _finish(c,r["id"],"FAILED_PERMANENT","RETRY_LIMIT",stamp)
                    continue
                c.execute("""UPDATE telegram_dispatch_recipients SET status='ATTEMPTED',
                    attempt_count=attempt_count+1,first_claim_at=COALESCE(first_claim_at,?),
                    last_attempt_at=?,updated_at=?,claim_token=?,lease_until=?,send_started_at=NULL,
                    next_attempt_at=NULL WHERE id=?""", (stamp,stamp,stamp,token,lease,r["id"]))
                claimed.append(int(r["chat_id"]))
            if not claimed:
                _refresh_dispatch(c,did,stamp)
                continue
            c.execute("""UPDATE telegram_dispatches SET status='ATTEMPTED',attempt_count=attempt_count+1,
                first_claim_at=COALESCE(first_claim_at,?),first_attempt_at=COALESCE(first_attempt_at,?),
                last_attempt_at=?,updated_at=? WHERE id=?""",(stamp,stamp,stamp,stamp,did))
            first = not c.execute("""SELECT 1 FROM telegram_dispatch_recipients
                WHERE dispatch_id=? AND (first_send_at IS NOT NULL OR status='SENT')""",(did,)).fetchone()
            candidates.append(TelegramDispatchCandidate(did,row["id"],row["opportunity_key"],
                                                         idea,tuple(claimed),first,token))
    return candidates


@contextmanager
def _transition(session):
    if session is None:
        with get_connection() as c:
            yield c
        return
    if session.in_transaction:
        raise RuntimeError("Delivery transition requires a clean connection")
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise


def begin_send(candidate, chat_id, subscribers, *, now=None, session=None):
    """Fence the final send. Commit the uncertainty boundary before network I/O."""
    did = candidate.dispatch_id
    with _transition(session) as c:
        c.execute("BEGIN IMMEDIATE")
        current = _now(now)
        stamp = _iso(current)
        r = c.execute("""SELECT * FROM telegram_dispatch_recipients
            WHERE dispatch_id=? AND chat_id=? AND status='ATTEMPTED' AND claim_token=?
            AND lease_until>? AND send_started_at IS NULL AND sent_at IS NULL
            AND EXISTS (SELECT 1 FROM telegram_dispatches d WHERE d.id=dispatch_id
                        AND d.status IN ('ATTEMPTED','PARTIAL','FAILED_RETRYABLE'))""",
            (did,str(chat_id),candidate.token,stamp)).fetchone()
        if not r:
            return False
        row = _signal(c,did)
        reason = _reason(row,current)
        if not reason and (row["opportunity_key"] != candidate.opportunity_key or
                check_plan(row) != check_plan(candidate.idea)):
            reason = "PLAN_CHANGED"
        if reason:
            _suppress(c,did,reason,stamp)
            return False
        if chat_id not in subscribers or c.execute("""SELECT 1 FROM telegram_dispatch_recipient_blocks
                WHERE chat_id=? AND cleared_at IS NULL""",(str(chat_id),)).fetchone():
            _finish(c,r["id"],"SUPPRESSED","RECIPIENT_INELIGIBLE",stamp)
            _refresh_dispatch(c,did,stamp)
            return False
        c.execute("""UPDATE telegram_dispatch_recipients SET send_started_at=?,
            first_send_at=COALESCE(first_send_at,?),send_count=send_count+1,
            last_retry_at=CASE WHEN send_count>0 THEN ? ELSE last_retry_at END,
            updated_at=? WHERE id=?""",(stamp,stamp,stamp,stamp,r["id"]))
        return True



def _refresh_dispatch(connection, dispatch_id: int, timestamp: str) -> str:
    counts = {
        row["status"]: int(row["count"])
        for row in connection.execute(
            """
            SELECT status, COUNT(*) AS count
            FROM telegram_dispatch_recipients
            WHERE dispatch_id = ?
            GROUP BY status
            """,
            (dispatch_id,),
        ).fetchall()
    }
    total = sum(counts.values())
    sent = counts.get(RECIPIENT_SENT, 0)
    final = total - sum(counts.get(state,0) for state in LIVE)
    reason = None
    if total and sent == total:
        status = DISPATCH_SUCCEEDED
    elif total and final == total:
        if sent:
            status = DISPATCH_PARTIAL_FINAL
        elif counts.get("UNKNOWN_PROVIDER_RESULT"):
            status = "UNKNOWN_PROVIDER_RESULT"
        elif len(counts) == 1:
            status = next(iter(counts))
        else:
            status = DISPATCH_FAILED_PERMANENT
        reasons = connection.execute("""SELECT DISTINCT terminal_reason FROM telegram_dispatch_recipients
            WHERE dispatch_id=? AND terminal_reason IS NOT NULL""",(dispatch_id,)).fetchall()
        reason = reasons[0][0] if len(reasons)==1 else "MIXED_RESULTS"
    elif sent:
        status = DISPATCH_PARTIAL
    elif counts.get(RECIPIENT_FAILED_RETRYABLE, 0):
        status = DISPATCH_FAILED_RETRYABLE
    elif counts.get(RECIPIENT_ATTEMPTED, 0):
        status = DISPATCH_ATTEMPTED
    else:
        status = DISPATCH_PENDING
    connection.execute(
        """
        UPDATE telegram_dispatches
        SET status = ?, dispatched_at = CASE WHEN ? IN ('SUCCEEDED','PARTIAL_FINAL') THEN COALESCE(dispatched_at, ?) ELSE dispatched_at END,
            updated_at = ?,terminal_reason = ?
        WHERE id = ?
        """,
        (status, status, timestamp, timestamp, reason, dispatch_id),
    )
    return status


def mark_telegram_recipient_success(
    dispatch_id: int,
    chat_id: int,
    *,
    telegram_message_id: int | None = None,
    token: str | None = None,
    now: datetime | None = None,
    session=None,
) -> str:
    timestamp = _iso(now)
    with _transition(session) as connection:
        connection.execute(
            """
            UPDATE telegram_dispatch_recipients
            SET status = 'SENT', sent_at = COALESCE(sent_at, ?),
                telegram_message_id = COALESCE(telegram_message_id, ?),
                last_error = NULL, next_attempt_at = NULL, updated_at = ?
            WHERE dispatch_id = ? AND chat_id = ? AND status IN ('ATTEMPTED','FAILED_RETRYABLE')
              AND ((? IS NULL AND send_started_at IS NULL AND attempt_count<=1)
                   OR (claim_token=? AND send_started_at IS NOT NULL))
            """,
            (timestamp, telegram_message_id, timestamp, dispatch_id, str(int(chat_id)),token,token),
        )
        return _refresh_dispatch(connection, dispatch_id, timestamp)


def permanent_telegram_failure_reason(error: str) -> str | None:
    text = str(error).lower()
    if "bot was blocked" in text or "blocked by the user" in text:
        return "BLOCKED"
    if "chat not found" in text:
        return "CHAT_NOT_FOUND"
    if "user is deactivated" in text:
        return "DEACTIVATED"
    if text.startswith("forbidden:") or "bot was kicked" in text:
        return "FORBIDDEN"
    return None


def _quarantine_recipient(connection, chat_id: str, reason: str, timestamp: str) -> int:
    dispatch_ids = [row[0] for row in connection.execute("""SELECT DISTINCT dispatch_id
        FROM telegram_dispatch_recipients WHERE chat_id=? AND (status IN ('PENDING','FAILED_RETRYABLE') OR (status='ATTEMPTED' AND send_started_at IS NULL))""", (chat_id,))]
    connection.execute("""INSERT INTO telegram_dispatch_recipient_blocks(chat_id,reason_code,blocked_at)
        VALUES (?,?,?) ON CONFLICT(chat_id) DO UPDATE SET
        reason_code=excluded.reason_code,blocked_at=excluded.blocked_at,cleared_at=NULL""", (chat_id,reason,timestamp))
    cursor = connection.execute("""UPDATE telegram_dispatch_recipients
        SET status='FAILED_PERMANENT', next_attempt_at=NULL,
            last_error=?,terminal_reason=?,updated_at=?
        WHERE chat_id=? AND (status IN ('PENDING','FAILED_RETRYABLE') OR (status='ATTEMPTED' AND send_started_at IS NULL))""", (reason,reason,timestamp,chat_id))
    for dispatch_id in dispatch_ids:
        _refresh_dispatch(connection,dispatch_id,timestamp)
    connection.execute("""UPDATE telegram_dispatch_event_recipients SET status='FAILED_PERMANENT',failure_code=?
      WHERE original_recipient_id IN (SELECT id FROM telegram_dispatch_recipients WHERE chat_id=?)
      AND status IN ('PENDING','FAILED_RETRYABLE','ATTEMPTED')""", (reason,chat_id))
    return cursor.rowcount


def mark_telegram_recipient_failure(
    dispatch_id: int, chat_id: int, error: str, *, now: datetime | None = None,
    permanent_reason: str | None = None, retry_after_seconds: float = 0,
    token: str | None = None, unknown=False, permanent_payload=False,
) -> str:
    current = _now(now)
    stamp = _iso(current)
    with get_connection() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("""SELECT * FROM telegram_dispatch_recipients
                        WHERE dispatch_id=? AND chat_id=? AND status='ATTEMPTED'
                        AND ((? IS NULL AND send_started_at IS NULL AND attempt_count<=1)
                   OR (claim_token=? AND send_started_at IS NOT NULL))""",
                      (dispatch_id,str(chat_id),token,token)).fetchone()
        if not r:
            return _refresh_dispatch(c,dispatch_id,stamp)
        reason = permanent_reason or permanent_telegram_failure_reason(error)
        if reason:
            _finish(c,r["id"],"FAILED_PERMANENT",reason,stamp)
            _quarantine_recipient(c,str(chat_id),reason,stamp)
        elif unknown:
            _finish(c,r["id"],"UNKNOWN_PROVIDER_RESULT","ACCEPTANCE_UNKNOWN",stamp)
        elif permanent_payload or r["send_count"] >= MAX_SENDS:
            _finish(c,r["id"],"FAILED_PERMANENT","PROVIDER_REJECTED" if permanent_payload else "RETRY_LIMIT",stamp)
        else:
            delay = min(600, 15 * 2 ** max(0,r["send_count"]-1))
            # Jitter the local schedule. A longer provider pause takes precedence.
            # Round up to whole UTC seconds so truncation cannot retry early.
            wait = math.ceil(max(delay + random.uniform(0,delay/4), retry_after_seconds)
                             + current.microsecond / 1_000_000)
            due = _iso(current + timedelta(seconds=wait))
            code = "RATE_LIMIT" if retry_after_seconds else "TEMPORARY_ERROR"
            c.execute("""UPDATE telegram_dispatch_recipients SET status='FAILED_RETRYABLE',
                last_error=?, next_attempt_at=?, updated_at=?,send_started_at=NULL WHERE id=?""",
                (code,due,stamp,r["id"]))
        return _refresh_dispatch(c,dispatch_id,stamp)


def recipient_is_claimed(dispatch_id: int, chat_id: int) -> bool:
    with get_connection() as connection:
        return connection.execute("""SELECT 1 FROM telegram_dispatch_recipients r
            WHERE r.dispatch_id=? AND r.chat_id=? AND r.status='ATTEMPTED'
            AND NOT EXISTS (SELECT 1 FROM telegram_dispatch_recipient_blocks b
                            WHERE b.chat_id=r.chat_id AND b.cleared_at IS NULL)""", (dispatch_id,str(int(chat_id)))).fetchone() is not None


def clear_crypto_recipient_block(chat_id: int, *, now: datetime | None = None) -> None:
    """Explicit re-subscription affects future dispatches; preserve old receipts."""
    with get_connection() as connection:
        connection.execute("UPDATE telegram_dispatch_recipient_blocks SET cleared_at=? WHERE chat_id=?", (_iso(now),str(int(chat_id))))


def migrate_permanent_telegram_failures(*, now: datetime | None = None) -> dict:
    """Run after the approved backup: close known permanent crypto failures only."""
    timestamp = _iso(now)
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute("""SELECT chat_id,last_error FROM telegram_dispatch_recipients
            WHERE status IN ('PENDING','ATTEMPTED','FAILED_RETRYABLE') AND last_error IS NOT NULL""").fetchall()
        blocks = {row["chat_id"]:reason for row in rows
                  if (reason := permanent_telegram_failure_reason(row["last_error"]))}
        affected = sum(_quarantine_recipient(connection,chat_id,reason,timestamp) for chat_id,reason in blocks.items())
    return {"blocked_crypto_recipients":len(blocks),"permanent_failure_rows":affected}


def suppress_telegram_dispatch_for_dedupe(dispatch_id, reason, *, token, now=None):
    stamp = _iso(now)
    with get_connection() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("""UPDATE telegram_dispatch_recipients SET status='SUPPRESSED_DEDUPE',
            terminal_reason='LEGACY_DEDUPE',updated_at=? WHERE dispatch_id=? AND claim_token=?
            AND status='ATTEMPTED' AND send_started_at IS NULL""",(stamp,dispatch_id,token))
        _refresh_dispatch(c,dispatch_id,stamp)


def telegram_dispatch_record(trade_idea_id: int) -> dict | None:
    with get_connection() as connection:
        row = connection.execute(
            "SELECT * FROM telegram_dispatches WHERE trade_idea_id = ?",
            (trade_idea_id,),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["recipients"] = [
            dict(recipient)
            for recipient in connection.execute(
                "SELECT * FROM telegram_dispatch_recipients WHERE dispatch_id = ? ORDER BY id",
                (row["id"],),
            ).fetchall()
        ]
    return result
