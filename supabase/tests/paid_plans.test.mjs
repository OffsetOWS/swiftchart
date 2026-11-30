// Run against in-memory PostgreSQL only. No Supabase credentials are used.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { after, before, describe, test } from 'node:test';

const { PGlite } = await import(process.argv[2] || '@electric-sql/pglite');
const db = new PGlite();
const migration = await readFile(new URL('../20261130_paid_plans.sql', import.meta.url), 'utf8');
const profiles = await readFile(new URL('../profiles.sql', import.meta.url), 'utf8');
const alice = '00000000-0000-0000-0000-000000000001';
const bob = '00000000-0000-0000-0000-000000000002';
const carol = '00000000-0000-0000-0000-000000000003';
const legacy = '00000000-0000-0000-0000-000000000004';
const newcomer = '00000000-0000-0000-0000-000000000005';
const hash = `0x${'a'.repeat(64)}`;
const otherHash = `0x${'b'.repeat(64)}`;

async function asRole(role, userId, run) {
  assert.ok(['postgres', 'authenticated', 'anon', 'service_role'].includes(role));
  await db.exec('begin');
  try {
    await db.exec(`set local role ${role}`);
    await db.query("select set_config('request.jwt.claim.sub', $1, true)", [userId || '']);
    return await run();
  } finally {
    await db.exec('rollback');
  }
}

async function scalar(sql, params = []) {
  const { rows } = await db.query(sql, params);
  return Object.values(rows[0])[0];
}

async function insertPayment(overrides = {}) {
  const row = {
    user_id: alice, plan: 'basic_monthly', expected_amount: '9.99',
    received_amount: null, transaction_hash: `0x${'c'.repeat(64)}`,
    status: 'pending', block_number: null, intent_id: null,
    block_timestamp: new Date().toISOString(), reviewed_by: null, review_note: null, ...overrides,
  };
  return db.query(`insert into public.payments
    (user_id, plan, expected_amount, received_amount, transaction_hash, status, block_number, intent_id,
      block_timestamp, reviewed_by, review_note)
    values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) returning *`, Object.values(row));
}

async function insertIntent(overrides = {}) {
  const row = {
    user_id: alice, plan: 'basic_monthly', quoted_amount: '9.990347',
    status: 'open', ...overrides,
  };
  return db.query(`insert into public.payment_intents
    (user_id, plan, quoted_amount, status) values ($1, $2, $3, $4) returning *`, Object.values(row));
}

