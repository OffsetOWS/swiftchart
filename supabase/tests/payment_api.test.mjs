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
    reviewer: null, note: null, beneficiary: null, ...overrides };
  return (await db.query(`select * from public.record_payment_decision(
    $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)`, Object.values(args))).rows[0];
}
before(async () => {
  await db.exec(`create role anon nologin; create role authenticated nologin;
    create role service_role nologin bypassrls; create schema auth;
    create table auth.users(id uuid primary key);
    create function auth.uid() returns uuid language sql as $$
      select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
    grant usage on schema public, auth to anon, authenticated, service_role;`);
  for (const file of ['profiles.sql', '20261130_paid_plans.sql', '20261130_payment_api.sql', '20261130_payment_review.sql']) {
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

test('Basic payment for active Pro goes to review without downgrading or consuming the intent', async () => transaction(async () => {
  await db.query(`update public.profiles set plan='pro',subscription_status='active',
    subscription_expires_at=now()+interval '10 days' where id=$1`, [alice]);
  const row = await settle();
  assert.equal(row.status, 'needs_review');
  assert.match(row.rejection_reason, /active Pro/);
  assert.equal(await scalar('select plan from public.profiles where id=$1', [alice]), 'pro');
  assert.equal(await scalar("select subscription_expires_at=now()+interval '10 days' from public.profiles where id=$1", [alice]), true);
  assert.equal(await scalar('select status from public.payment_intents limit 1'), 'open');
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
  const row = await settle({ reviewer: admin, note: 'Confirmed legacy payment manually', intent: null, beneficiary: bob });
  assert.equal(row.reviewed_by, admin);
  assert.equal(row.intent_id, null);
  assert.equal(row.user_id, bob);
  assert.equal(await scalar('select status from public.payment_intents limit 1'), 'open');
  await settle({ reviewer: admin, note: 'Retry', beneficiary: bob });
  assert.equal(await scalar("select subscription_expires_at=now()+interval '30 days' from public.profiles where id=$1", [bob]), true);
}));

test('manual approval without note rolls back', async () => transaction(async () => {
  await settle({ status: 'needs_review' });
  await assert.rejects(settle({ reviewer: admin, beneficiary: bob }), /requires a review note/);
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

test('manual approval credits the chosen payer after a third party claims an off-amount hash first', async () => transaction(async () => {
  const first = await settle({ submitter: bob, amount: '9.990300' });
  assert.equal(first.status, 'needs_review');
  await settle({ submitter: alice, status: 'pending' });
  await settle({ submitter: alice, status: 'pending' });
  assert.equal(await scalar('select count(*)::int from public.payment_claims where payment_id=$1', [first.id]), 2);
  const approved = await settle({ reviewer: admin, beneficiary: alice, note: 'Verified payer ownership and off-amount transfer' });
  assert.equal(approved.user_id, alice);
  assert.equal(approved.intent_id, null);
  assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [alice]), 'active');
  assert.equal(await scalar('select subscription_status from public.profiles where id=$1', [bob]), 'free');
  assert.equal(await scalar('select count(*)::int from public.payment_claims where user_id=$1', [admin]), 0);
}));

test('manual approval cannot silently use the first submitter as beneficiary', async () => transaction(async () => {
  await settle({ status: 'needs_review' });
  await assert.rejects(settle({ reviewer: admin, note: 'Checked transfer' }), /requires an explicit beneficiary/);
}));

test('manual approval rejects a beneficiary with no profile', async () => transaction(async () => {
  await settle({ status: 'needs_review' });
  await db.query('delete from public.profiles where id=$1', [bob]);
  await assert.rejects(settle({ reviewer: admin, beneficiary: bob, note: 'Checked transfer' }), /Beneficiary has no profile/);
}));

test('manual approval cannot reassign an already verified payment', async () => transaction(async () => {
  await settle();
  await assert.rejects(settle({ reviewer: admin, beneficiary: bob, note: 'Different beneficiary' }), /cannot be reassigned/);
}));

for (const status of ['pending', 'needs_review', 'rejected', 'verified']) {
  test(`claimants are retained once per user on ${status} resubmissions`, async () => transaction(async () => {
    const first = await settle({ status });
    const before = await db.query('select * from public.payment_claims where payment_id=$1', [first.id]);
    await settle({ submitter: bob, status: 'pending' });
    assert.deepEqual(await db.query('select * from public.payment_claims where payment_id=$1', [first.id]), before);
    await settle({ submitter: alice, status: 'pending' });
    assert.equal(await scalar('select count(*)::int from public.payment_claims where payment_id=$1', [first.id]), 2);
  }));
}

test('review context ranks nearby intent amounts and excludes windows beyond one hour', async () => transaction(async () => {
  const row = await settle({ status: 'needs_review', amount: '9.990349' });
  await settle({ submitter: alice, status: 'pending' });
  const { rows: [outside] } = await db.query(`insert into public.payment_intents
    (user_id,plan,quoted_amount,status,created_at,expires_at)
    values($1,'basic_monthly',9.990349,'cancelled',now()+interval '2 hours',now()+interval '3 hours') returning id`, [bob]);
  for (const amount of ['9.990348', '9.990350', '9.990351', '9.990352', '9.990353', '9.990354']) {
    await db.query(`insert into public.payment_intents(user_id,plan,quoted_amount,status)
      values($1,'basic_monthly',$2,'cancelled')`, [bob, amount]);
  }
  const context = await scalar('select public.payment_review_context($1::uuid[])', [[row.id]]);
  const details = context[row.id];
  assert.deepEqual(new Set(details.claimants.map(c => c.user_id)), new Set([alice, bob]));
  assert.ok(details.claimants.every(c => c.claimed_at));
  assert.equal(details.closest_intents.length, 5);
  assert.ok(details.closest_intents.every(i => i.id !== outside.id));
  assert.equal(details.closest_intents[0].amount_difference, 0.000001);
  assert.ok(details.closest_intents.some(i => i.owner === alice && Number(i.quoted_amount) === 9.990347));
  assert.ok(details.closest_intents.every(i => i.plan && i.created_at && i.expires_at));
}));

test('review context safely returns no intent candidates without on-chain evidence', async () => transaction(async () => {
  const row = await settle({ status: 'pending', time: null, amount: null });
  const context = await scalar('select public.payment_review_context($1::uuid[])', [[row.id]]);
  assert.deepEqual(context[row.id].closest_intents, []);
}));

test('authenticated users can read only their own claims and cannot create them', async () => transaction(async () => {
  const row = await settle({ status: 'pending' });
  await settle({ submitter: alice, status: 'pending' });
  await db.query("select set_config('request.jwt.claim.sub',$1,true)", [alice]);
  await db.exec('set local role authenticated');
  assert.deepEqual((await db.query('select user_id from public.payment_claims')).rows, [{ user_id: alice }]);
  await assert.rejects(db.query('insert into public.payment_claims(payment_id,user_id) values($1,$2)',
    [row.id, admin]), { code: '42501' });
}));

for (const role of ['anon', 'authenticated']) {
  test(`${role} cannot request admin review context`, async () => transaction(async () => {
    await db.exec(`set local role ${role}`);
    await assert.rejects(db.query('select public.payment_review_context(array[]::uuid[])'), { code: '42501' });
  }));
}

test('the obsolete settlement overload cannot bypass explicit beneficiary selection', async () => {
  assert.equal(await scalar("select to_regprocedure('public.record_payment_decision(uuid,text,text,text,text,numeric,bigint,timestamptz,uuid,text,uuid,text)')"), null);
});

test('Stage 2 migrations rerun without changing settled data or claims', async () => {
  await settle();
  const before = await db.query('select * from public.payments');
  const claimsBefore = await db.query('select * from public.payment_claims order by payment_id,user_id');
  await db.exec(await readFile(new URL('../20261130_payment_api.sql', import.meta.url), 'utf8'));
  await db.exec(await readFile(new URL('../20261130_payment_review.sql', import.meta.url), 'utf8'));
  assert.deepEqual(await db.query('select * from public.payments'), before);
  assert.deepEqual(await db.query('select * from public.payment_claims order by payment_id,user_id'), claimsBefore);
});
