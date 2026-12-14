"""Private operator check for INITIAL_SIGNAL. No provider calls or subscriber data."""
import math
from app.services.telegram_dispatch import _iso
from app.utils.database import get_connection


def reconcile(*, repair=False, now=None):
    """Detect drift. Optional repair records a tombstone only, never a send."""
    stamp = _iso(now)
    with get_connection() as c:
        c.execute("BEGIN IMMEDIATE" if repair else "BEGIN")

        def scalar(query, *values):
            return c.execute(query, values).fetchone()[0]

        boundary = scalar("SELECT rollout_max_id FROM telegram_dispatch_config WHERE id=1")
        if boundary is None:
            raise RuntimeError("Delivery rollout incomplete")
        cohort = """ FROM trade_ideas t LEFT JOIN telegram_dispatches d ON t.id=d.trade_idea_id
            WHERE t.id>? AND t.strategy_version IS NOT NULL AND t.strategy_decision='TRADE'
            AND t.entry_status='READY' AND t.executable_at IS NOT NULL AND t.opportunity_key IS NOT NULL"""
        missing = cohort + " AND d.id IS NULL"
        result = dict(event_type="INITIAL_SIGNAL", watermark=boundary, as_of=stamp,
                      eligible_admissions=scalar("SELECT count(*)"+cohort,boundary),
                      missing=scalar("SELECT count(*)"+missing,boundary), repaired=0)
        if repair:
            result["repaired"] = c.execute("""INSERT INTO telegram_dispatches
                (trade_idea_id,opportunity_key,status,eligible_at,created_at,updated_at,
                 score_evaluation_id,deadline,terminal_reason)
                SELECT t.id,t.opportunity_key,'SUPPRESSED',t.executable_at,?,?,t.score_evaluation_id,
                       t.expires_at,'MISSING_OBLIGATION'""" + missing +
                " ON CONFLICT(opportunity_key) DO NOTHING",(stamp,stamp,boundary)).rowcount
        result["remaining_missing"] = scalar("SELECT count(*)"+missing,boundary)
        result["orphaned"] = scalar("""SELECT count(*) FROM telegram_dispatches d LEFT JOIN trade_ideas t
            ON t.id=d.trade_idea_id WHERE t.id IS NULL OR d.opportunity_key IS NOT t.opportunity_key""")
        result["orphaned_recipients"] = scalar("""SELECT count(*) FROM telegram_dispatch_recipients r
            LEFT JOIN telegram_dispatches d ON d.id=r.dispatch_id WHERE d.id IS NULL""")
        result["duplicates"] = scalar("""SELECT count(*)-min(count(DISTINCT trade_idea_id),
            count(DISTINCT opportunity_key)) FROM telegram_dispatches""")
        result["stuck_claims"] = scalar("""SELECT count(*) FROM telegram_dispatch_recipients
            WHERE status='ATTEMPTED' AND COALESCE(datetime(lease_until),'')<=datetime(?)""", stamp)
        result["missing_acknowledgements"] = scalar("""SELECT count(*) FROM telegram_dispatch_recipients
            WHERE (status='SENT' AND sent_at IS NULL) OR status='UNKNOWN_PROVIDER_RESULT'
            OR (status='ATTEMPTED' AND send_started_at IS NOT NULL AND lease_until<=?)""", stamp)
        result["invalid_states"] = scalar("""SELECT count(*) FROM telegram_dispatch_recipients
            WHERE (sent_at IS NOT NULL AND status!='SENT') OR
              (status='FAILED_RETRYABLE' AND next_attempt_at IS NULL) OR status NOT IN
              ('PENDING','ATTEMPTED','FAILED_RETRYABLE','SENT','FAILED_PERMANENT','SUPPRESSED_DEDUPE',
               'UNKNOWN_PROVIDER_RESULT','SUPPRESSED','EXPIRED')""") + scalar("""SELECT count(*)
              FROM telegram_dispatches d WHERE status NOT IN ('PENDING','ATTEMPTED','FAILED_RETRYABLE',
              'PARTIAL','SUCCEEDED','PARTIAL_FINAL','FAILED_PERMANENT','SUPPRESSED_DEDUPE',
              'UNKNOWN_PROVIDER_RESULT','SUPPRESSED','EXPIRED')
              OR (status='SUCCEEDED' AND NOT EXISTS (SELECT 1 FROM telegram_dispatch_recipients r
                  WHERE r.dispatch_id=d.id AND r.status='SENT' AND r.sent_at IS NOT NULL))
              OR (recipients_initialized_at IS NOT NULL AND NOT EXISTS
                  (SELECT 1 FROM telegram_dispatch_recipients r WHERE r.dispatch_id=d.id))""")
        pending = """ FROM telegram_dispatches d LEFT JOIN trade_ideas t ON t.id=d.trade_idea_id
            WHERE d.status IN ('PENDING','ATTEMPTED','PARTIAL','FAILED_RETRYABLE')"""
        result["expired_pending"] = scalar("SELECT count(*)"+pending+
            " AND datetime(COALESCE(d.deadline,t.expires_at))<=datetime(?)",stamp)
        result["pending"] = scalar("SELECT count(*)"+pending)
        result["oldest_pending_seconds"] = scalar(
            "SELECT max(0,unixepoch(?)-unixepoch(min(d.created_at)))"+pending,stamp)
        result["obligations_created"] = scalar("SELECT count(*) FROM telegram_dispatches WHERE trade_idea_id>?",boundary)
        result["duplicate_preventions"] = scalar("SELECT coalesce(sum(duplicate_preventions),0) FROM telegram_dispatches")
        for table in ("telegram_dispatches", "telegram_dispatch_recipients"):
            result[table] = {r[0]:r[1] for r in c.execute(f"SELECT status,count(*) FROM {table} GROUP BY status")}
        latencies = [r[0] for r in c.execute("""SELECT unixepoch(r.sent_at)-unixepoch(d.eligible_at) AS elapsed
            FROM telegram_dispatch_recipients r JOIN telegram_dispatches d ON d.id=r.dispatch_id
            WHERE d.trade_idea_id>? AND r.status='SENT' AND elapsed IS NOT NULL ORDER BY elapsed""",(boundary,))]
        result["ack_seconds"] = {f"p{p}": latencies[math.ceil(len(latencies)*p/100)-1] if latencies else None
                                 for p in (50,95,99)}
        return result
