import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { before, after, test } from 'node:test';

const { PGlite } = await import(process.argv[2] || '@electric-sql/pglite');
const db = new PGlite();
const alice = '00000000-0000-0000-0000-000000000001';
const bob = '00000000-0000-0000-0000-000000000002';
const admin = '00000000-0000-0000-0000-000000000003';
const hash = '0x' + 'a'.repeat(64);
const otherHash = '0x' + 'b'.repeat(64);
async function scalar(sql, params = []) { return Object.values((await db.query(sql, params)).rows[0])[0]; }
async function transaction(run) {
  await db.exec('begin');
  try { return await run(); } finally { await db.exec('rollback'); }
}
async function settle(overrides = {}) {
  const args = { submitter: bob, plan: 'basic_monthly', hash, status: 'verified', sender: null,
    amount: '9.990347', block: 100, time: await scalar('select now()::text'),
    intent: await scalar('select id from public.payment_intents limit 1'), reason: null,
    reviewer: null, note: null, ...overrides };
  return (await db.query(`select * from public.record_payment_decision(
    $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)`, Object.values(args))).rows[0];
}
before(async () => {
  await db.exec(`create role anon nologin; create role authenticated nologin;
    create role service_role nologin bypassrls; create schema auth;
    create table auth.users(id uuid primary key);
    create function auth.uid() returns uuid language sql as $$ select null::uuid $$;
    grant usage on schema public, auth to anon, authenticated, service_role;`);
  for (const file of ['profiles.sql', '20261130_paid_plans.sql', '20261130_payment_api.sql']) {
    await db.exec(await readFile(new URL('../' + file, import.meta.url), 'utf8'));
  }
  for (const [id, username] of [[alice, 'alice'], [bob, 'bob'], [admin, 'admin']]) {
    await db.query('insert into auth.users values ($1)', [id]);
    await db.query('insert into public.profiles(id,email,username) values ($1,$2,$2)', [id, username]);
  }
  await db.query(`insert into public.payment_intents(user_id,plan,quoted_amount,created_at)
    values ($1,'basic_monthly',9.990347,now() - interval '1 minute')`, [alice]);
});
after(async () => db.close());

test('settlement credits the intent owner, consumes the intent and grants exactly 30 days', async () => transaction(async () => {
  const row = await settle();
  assert.equal(row.user_id, alice);
  assert.equal(row.status, 'verified');
  assert.equal(await scalar('select status from public.payment_intents where id=$1', [row.intent_id]), 'paid');
  assert.equal(await scalar('select payment_id from public.payment_intents where id=$1', [row.intent_id]), row.id);
  assert.equal(await scalar('select plan from public.profiles where id=$1', [alice]), 'basic');
  assert.equal(await scalar("select subscription_expires_at = now() + interval '30 days' from public.profiles where id=$1", [alice]), true);
  assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [bob]), 'free');
}));

test('verified hash retries are idempotent, including when submitted by another user', async () => transaction(async () => {
  const first = await settle();
  const expiry = await scalar('select subscription_expires_at from public.profiles where id=$1', [alice]);
  const retry = await settle({ submitter: admin, status: 'pending' });
  assert.equal(first.id, retry.id);
  assert.equal(await scalar('select count(*)::int from public.payments'), 1);
  assert.deepEqual(await scalar('select subscription_expires_at from public.profiles where id=$1', [alice]), expiry);
}));

test('pending hash is reverified on its original row and reassigned to the intent owner', async () => transaction(async () => {
  const pending = await settle({ status: 'pending', intent: null, amount: null });
  const verified = await settle();
  assert.equal(pending.user_id, bob);
  assert.equal(verified.user_id, alice);
  assert.equal(verified.id, pending.id);
}));

for (const plan of ['basic', 'pro']) {
  test(`${plan} renewal extends the current active expiry`, async () => transaction(async () => {
    if (plan === 'pro') await db.exec("update public.payment_intents set plan='pro_monthly', quoted_amount=19.990347");
    await db.query(`update public.profiles set plan=$1, subscription_status='active',
      subscription_started_at=now()-interval '20 days', subscription_expires_at=now()+interval '10 days' where id=$2`, [plan, alice]);
    await settle({ plan: `${plan}_monthly`, amount: plan === 'pro' ? '19.990347' : '9.990347' });
    assert.equal(await scalar("select subscription_expires_at=now()+interval '40 days' from public.profiles where id=$1", [alice]), true);
    assert.equal(await scalar("select subscription_started_at=now()-interval '20 days' from public.profiles where id=$1", [alice]), true);
  }));
}

