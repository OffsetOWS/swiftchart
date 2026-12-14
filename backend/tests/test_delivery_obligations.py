import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, UTC, timedelta
from types import SimpleNamespace
import sqlite3
import time

import pytest
from telegram.error import RetryAfter, TimedOut, BadRequest
from app.services import telegram_dispatch as outbox
from app.services.delivery_audit import reconcile
from app.services.trade_history import save_trade_ideas
from app.utils import database as db
from bot import alerts
from test_canonical_telegram_dispatch import idea, configure_db, FakeBot, save


@pytest.fixture(autouse=True)
def private(monkeypatch,tmp_path):
    configure_db(monkeypatch,tmp_path)


def record(identifier=1):
    return outbox.telegram_dispatch_record(identifier)


def execute(sql):
    with db.get_connection() as c:
        c.execute(sql)


def test_eight_before_first_poll():
    ids = save_trade_ideas([idea(symbol=f"CASE{i}USDT") for i in range(8)])
    assert len(ids)==8 and all(record(i)["status"]=="PENDING" for i in ids)
    execute("UPDATE trade_ideas SET status=CASE WHEN id%2=0 THEN 'ENTRY_TRIGGERED' ELSE 'TP1_HIT' END")
    assert not outbox.claim_telegram_dispatches([101])
    assert all(record(i)["terminal_reason"]=="NO_LONGER_ACTIONABLE" for i in ids)
    assert reconcile()["remaining_missing"]==0


@pytest.mark.parametrize("table", ["trade_ideas","telegram_dispatches"])
def test_abort_one_does_not_commit_half_an_admission(table):
    execute(f"""CREATE TRIGGER abort_first BEFORE INSERT ON {table}
        WHEN NEW.opportunity_key LIKE '%BTC%' BEGIN SELECT RAISE(ABORT,'fault'); END""")
    diagnostics=[]
    ids=save_trade_ideas([idea(),idea(symbol="ETHUSDT")],diagnostics=diagnostics)
    assert len(ids)==1 and diagnostics[0]["decision"]=="ADMISSION_FAILED"
    with db.get_connection() as c:
        assert c.execute("SELECT count(*) FROM trade_ideas").fetchone()[0]==1
    assert record(ids[0])["status"]=="PENDING"


def test_restart_and_concurrent_manual_scheduled_reuse():
    with ThreadPoolExecutor(6) as pool:
        assert set(pool.map(lambda _:save(idea()),range(6)))=={1}
        db._INITIALIZED=False
        jobs=list(pool.map(lambda _:outbox.claim_telegram_dispatches([101]),range(6)))
    assert sum(map(len,jobs))==1
    summary=reconcile()
    assert summary["duplicate_preventions"]==5 and summary["duplicates"]==0
    assert summary["eligible_admissions"]==summary["obligations_created"]==1


def test_lease_recovery_fences_old_worker_and_does_not_replay_lost_ack():
    save(idea())
    start=datetime.now(UTC)
    old=outbox.claim_telegram_dispatches([101],now=start)[0]
    later=start+timedelta(seconds=301)
    new=outbox.claim_telegram_dispatches([101],now=later)[0]
    assert not outbox.begin_send(old,101,{101},now=later)
    assert outbox.begin_send(new,101,{101},now=later)
    assert not outbox.begin_send(new,101,{101},now=later)
    outbox.mark_telegram_recipient_success(1,101,token=old.token)
    assert record()["status"]=="ATTEMPTED"
    lost=later+timedelta(seconds=301)
    assert reconcile(now=lost)["stuck_claims"]==1
    assert not outbox.claim_telegram_dispatches([101],now=lost)
    assert record()["status"]=="UNKNOWN_PROVIDER_RESULT"
    assert reconcile(now=lost)["missing_acknowledgements"]==1
    assert not outbox.claim_telegram_dispatches([101],now=lost+timedelta(seconds=301))


@pytest.mark.parametrize("update,reason", [
    ("status='ENTRY_TRIGGERED'","NO_LONGER_ACTIONABLE"),
    ("entry_zone_low=120","INVALID_ENTRY_RANGE"),
    ("expires_at='2000-01-01'","EXPIRED"),
    ("lifecycle_status='invalidated'","NO_LONGER_ACTIONABLE"),
])
def test_change_after_claim(update,reason):
    save(idea())
    job=outbox.claim_telegram_dispatches([101])[0]
    execute("UPDATE trade_ideas SET "+update)
    assert not outbox.begin_send(job,101,{101})
    assert record()["terminal_reason"]==reason