describe('Stage 1 paid-plan migration', { concurrency: false }, () => {
  before(async () => {
    // Simulate Supabase Auth roles, auth.uid(), and permissive default grants.
    await db.exec(`
      create role anon nologin;
      create role authenticated nologin;
      create role service_role nologin bypassrls;
      create schema auth;
      create table auth.users (id uuid primary key);
      create function auth.uid() returns uuid language sql stable as $$
        select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid
      $$;
      grant usage on schema public, auth to anon, authenticated, service_role;
      alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
      alter default privileges in schema public grant all on functions to anon, authenticated, service_role;
    `);
    await db.exec(profiles);
    for (const [id, name, status] of [
      [alice, 'alice', 'free'], [bob, 'bob', 'active'],
      [carol, 'carol', 'active'], [legacy, 'legacy', 'legacy_paid'],
    ]) {
      await db.query('insert into auth.users values ($1)', [id]);
      await db.query(`insert into public.profiles
        (id, email, username, subscription_status) values ($1, $2, $3, $4)`,
      [id, `${name}@example.test`, name, status]);
    }
    await db.query('insert into auth.users values ($1)', [newcomer]);
    await db.query("update public.profiles set telegram_chat_id = '987654321' where id = $1", [alice]);
    await db.exec(migration);
    await db.query(`update public.profiles set plan = 'basic',
      subscription_started_at = now() - interval '31 days',
      subscription_expires_at = now() - interval '1 day' where id = any($1::uuid[])`, [[bob, carol]]);
    await insertPayment({ transaction_hash: hash });
    await insertPayment({ user_id: bob, transaction_hash: otherHash, status: 'needs_review' });
    await insertIntent({ quoted_amount: '9.990111' });
    await insertIntent({ user_id: bob, quoted_amount: '9.990222' });
    await db.query('insert into public.telegram_link_codes (user_id) values ($1)', [alice]);
  });

  after(async () => db.close());

  test('initial migration preserves existing profile data without granting a plan', async () => {
    const { rows: [profile] } = await db.query(`select email, username, subscription_status,
      telegram_chat_id, plan, subscription_started_at, subscription_expires_at
      from public.profiles where id = $1`, [alice]);
    assert.deepEqual(profile, {
      email: 'alice@example.test', username: 'alice', subscription_status: 'free',
      telegram_chat_id: '987654321', plan: null,
      subscription_started_at: null, subscription_expires_at: null,
    });
  });

  test('reruns without losing profiles, payments, codes, or legacy statuses', async () => {
    const before = await db.query(`select row_to_json(p) as profile from public.profiles p order by id`);
    const paymentsBefore = await db.query('select * from public.payments order by id');
    const intentsBefore = await db.query('select * from public.payment_intents order by id');
    const codesBefore = await db.query('select * from public.telegram_link_codes order by code');
    await db.exec(migration);
    assert.deepEqual(await db.query('select row_to_json(p) as profile from public.profiles p order by id'), before);
    assert.deepEqual(await db.query('select * from public.payments order by id'), paymentsBefore);
    assert.deepEqual(await db.query('select * from public.payment_intents order by id'), intentsBefore);
    assert.deepEqual(await db.query('select * from public.telegram_link_codes order by code'), codesBefore);
    assert.equal(await scalar('select subscription_status from public.profiles where id = $1', [legacy]), 'legacy_paid');
  });

  test('owners can read only their own payments through RLS', async () => {
    await asRole('authenticated', alice, async () => {
      const { rows } = await db.query('select user_id from public.payments');
      assert.deepEqual(rows, [{ user_id: alice }]);
    });
  });

  test('anonymous callers cannot read payments', async () => {
    await assert.rejects(asRole('anon', null, () => db.query('select * from public.payments')), { code: '42501' });
  });

  for (const [name, sql] of [
    ['insert', `insert into public.payments (user_id, plan, expected_amount, transaction_hash)
      values ('${alice}', 'basic_monthly', 9.99, '0x${'d'.repeat(64)}')`],
    ['update', "update public.payments set status = 'verified'"],
    ['delete', 'delete from public.payments'],
    ['truncate', 'truncate public.payments'],
  ]) {
    test(`authenticated users cannot ${name} payments`, async () => {
      await assert.rejects(asRole('authenticated', alice, () => db.exec(sql)), { code: '42501' });
    });
  }

  test('service role can create, review and delete payment rows', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [payment] } = await insertPayment({ plan: 'pro_monthly', expected_amount: '19.99', received_amount: '20.000001' });
      assert.equal(Number(payment.received_amount), 20.000001);
      await db.query(`update public.payments set status = 'verified', verified_at = now(),
        reviewed_by = $1, review_note = 'Manually confirmed overpaid legacy transfer' where id = $2`, [bob, payment.id]);
      assert.equal(await scalar('select status from public.payments where id = $1', [payment.id]), 'verified');
      assert.equal(await scalar('select count(*)::int from public.payments'), 3);
      await db.query('delete from public.payments where id = $1', [payment.id]);
    });
  });

  test('transaction hashes cannot be reused by a different user', async () => {
    await assert.rejects(asRole('service_role', null, () => insertPayment({ user_id: bob, transaction_hash: hash })), { code: '23505' });
  });

  for (const [name, overrides, code] of [
    ['uppercase hash', { transaction_hash: `0x${'A'.repeat(64)}` }, '23514'],
    ['malformed hash', { transaction_hash: '0x123' }, '23514'],
    ['lifetime plan', { plan: 'unsupported_plan' }, '23514'],
    ['free plan', { plan: 'free' }, '23514'],
    ['invalid payment status', { status: 'approved' }, '23514'],
    ['negative received amount', { received_amount: '-0.000001' }, '23514'],
    ['zero expected amount', { expected_amount: '0' }, '23514'],
    ['NaN expected amount', { expected_amount: 'NaN' }, '23514'],
    ['NaN received amount', { received_amount: 'NaN' }, '23514'],
    ['negative block number', { block_number: -1 }, '23514'],
    ['nonexistent user', { user_id: '00000000-0000-0000-0000-000000000099' }, '23503'],
  ]) {
    test(`rejects ${name}`, async () => {
      await assert.rejects(asRole('service_role', null, () => insertPayment(overrides)), { code });
    });
  }

  test('intent quotes are exact six-decimal amounts with a 30-minute default lifetime', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [intent] } = await insertIntent({ plan: 'pro_monthly', quoted_amount: '19.990347' });
      assert.equal(await scalar('select quoted_amount::text from public.payment_intents where id = $1', [intent.id]), '19.990347');
      assert.equal(await scalar(`select extract(epoch from (expires_at - created_at))::int
        from public.payment_intents where id = $1`, [intent.id]), 1800);
      assert.equal(intent.status, 'open');
    });
  });

  test('two open intents cannot share an amount even for different owners', async () => {
    await assert.rejects(asRole('service_role', null, async () => {
      await insertIntent();
      await insertIntent({ user_id: bob });
    }), { code: '23505' });
  });

  for (const status of ['paid', 'expired', 'cancelled']) {
    test(`${status} intents do not reserve an open quote amount`, async () => {
      await asRole('service_role', null, async () => {
        await insertIntent({ status });
        await insertIntent({ user_id: bob });
      });
    });
  }

  test('an elapsed intent still marked open reserves its amount until explicitly expired', async () => {
    await assert.rejects(asRole('service_role', null, async () => {
      const { rows: [intent] } = await insertIntent();
      await db.query(`update public.payment_intents set created_at = now() - interval '31 minutes',
        expires_at = now() - interval '1 minute' where id = $1`, [intent.id]);
      await insertIntent({ user_id: bob });
    }), { code: '23505' });
  });

  test('intent owners see only their own quotes', async () => {
    await asRole('authenticated', alice, async () => {
      assert.deepEqual((await db.query('select user_id from public.payment_intents')).rows, [{ user_id: alice }]);
    });
  });

  test('anonymous users cannot read intents', async () => {
    await assert.rejects(asRole('anon', null, () => db.exec('select * from public.payment_intents')), { code: '42501' });
  });

  for (const [action, sql] of [
    ['create', `insert into public.payment_intents (user_id, plan, quoted_amount) values ('${alice}', 'basic_monthly', 9.990347)`],
    ['update', "update public.payment_intents set status = 'paid'"],
    ['delete', 'delete from public.payment_intents'],
    ['truncate', 'truncate public.payment_intents cascade'],
  ]) {
    test(`authenticated users cannot ${action} intents`, async () => {
      await assert.rejects(asRole('authenticated', alice, () => db.exec(sql)), { code: '42501' });
    });
  }

  for (const [name, overrides] of [
    ['base price without a suffix', { quoted_amount: '9.99' }],
    ['amount outside the suffix range', { quoted_amount: '10.00' }],
    ['amount for the wrong plan', { plan: 'pro_monthly' }],
    ['NaN quote', { quoted_amount: 'NaN' }],
    ['invalid intent status', { status: 'verified' }],
  ]) {
    test(`intent rejects ${name}`, async () => {
      await assert.rejects(asRole('service_role', null, () => insertIntent(overrides)), { code: '23514' });
    });
  }

  test('a second user cannot claim the owner of an intent-linked hash or gain a plan', async () => {
    await asRole('service_role', null, async () => {
      const bobBefore = await db.query('select * from public.profiles where id = $1', [bob]);
      const { rows: [intent] } = await insertIntent();
      // Simulate a pending hash first posted by a different user. Stage 2 must
      // resolve the on-chain amount to the intent, then persist its owner.
      const { rows: [payment] } = await insertPayment({ user_id: bob, expected_amount: '9.990347' });
      await db.exec('savepoint attacker_claim');
      await assert.rejects(db.query(`update public.payments set intent_id = $1,
        received_amount = 9.990347, status = 'verified' where id = $2`, [intent.id, payment.id]), { code: '23514' });
      await db.exec('rollback to savepoint attacker_claim');
      assert.equal(await scalar('select status from public.payments where id = $1', [payment.id]), 'pending');
      assert.deepEqual(await db.query('select * from public.profiles where id = $1', [bob]), bobBefore);
      await db.query(`update public.payments set user_id = $1, intent_id = $2,
        received_amount = 9.990347, status = 'verified' where id = $3`, [alice, intent.id, payment.id]);
      assert.equal(await scalar('select user_id from public.payments where id = $1', [payment.id]), alice);
      assert.deepEqual(await db.query('select * from public.profiles where id = $1', [bob]), bobBefore);
      // This schema test does not perform activation; the Stage 2 API must test
      // that its atomic activation credits Alice exactly once, never Bob.
    });
  });

  test('a pending hash can be reverified on the same row', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [intent] } = await insertIntent();
      const { rows: [payment] } = await insertPayment({ intent_id: intent.id, expected_amount: '9.990347' });
      await db.query(`update public.payments set received_amount = 9.990347,
        status = 'verified', verified_at = now() where id = $1`, [payment.id]);
      assert.equal(await scalar('select id from public.payments where transaction_hash = $1', [payment.transaction_hash]), payment.id);
      assert.equal(await scalar('select status from public.payments where id = $1', [payment.id]), 'verified');
    });
  });

  for (const status of ['cancelled', 'paid']) {
    test(`verification rejects a ${status} intent`, async () => {
      await assert.rejects(asRole('service_role', null, async () => {
        const { rows: [intent] } = await insertIntent({ status });
        await insertPayment({ intent_id: intent.id, expected_amount: '9.990347', received_amount: '9.990347', status: 'verified' });
      }), { code: '23514' });
    });
  }

  for (const expiry of ["now() - interval '1 second'", "now() - interval '1 minute'"]) {
    test(`verification rejects a payment mined after intent expiry ${expiry}`, async () => {
      await assert.rejects(asRole('service_role', null, async () => {
        const { rows: [intent] } = await insertIntent();
        await db.query(`update public.payment_intents set created_at = now() - interval '31 minutes',
          expires_at = ${expiry} where id = $1`, [intent.id]);
        await insertPayment({ intent_id: intent.id, expected_amount: '9.990347', received_amount: '9.990347', status: 'verified' });
      }), { code: '23514' });
    });
  }

  for (const received of ['9.990346', '9.990348', null]) {
    test(`verification rejects nonmatching received amount ${received}`, async () => {
      await assert.rejects(asRole('service_role', null, async () => {
        const { rows: [intent] } = await insertIntent();
        await insertPayment({ intent_id: intent.id, expected_amount: '9.990347', received_amount: received, status: 'verified' });
      }), { code: '23514' });
    });
  }

  test('two different hashes cannot verify against the same intent', async () => {
    await assert.rejects(asRole('service_role', null, async () => {
      const { rows: [intent] } = await insertIntent();
      const payment = { intent_id: intent.id, expected_amount: '9.990347', received_amount: '9.990347', status: 'verified' };
      await insertPayment(payment);
      await insertPayment({ ...payment, transaction_hash: `0x${'d'.repeat(64)}` });
    }), { code: '23505' });
  });

  for (const [name, overrides] of [
    ['owner', { user_id: bob }], ['plan', { plan: 'pro_monthly' }],
    ['expected amount', { expected_amount: '9.99' }],
  ]) {
    test(`intent-linked payments reject a mismatched ${name} even while pending`, async () => {
      await assert.rejects(asRole('service_role', null, async () => {
        const { rows: [intent] } = await insertIntent();
        await insertPayment({ intent_id: intent.id, expected_amount: '9.990347', ...overrides });
      }), { code: '23514' });
    });
  }

  test('verification annotations can be updated after the intent is marked paid', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [intent] } = await insertIntent();
      const { rows: [payment] } = await insertPayment({ intent_id: intent.id, expected_amount: '9.990347', received_amount: '9.990347', status: 'verified' });
      await db.query(`update public.payment_intents set status = 'paid', paid_at = now(), payment_id = $1 where id = $2`, [payment.id, intent.id]);
      await db.query('update public.payments set reviewed_by = $1 where id = $2', [bob, payment.id]);
      assert.equal(await scalar('select reviewed_by from public.payments where id = $1', [payment.id]), bob);
    });
  });

  for (const status of ['open', 'expired']) {
    test(`on-time transfer verifies late against an ${status} intent`, async () => {
      await asRole('service_role', null, async () => {
        const { rows: [intent] } = await insertIntent({ status });
        await db.query(`update public.payment_intents set created_at = now() - interval '31 minutes',
          expires_at = now() - interval '1 minute' where id = $1`, [intent.id]);
        const blockTime = await scalar("select (now() - interval '2 minutes')::text");
        const { rows: [payment] } = await insertPayment({ intent_id: intent.id, expected_amount: '9.990347',
          received_amount: '9.990347', status: 'verified', block_timestamp: blockTime });
        assert.equal(payment.status, 'verified');
      });
    });
  }

  for (const boundary of ['created_at', 'expires_at']) {
    test(`block timestamp at ${boundary} is inside the inclusive payment window`, async () => {
      await asRole('service_role', null, async () => {
        const { rows: [intent] } = await insertIntent();
        const mined = await scalar(`select ${boundary}::text from public.payment_intents where id = $1`, [intent.id]);
        await insertPayment({ intent_id: intent.id, expected_amount: '9.990347', received_amount: '9.990347',
          status: 'verified', block_timestamp: mined });
      });
    });
  }

  for (const mined of [null, '-infinity', 'infinity', '2000-01-01T00:00:00Z']) {
    test(`intent verification rejects missing or out-of-window block timestamp ${mined}`, async () => {
      await assert.rejects(asRole('service_role', null, async () => {
        const { rows: [intent] } = await insertIntent();
        await insertPayment({ intent_id: intent.id, expected_amount: '9.990347', received_amount: '9.990347',
          status: 'verified', block_timestamp: mined });
      }), { code: '23514' });
    });
  }

  test('a historical on-time transfer cannot be attributed to a newer owner with a reused amount', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [old] } = await insertIntent({ status: 'expired' });
      await db.query(`update public.payment_intents set created_at = now() - interval '25 hours',
        expires_at = now() - interval '24 hours 30 minutes' where id = $1`, [old.id]);
      const { rows: [newer] } = await db.query(`select * from public.reserve_payment_intent($1, 'basic_monthly', 9.990347)`, [bob]);
      const onTime = await scalar("select (now() - interval '24 hours 45 minutes')::text");
      await db.exec('savepoint wrong_owner');
      await assert.rejects(insertPayment({ user_id: bob, intent_id: newer.id, expected_amount: '9.990347',
        received_amount: '9.990347', status: 'verified', block_timestamp: onTime }), { code: '23514' });
      await db.exec('rollback to savepoint wrong_owner');
      const { rows: [payment] } = await insertPayment({ intent_id: old.id, expected_amount: '9.990347',
        received_amount: '9.990347', status: 'verified', block_timestamp: onTime });
      assert.equal(payment.user_id, alice);
      // A transfer after the old window but before the newer quote cannot be
      // auto-verified for either owner; Stage 2 keeps it in needs_review.
      const late = await scalar("select (now() - interval '24 hours')::text");
      await db.exec('savepoint late_transfer');
      await assert.rejects(insertPayment({ user_id: bob, intent_id: newer.id, expected_amount: '9.990347',
        received_amount: '9.990347', status: 'verified', block_timestamp: late,
        transaction_hash: `0x${'d'.repeat(64)}` }), { code: '23514' });
      await db.exec('rollback to savepoint late_transfer');
      await insertPayment({ user_id: bob, status: 'needs_review', block_timestamp: late,
        transaction_hash: `0x${'d'.repeat(64)}` });
    });
  });

  for (const status of ['open', 'paid', 'expired', 'cancelled']) {
    test(`reservation RPC applies the 24-hour cooldown to ${status} history`, async () => {
      await assert.rejects(asRole('service_role', null, async () => {
        await insertIntent({ status });
        await db.query(`select * from public.reserve_payment_intent($1, 'basic_monthly', 9.990347)`, [bob]);
      }), error => error.code === '23505' && /24-hour cooldown/.test(error.message));
    });
  }

  test('reservation RPC rejects the exact 24-hour cutoff and permits older closed amounts', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [old] } = await insertIntent({ status: 'expired' });
      await db.query(`update public.payment_intents set created_at = now() - interval '24 hours',
        expires_at = now() - interval '23 hours 30 minutes' where id = $1`, [old.id]);
      await db.exec('savepoint cooldown');
      await assert.rejects(db.query(`select * from public.reserve_payment_intent($1, 'basic_monthly', 9.990347)`, [bob]), { code: '23505' });
      await db.exec('rollback to savepoint cooldown');
      await db.query("update public.payment_intents set created_at = created_at - interval '1 second' where id = $1", [old.id]);
      const { rows: [reserved] } = await db.query(`select * from public.reserve_payment_intent($1, 'basic_monthly', 9.990347)`, [bob]);
      assert.equal(reserved.user_id, bob);
    });
  });

  test('intent expiry sweep changes only elapsed open intents and is idempotent', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [elapsed] } = await insertIntent();
      await db.query(`update public.payment_intents set created_at = now() - interval '31 minutes',
        expires_at = now() - interval '1 minute' where id = $1`, [elapsed.id]);
      await insertIntent({ status: 'cancelled', quoted_amount: '9.990348' });
      assert.equal(await scalar('select public.sweep_expired_payment_intents()'), 1);
      assert.equal(await scalar('select public.sweep_expired_payment_intents()'), 0);
      assert.equal(await scalar('select status from public.payment_intents where id = $1', [elapsed.id]), 'expired');
      assert.equal(await scalar("select count(*)::int from public.payment_intents where status = 'open'"), 2);
    });
  });

  for (const role of ['anon', 'authenticated']) {
    for (const sql of ['select public.sweep_expired_payment_intents()',
      `select * from public.reserve_payment_intent('${alice}', 'basic_monthly', 9.990347)`]) {
      test(`${role} cannot call service-only RPC ${sql}`, async () => {
        await assert.rejects(asRole(role, alice, () => db.exec(sql)), { code: '42501' });
      });
    }
  }

  for (const [name, metadata] of [
    ['reviewer', { review_note: 'Manual legacy approval' }],
    ['review note', { reviewed_by: bob }],
    ['nonblank review note', { reviewed_by: bob, review_note: '  ' }],
  ]) {
    test(`manual override without ${name} is rejected`, async () => {
      await assert.rejects(asRole('service_role', null, () => insertPayment({ status: 'verified', ...metadata })), { code: '23514' });
    });
  }

  test('deleting an auth user cascades through mutually linked intents and payments', async () => {
    await asRole('postgres', null, async () => {
      const { rows: [intent] } = await insertIntent({ user_id: newcomer });
      const { rows: [payment] } = await insertPayment({ user_id: newcomer, intent_id: intent.id, expected_amount: '9.990347', received_amount: '9.990347', status: 'verified' });
      await db.query(`update public.payment_intents set status = 'paid', paid_at = now(), payment_id = $1 where id = $2`, [payment.id, intent.id]);
      await db.query('delete from auth.users where id = $1', [newcomer]);
      assert.equal(await scalar('select count(*)::int from public.payment_intents where id = $1', [intent.id]), 0);
      assert.equal(await scalar('select count(*)::int from public.payments where id = $1', [payment.id]), 0);
    });
  });

  test('link codes are random, unique, expire after 15 minutes and can be consumed only once', async () => {
    await asRole('service_role', null, async () => {
      const { rows: [first] } = await db.query(`insert into public.telegram_link_codes (user_id)
        values ($1) returning code, extract(epoch from (expires_at - now()))::int as ttl`, [alice]);
      const { rows: [second] } = await db.query('insert into public.telegram_link_codes (user_id) values ($1) returning code', [alice]);
      assert.match(first.code, /^[0-9a-f]{32}$/);
      assert.notEqual(first.code, second.code);
      assert.equal(first.ttl, 900);
      const consume = () => db.query(`update public.telegram_link_codes set used_at = now()
        where code = $1 and used_at is null and expires_at > now() returning user_id`, [first.code]);
      assert.deepEqual((await consume()).rows, [{ user_id: alice }]);
      assert.deepEqual((await consume()).rows, []);
      await db.query("update public.telegram_link_codes set expires_at = now() - interval '1 second' where code = $1", [second.code]);
      assert.deepEqual((await db.query(`update public.telegram_link_codes set used_at = now()
        where code = $1 and used_at is null and expires_at > now() returning user_id`, [second.code])).rows, []);
    });
  });

  for (const role of ['anon', 'authenticated']) {
    for (const [action, sql] of [
      ['read', 'select * from public.telegram_link_codes'],
      ['create', `insert into public.telegram_link_codes (user_id) values ('${alice}')`],
      ['consume', 'update public.telegram_link_codes set used_at = now()'],
    ]) {
      test(`${role} cannot ${action} link codes`, async () => {
        await assert.rejects(asRole(role, alice, () => db.exec(sql)), { code: '42501' });
      });
    }
  }

  for (const [field, value] of [
    ['plan', "'pro'"], ['subscription_status', "'active'"],
    ['subscription_started_at', 'now()'], ['subscription_expires_at', "now() + interval '30 days'"],
    ['telegram_chat_id', "'12345678'"],
  ]) {
    test(`owner cannot self-assign ${field}`, async () => {
      await assert.rejects(asRole('authenticated', alice, () => db.query(
        `update public.profiles set ${field} = ${value} where id = $1`, [alice])), { code: '42501' });
    });
    test(`new owner cannot insert protected ${field}`, async () => {
      await assert.rejects(asRole('authenticated', newcomer, () => db.query(
        `insert into public.profiles (id, email, username, ${field}) values ($1, 'new@example.test', 'new', ${value})`, [newcomer])), { code: '42501' });
    });
  }

  test('normal signup and profile editing still work', async () => {
    await asRole('authenticated', newcomer, async () => {
      await db.query(`insert into public.profiles (id, email, username) values ($1, 'new@example.test', 'new')`, [newcomer]);
      await db.query(`update public.profiles set username = 'renamed', avatar_url = 'avatar', last_login = now() where id = $1`, [newcomer]);
      assert.equal(await scalar('select username from public.profiles where id = $1', [newcomer]), 'renamed');
    });
  });

  test('service role can activate subscriptions and link Telegram', async () => {
    await asRole('service_role', null, async () => {
      await db.query(`update public.profiles set plan = 'pro', subscription_status = 'active',
        subscription_started_at = now(), subscription_expires_at = now() + interval '30 days',
        telegram_chat_id = '12345678' where id = $1`, [alice]);
      assert.equal(await scalar('select plan from public.profiles where id = $1', [alice]), 'pro');
    });
  });

  test('profile plan and status constraints reject unsupported values', async () => {
    await assert.rejects(asRole('service_role', null, () => db.query("update public.profiles set plan = 'lifetime' where id = $1", [alice])), { code: '23514' });
    await assert.rejects(asRole('service_role', null, () => db.query("update public.profiles set subscription_status = 'paid' where id = $1", [alice])), { code: '23514' });
  });

  test('refresh expires only the caller and retains their plan and dates', async () => {
    await asRole('authenticated', bob, async () => {
      await db.exec('select public.refresh_my_subscription_status()');
      assert.equal(await scalar('select subscription_status from public.profiles where id = $1', [bob]), 'expired');
      assert.equal(await scalar('select plan from public.profiles where id = $1', [bob]), 'basic');
      await db.exec('set local role postgres');
      assert.equal(await scalar('select subscription_status from public.profiles where id = $1', [carol]), 'active');
    });
  });

  test('refresh leaves future, null and exact-boundary expiries unchanged', async () => {
    for (const expiry of ["now() + interval '1 second'", 'null', 'now()']) {
      await asRole('postgres', bob, async () => {
        await db.query(`update public.profiles set subscription_expires_at = ${expiry} where id = $1`, [bob]);
        await db.exec('set local role authenticated');
        await db.exec('select public.refresh_my_subscription_status()');
        assert.equal(await scalar('select subscription_status from public.profiles where id = $1', [bob]), 'active');
      });
    }
  });

  test('service sweep expires all overdue active rows and is idempotent', async () => {
    await asRole('service_role', null, async () => {
      assert.equal(await scalar('select public.sweep_expired_subscriptions()'), 2);
      assert.equal(await scalar('select public.sweep_expired_subscriptions()'), 0);
      assert.equal(await scalar("select count(*)::int from public.profiles where subscription_status = 'expired'"), 2);
      assert.equal(await scalar('select subscription_status from public.profiles where id = $1', [alice]), 'free');
    });
  });

  test('authenticated and anonymous users cannot call the service sweep', async () => {
    for (const role of ['anon', 'authenticated']) {
      await assert.rejects(asRole(role, alice, () => db.exec('select public.sweep_expired_subscriptions()')), { code: '42501' });
    }
  });

  test('anonymous users cannot call the self refresh', async () => {
    await assert.rejects(asRole('anon', null, () => db.exec('select public.refresh_my_subscription_status()')), { code: '42501' });
  });
});