for (const [status, expiry] of [['expired', "now()-interval '1 day'"], ['active', 'null'], ['active', 'now()'], ['free', "now()+interval '10 days'"]]) {
  test(`fresh term for ${status} profile with expiry ${expiry}`, async () => transaction(async () => {
    await db.query(`update public.profiles set plan='basic',subscription_status=$1,subscription_expires_at=${expiry} where id=$2`, [status, alice]);
    await settle();
    assert.equal(await scalar("select subscription_expires_at=now()+interval '30 days' from public.profiles where id=$1", [alice]), true);
  }));
}

test('Basic to Pro upgrade starts a fresh 30 days', async () => transaction(async () => {
  await db.query(`update public.profiles set plan='basic',subscription_status='active',
    subscription_expires_at=now()+interval '20 days' where id=$1`, [alice]);
  await db.exec("update public.payment_intents set plan='pro_monthly',quoted_amount=19.990347");
  await settle({ amount: '19.990347' }); // Submitter's requested plan never controls the beneficiary tier.
  assert.equal(await scalar('select plan from public.profiles where id=$1', [alice]), 'pro');
  assert.equal(await scalar("select subscription_expires_at=now()+interval '30 days' from public.profiles where id=$1", [alice]), true);
}));

test('lower-tier purchase extends the active term at the purchased tier', async () => transaction(async () => {
  await db.query(`update public.profiles set plan='pro',subscription_status='active',
    subscription_expires_at=now()+interval '10 days' where id=$1`, [alice]);
  await settle();
  assert.equal(await scalar('select plan from public.profiles where id=$1', [alice]), 'basic');
  assert.equal(await scalar("select subscription_expires_at=now()+interval '40 days' from public.profiles where id=$1", [alice]), true);
}));

for (const [name, overrides] of [['underpaid', { amount: '9.990346' }], ['overpaid', { amount: '9.990348' }],
  ['missing intent', { intent: null }], ['mined too early', { time: '2000-01-01T00:00:00Z' }]]) {
  test(`${name} goes to review without activation`, async () => transaction(async () => {
    assert.equal((await settle(overrides)).status, 'needs_review');
    assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [alice]), 'free');
    assert.equal(await scalar('select status from public.payment_intents limit 1'), 'open');
  }));
}

test('swept expired intent accepts an on-time mined transfer', async () => transaction(async () => {
  await db.exec(`update public.payment_intents set created_at=now()-interval '40 minutes', expires_at=now()-interval '10 minutes';
    select public.sweep_expired_payment_intents()`);
  assert.equal((await settle({ time: await scalar("select (now()-interval '20 minutes')::text") })).status, 'verified');
}));

test('transfer after expiry goes to review', async () => transaction(async () => {
  await db.exec("update public.payment_intents set created_at=now()-interval '40 minutes',expires_at=now()-interval '10 minutes',status='expired'");
  assert.equal((await settle()).status, 'needs_review');
}));

test('historical amount reuse credits only the old on-time intent owner', async () => transaction(async () => {
  const old = await scalar('select id from public.payment_intents limit 1');
  await db.exec(`update public.payment_intents set created_at=now()-interval '25 hours',
    expires_at=now()-interval '24 hours 30 minutes',status='expired'`);
  await db.query(`select * from public.reserve_payment_intent($1,'basic_monthly',9.990347)`, [bob]);
  const row = await settle({ intent: old, time: await scalar("select (now()-interval '24 hours 45 minutes')::text") });
  assert.equal(row.user_id, alice);
  assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [bob]), 'free');
}));

test('ambiguous historical intent matches require review', async () => transaction(async () => {
  await db.exec("update public.payment_intents set status='expired'");
  await db.query(`insert into public.payment_intents(user_id,plan,quoted_amount,status,created_at)
    values($1,'basic_monthly',9.990347,'expired',now()-interval '1 minute')`, [bob]);
  assert.equal((await settle()).status, 'needs_review');
  assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [alice]), 'free');
}));