def test_preference_rechecked_for_each_recipient(monkeypatch):
    save(idea())
    calls=iter([{101,202},{202},{202}])
    monkeypatch.setattr(alerts,"_crypto_subscribers",lambda:next(calls))
    bot=FakeBot()
    asyncio.run(alerts.dispatch_crypto_outbox(bot))
    assert [x[0] for x in bot.messages]==[202]
    assert record()["recipients"][0]["terminal_reason"]=="RECIPIENT_INELIGIBLE"
    assert record()["status"]=="PARTIAL_FINAL"


@pytest.mark.parametrize("exc,state",[(TimedOut(),"UNKNOWN_PROVIDER_RESULT"),
                                        (BadRequest("message too long"),"FAILED_PERMANENT"),
                                        (RetryAfter(600),"FAILED_RETRYABLE")])
def test_fake_provider(exc,state):
    save(idea())
    async def failing(**kwargs):
        raise exc
    now=datetime.now(UTC)
    asyncio.run(alerts.dispatch_crypto_outbox(SimpleNamespace(send_message=failing)))
    r=record()["recipients"][0]
    assert r["status"]==state
    assert r["first_claim_at"] and r["first_send_at"] and r["send_count"]==1
    assert not outbox.claim_telegram_dispatches([101],now=now+timedelta(seconds=599))
    if state=="FAILED_RETRYABLE":
        assert datetime.fromisoformat(r["next_attempt_at"])>=now+timedelta(seconds=599)
        execute("UPDATE trade_ideas SET status='TP1_HIT'")
        assert not outbox.claim_telegram_dispatches([101],now=now+timedelta(seconds=700))
        assert record()["terminal_reason"]=="NO_LONGER_ACTIONABLE"


def test_retry_budget_and_expiry():
    save(idea())
    now=datetime.now(UTC)
    for i in range(outbox.MAX_SENDS):
        job=outbox.claim_telegram_dispatches([101],now=now)[0]
        assert outbox.begin_send(job,101,{101},now=now)
        outbox.mark_telegram_recipient_failure(1,101,"temporary",token=job.token,now=now)
        assert not outbox.claim_telegram_dispatches([101],now=now)
        r=record()["recipients"][0]
        if r["next_attempt_at"]:
            now=datetime.fromisoformat(r["next_attempt_at"])
    assert r["terminal_reason"]=="RETRY_LIMIT" and r["last_retry_at"]
    save(idea(symbol="ETHUSDT"))
    job=outbox.claim_telegram_dispatches([101])[0]
    assert outbox.begin_send(job,101,{101})
    outbox.mark_telegram_recipient_failure(job.dispatch_id,101,"rate",retry_after_seconds=500,token=job.token)
    execute("UPDATE telegram_dispatches SET deadline='2000-01-01' WHERE id=2")
    assert reconcile()["expired_pending"]==1
    assert not outbox.claim_telegram_dispatches([101])
    assert record(2)["status"]=="EXPIRED"