test('two different hashes cannot both consume one intent', async () => transaction(async () => {
  await settle();
  assert.equal((await settle({ hash: otherHash })).status, 'needs_review');
  assert.equal(await scalar("select subscription_expires_at=now()+interval '30 days' from public.profiles where id=$1", [alice]), true);
}));

test('missing beneficiary profile leaves intent unconsumed and needs review', async () => transaction(async () => {
  await db.query('delete from public.profiles where id=$1', [alice]);
  assert.equal((await settle()).status, 'needs_review');
  assert.equal(await scalar('select status from public.payment_intents limit 1'), 'open');
}));

test('activation failure rolls back verification, intent consumption and profile together', async () => transaction(async () => {
  const pending = await settle({ status: 'pending' });
  await db.exec(`create function public.fail_activation() returns trigger language plpgsql as $$
    begin raise exception 'simulated profile failure'; end $$;
    create trigger fail_activation before update on public.profiles for each row execute function public.fail_activation();
    savepoint before_activation;`);
  await assert.rejects(settle(), /simulated profile failure/);
  await db.exec('rollback to savepoint before_activation');
  assert.equal(await scalar('select status from public.payments where id=$1', [pending.id]), 'pending');
  assert.equal(await scalar('select status from public.payment_intents limit 1'), 'open');
  assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [alice]), 'free');
}));

for (const status of ['needs_review', 'rejected']) {
  test(`automatic submissions cannot reopen ${status} payments`, async () => transaction(async () => {
    await settle({ status });
    assert.equal((await settle()).status, status);
    assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [alice]), 'free');
  }));
}

test('manual approval is audited, intent-less and idempotent', async () => transaction(async () => {
  await settle({ status: 'needs_review' });
  const row = await settle({ reviewer: admin, note: 'Confirmed legacy payment manually', intent: null });
  assert.equal(row.reviewed_by, admin);
  assert.equal(row.intent_id, null);
  assert.equal(row.user_id, bob);
  assert.equal(await scalar('select status from public.payment_intents limit 1'), 'open');
  await settle({ reviewer: admin, note: 'Retry' });
  assert.equal(await scalar("select subscription_expires_at=now()+interval '30 days' from public.profiles where id=$1", [bob]), true);
}));

test('manual approval without note rolls back', async () => transaction(async () => {
  await settle({ status: 'needs_review' });
  await assert.rejects(settle({ reviewer: admin }), /requires a review note/);
}));

test('admin rejection records reason without activation', async () => transaction(async () => {
  await settle({ status: 'pending' });
  const row = await settle({ reviewer: admin, status: 'rejected', reason: 'Unrelated transfer' });
  assert.equal(row.rejection_reason, 'Unrelated transfer');
  assert.equal(row.reviewed_by, admin);
  assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [bob]), 'free');
}));

for (const role of ['anon', 'authenticated']) {
  test(`${role} cannot call settlement or rate-limit RPCs`, async () => transaction(async () => {
    await db.exec(`set local role ${role}; savepoint denied`);
    await assert.rejects(db.query(`select public.consume_payment_rate_limit('user:test', 1)`), { code: '42501' });
    await db.exec('rollback to savepoint denied');
    await assert.rejects(db.query(`select public.record_payment_decision($1,'basic_monthly',$2,'pending')`, [bob, hash]), { code: '42501' });
  }));
}

test('shared rate limit enforces separate user/IP buckets and resets expired windows', async () => transaction(async () => {
  for (const key of ['ip:127.0.0.1', `user:${alice}`]) {
    assert.equal(await scalar('select public.consume_payment_rate_limit($1,1)', [key]), true);
    assert.equal(await scalar('select public.consume_payment_rate_limit($1,1)', [key]), false);
  }
  await db.exec("update public.payment_rate_limits set window_start=now()-interval '2 minutes'");
  assert.equal(await scalar("select public.consume_payment_rate_limit('ip:127.0.0.1',1)"), true);
}));

test('Stage 2 migration reruns without changing settled data', async () => {
  await settle();
  const before = await db.query('select * from public.payments');
  await db.exec(await readFile(new URL('../20261130_payment_api.sql', import.meta.url), 'utf8'));
  assert.deepEqual(await db.query('select * from public.payments'), before);
});