def test_network_outside_transaction_lost_ack(monkeypatch):
    save(idea())
    async def accepted(**kwargs):
        execute("UPDATE trade_ideas SET reason='concurrent lifecycle writer'")
        return SimpleNamespace(message_id=1)
    def fail(*args,**kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(alerts,"mark_telegram_recipient_success",fail)
    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(alerts.dispatch_crypto_outbox(SimpleNamespace(send_message=accepted)))
    db._INITIALIZED=False
    assert not outbox.claim_telegram_dispatches([101],now=datetime.now(UTC)+timedelta(seconds=310))
    assert record()["status"]=="UNKNOWN_PROVIDER_RESULT"


def test_watermark_repair_legacy_pending_and_receipts():
    ids=save_trade_ideas([idea(symbol=f"TEST{i}USDT") for i in range(4)])
    outbox.claim_telegram_dispatches([101],limit=2)
    outbox.mark_telegram_recipient_success(1,101,telegram_message_id=7)
    execute("UPDATE telegram_dispatch_recipients SET claim_token=NULL,lease_until=NULL WHERE dispatch_id=2")
    execute("DELETE FROM telegram_dispatches WHERE trade_idea_id=4")
    execute("UPDATE telegram_dispatch_config SET rollout_max_id=NULL")
    db.init_db()
    assert reconcile(repair=True)["watermark"]==4
    fifth=save(idea(symbol="OTHERUSDT"))
    execute(f"DELETE FROM telegram_dispatches WHERE trade_idea_id={fifth}")
    assert reconcile()["missing"]==1
    assert reconcile(repair=True)["repaired"]==1
    assert reconcile(repair=True)["repaired"]==0
    assert record(fifth)["terminal_reason"]=="MISSING_OBLIGATION"
    assert [x.trade_idea_id for x in outbox.claim_telegram_dispatches([101])]==[ids[2]]
    assert record()["recipients"][0]["telegram_message_id"]==7
    assert record(2)["status"]=="UNKNOWN_PROVIDER_RESULT"
    assert record(4) is None
    save(idea(symbol="TEST3USDT"))
    assert record(4)["terminal_reason"]=="PRE_ROLLOUT"


def test_interrupted_schema_and_wal_lock_recovery():
    with db.get_connection() as c:
        assert c.execute("PRAGMA journal_mode").fetchone()[0]=="wal"
        c.execute("ALTER TABLE telegram_dispatch_recipients DROP COLUMN first_send_at")
        c.execute("BEGIN IMMEDIATE")
        db.ensure_delivery_schema(c)
        c.rollback()
        assert "first_send_at" not in {r[1] for r in c.execute("PRAGMA table_info(telegram_dispatch_recipients)")}
    db.init_db()
    with ThreadPoolExecutor(1) as pool:
        with db.get_connection() as writer:
            writer.execute("BEGIN IMMEDIATE")
            job=pool.submit(save,idea())
            time.sleep(.1)
            assert not job.done()
        assert job.result(timeout=3)==1
    db._INITIALIZED=False
    assert record()["status"]=="PENDING"
    with db.get_connection() as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0]=="ok"



def test_manual_and_scheduled_collide_then_expire(monkeypatch):
    from test_market_analysis_service import _client, _analysis
    from app.services.scanner import _persist_scan

    async def read(**kwargs):
        analysis=_analysis()
        analysis.trade_ideas=[idea()]
        return analysis
    monkeypatch.setattr("app.routes.markets.analyze_market_read_only",read)
    path="/api/analyze?exchange=hyperliquid&symbol=BTCUSDT&timeframe=4h"
    response=_client().get(path)
    assert response.status_code==200 and response.json()["trade_ideas"]
    candidate=idea()
    _persist_scan([candidate],[candidate])
    assert reconcile()["obligations_created"]==1 and reconcile()["duplicate_preventions"]==1
    execute("UPDATE trade_ideas SET expires_at='2000-01-01'")
    assert not _client().get(path).json()["trade_ideas"]
    assert not outbox.claim_telegram_dispatches([101])
    assert record()["terminal_reason"]=="EXPIRED"


def test_orphan_and_invalid_state_detection():
    save(idea())
    outbox.claim_telegram_dispatches([101])
    execute("UPDATE telegram_dispatch_recipients SET status='SENT'")
    execute("UPDATE telegram_dispatches SET status='SUCCEEDED',opportunity_key='mismatch'")
    summary=reconcile()
    assert summary["missing_acknowledgements"]==summary["orphaned"]==summary["invalid_states"]==1


def test_manual_rollback_is_not_a_public_trade(monkeypatch):
    from test_market_analysis_service import _client, _analysis
    async def read(**kwargs):
        analysis=_analysis()
        analysis.trade_ideas=[idea()]
        return analysis
    monkeypatch.setattr("app.routes.markets.analyze_market_read_only",read)
    execute("CREATE TRIGGER abort_delivery BEFORE INSERT ON telegram_dispatches BEGIN SELECT RAISE(ABORT,'fault'); END")
    response=_client().get("/api/analyze?exchange=hyperliquid&symbol=BTCUSDT&timeframe=4h")
    assert response.status_code==503 and reconcile()["eligible_admissions"]==0
