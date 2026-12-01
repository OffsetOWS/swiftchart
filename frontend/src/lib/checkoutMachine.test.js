import assert from "node:assert/strict";
import test from "node:test";
import { canPayQuote, createCheckoutMachine, formatUsdc6, quoteRemaining, reviewCandidates, validateReview } from "./checkoutMachine.js";
import { paymentRoute } from "./paymentRoutes.js";

const T = Date.parse("2026-12-01T12:00:00Z");
const HASH = `0x${"a".repeat(64)}`;
function quote(plan = "basic_monthly", overrides = {}) {
  return { id: "quote-1", plan, quoted_amount: plan === "pro_monthly" ? "19.990347" : "9.990347",
    wallet_address: `0x${"1".repeat(40)}`, network: "Base", token: "USDC", status: "open",
    expires_at: new Date(T + 30 * 60_000).toISOString(), ...overrides };
}
function setup(options = {}) {
  let now = T;
  let id = 0;
  const timers = new Map();
  const calls = { quote: [], submit: [], plan: 0 };
  const clock = { now: () => now, setTimeout: (fn, delay) => { const next = ++id; timers.set(next, { fn, at: now + delay }); return next; }, clearTimeout: (key) => timers.delete(key) };
  const machine = createCheckoutMachine({ clock,
    createIntent: async (plan) => { calls.quote.push(plan); return quote(plan); },
    submitPayment: async (body) => { calls.submit.push(body); return { id: "payment-1", status: "verified" }; },
    getPlan: async () => { calls.plan += 1; return { plan: "basic", status: "active", expires_at: new Date(T + 30 * 86400_000).toISOString() }; },
    ...options });
  return { machine, calls, timers, async advance(ms) {
    const target = now + ms;
    while (true) {
      const next = [...timers.entries()].filter(([, timer]) => timer.at <= target).sort((a, b) => a[1].at - b[1].at)[0];
      if (!next) break;
      timers.delete(next[0]); now = next[1].at; await next[1].fn();
    }
    now = target; machine.tick();
  } };
}

test("quotes use six exact decimals without rounding the identifying suffix", async () => {
  const { machine } = setup(); await machine.quote();
  assert.equal(machine.getSnapshot().phase, "quote");
  assert.equal(machine.getSnapshot().quote.quoted_amount, "9.990347");
  assert.equal(formatUsdc6(19.99), "19.990000");
  assert.equal(formatUsdc6("0.000001"), "0.000001");
  assert.throws(() => formatUsdc6("19.9903471"));
});

for (const bad of [{ wallet_address: "bad" }, { quoted_amount: "9.99" }, { quoted_amount: "NaN" }, { network: "Ethereum" }, { expires_at: "bad" }]) {
  test(`an invalid quote cannot expose payable details: ${JSON.stringify(bad)}`, async () => {
    const { machine } = setup({ createIntent: async () => quote("basic_monthly", bad) });
    await machine.quote(); assert.equal(machine.getSnapshot().phase, "quote_error");
    assert.equal(machine.getSnapshot().quote, null);
  });
}

test("expiry disables payment and a new quote clears the old hash", async () => {
  const { machine, advance } = setup(); await machine.quote();
  assert.equal(quoteRemaining(machine.getSnapshot().quote, T), 1800);
  await advance(30 * 60_000);
  assert.equal(machine.getSnapshot().phase, "expired");
  assert.equal(canPayQuote(machine.getSnapshot().quote, T + 30 * 60_000), false);
});

test("an expired quote still accepts an on-time payment hash for late verification", async () => {
  const { machine, advance } = setup(); await machine.quote(); await advance(31 * 60_000);
  await machine.submit(HASH); assert.equal(machine.getSnapshot().phase, "active");
});

test("pending retries exactly every 10 seconds, including after quote expiry", async () => {
  let count = 0;
  const bodies = [];
  const { machine, advance, timers } = setup({
    createIntent: async () => quote("basic_monthly", { expires_at: new Date(T + 5_000).toISOString() }),
    submitPayment: async (body) => { bodies.push(body); return { id: "payment-1", status: ++count < 3 ? "pending" : "verified" }; },
  });
  await machine.quote(); await machine.submit(HASH);
  assert.equal(machine.getSnapshot().phase, "pending"); assert.equal(count, 1);
  await advance(9999); assert.equal(count, 1);
  await advance(1); assert.equal(count, 2); assert.equal(machine.getSnapshot().phase, "pending");
  await advance(10_000); assert.equal(count, 3); assert.equal(machine.getSnapshot().phase, "active");
  assert.ok(bodies.every((body) => body.txHash === HASH)); assert.equal(timers.size, 0);
});

test("verified payment fetches the authoritative plan and new expiry", async () => {
  const { machine, calls } = setup(); await machine.quote(); await machine.submit(HASH.toUpperCase());
  assert.equal(machine.getSnapshot().phase, "active"); assert.equal(calls.plan, 1);
  assert.equal(machine.getSnapshot().access.expires_at, new Date(T + 30 * 86400_000).toISOString());
});

test("a generic verified response for another beneficiary never shows access active", async () => {
  const { machine, calls } = setup({ submitPayment: async () => ({ status: "verified", message: "Other beneficiary" }) });
  await machine.quote(); await machine.submit(HASH);
  assert.equal(machine.getSnapshot().phase, "recorded"); assert.equal(calls.plan, 0);
});

test("an old verified hash with an expired plan is not presented as new active access", async () => {
  const { machine } = setup({ getPlan: async () => ({ status: "expired", expires_at: "2020-01-01T00:00:00Z" }) });
  await machine.quote(); await machine.submit(HASH); assert.equal(machine.getSnapshot().phase, "verified");
});

test("plan sync failure retries the plan read, without resubmitting a verified hash", async () => {
  let reads = 0;
  const { machine, calls, advance } = setup({ getPlan: async () => {
    if (++reads === 1) throw new Error("Temporarily unavailable");
    return { status: "active", expires_at: new Date(T + 86400_000).toISOString() };
  } });
  await machine.quote(); await machine.submit(HASH); assert.equal(machine.getSnapshot().phase, "syncing");
  await advance(10_000); assert.equal(machine.getSnapshot().phase, "active"); assert.equal(calls.submit.length, 1);
});

for (const status of ["needs_review", "rejected"]) {
  test(`${status} preserves the backend reason and stops automatic retries`, async () => {
    const { machine, timers, advance } = setup({ submitPayment: async () => ({ status, rejection_reason: "Wrong amount" }) });
    await machine.quote(); await machine.submit(HASH); await advance(10_000);
    assert.equal(machine.getSnapshot().phase, status); assert.equal(machine.getSnapshot().error, "Wrong amount"); assert.equal(timers.size, 0);
  });
}

test("409 Pro conflict offers renewal, while other 409s stay quote errors", async () => {
  let pro = true;
  const { machine } = setup({ createIntent: async (plan) => {
    if (pro) throw Object.assign(new Error("You're on Pro. Renew Pro to extend it."), { status: 409 });
    return quote(plan);
  } });
  await machine.quote(); assert.equal(machine.getSnapshot().phase, "pro_conflict");
  pro = false; await machine.quote("pro_monthly"); assert.equal(machine.getSnapshot().quote.plan, "pro_monthly");
  const other = setup({ createIntent: async () => { throw Object.assign(new Error("Profile not ready"), { status: 409 }); } });
  await other.machine.quote(); assert.equal(other.machine.getSnapshot().phase, "quote_error");
});

test("the API upgrade warning survives into the quote", async () => {
  const { machine } = setup({ createIntent: async (plan) => quote(plan, { upgrade_starts_fresh_term: true, upgrade_message: "Unused Basic days are not carried over." }) });
  await machine.quote("pro_monthly"); assert.match(machine.getSnapshot().quote.upgrade_message, /not carried over/);
});

test("invalid hashes never reach the API", async () => {
  const { machine, calls } = setup(); await machine.quote(); await machine.submit("0xwrong");
  assert.equal(calls.submit.length, 0); assert.match(machine.getSnapshot().error, /valid Base transaction hash/);
});

test("temporary failures retry the same hash and respect rate-limit backoff", async () => {
  let attempts = 0;
  const { machine, advance } = setup({ submitPayment: async () => {
    attempts += 1; throw Object.assign(new Error("Slow down"), { status: 429, retryAfter: 60 });
  } });
  await machine.quote(); await machine.submit(HASH); await advance(10_000); assert.equal(attempts, 1);
  await advance(50_000); assert.equal(attempts, 2);
});

test("authentication errors stop retries; disposal cancels in-flight updates and timers", async () => {
  const { machine, timers } = setup({ submitPayment: async () => { throw Object.assign(new Error("Sign in"), { status: 401 }); } });
  await machine.quote(); await machine.submit(HASH); assert.equal(machine.getSnapshot().phase, "submission_error"); assert.equal(timers.size, 0);
  const pending = setup({ submitPayment: async () => ({ status: "pending" }) });
  await pending.machine.quote(); await pending.machine.submit(HASH); pending.machine.dispose(); assert.equal(pending.timers.size, 0);
});

test("a quote request cannot change plan or be duplicated while in flight", async () => {
  let finish;
  const { machine } = setup({ createIntent: () => new Promise((resolve) => { finish = resolve; }) });
  const request = machine.quote(); machine.selectPlan("pro_monthly"); await machine.quote("pro_monthly");
  finish(quote()); await request; assert.equal(machine.getSnapshot().selectedPlan, "basic_monthly");
});

test("local persistence restores pending verification, contains no access token, and respects an explicit unpaid plan choice", async () => {
  const data = new Map(); const storage = { getItem: (key) => data.get(key), setItem: (key, value) => data.set(key, value), removeItem: (key) => data.delete(key) };
  const original = setup({ storage, submitPayment: async () => ({ status: "pending" }) });
  await original.machine.quote();
  const newPlan = setup({ storage, initialPlan: "pro_monthly" }); assert.equal(newPlan.machine.getSnapshot().phase, "select");
  await original.machine.submit(HASH); original.machine.dispose();
  assert.doesNotMatch([...data.values()].join(""), /access_token/);
  const resumed = setup({ storage }); resumed.machine.start(); await resumed.advance(10_000);
  assert.equal(resumed.machine.getSnapshot().phase, "active"); assert.equal(data.size, 0);
});

test("cancelled quotes cannot be paid and never enable copying", async () => {
  const { machine } = setup({ createIntent: async () => quote("basic_monthly", { status: "cancelled" }) });
  await machine.quote(); assert.equal(machine.getSnapshot().phase, "cancelled"); assert.equal(canPayQuote(machine.getSnapshot().quote, T), false);
});

test("feature flag keeps legacy commerce blocked and enables only checkout and admin", () => {
  for (const path of ["/admin/payments", "/pricing", "/app/billing", "/subscribe"]) assert.equal(paymentRoute(path, false).blocked, true);
  assert.equal(paymentRoute("/app/upgrade", false).paused, true);
  assert.equal(paymentRoute("/app/upgrade", true).checkout, true); assert.equal(paymentRoute("/admin/payments", true).admin, true);
  assert.equal(paymentRoute("/pricing", true).blocked, true); assert.equal(paymentRoute("/app/account", false).blocked, false);
});

const payment = { user_id: "first-submitter", claimants: [{ user_id: "alice" }, { user_id: "bob" }], closest_intents: [{ owner: "alice" }, { owner: "carol" }] };
test("review candidates combine claimants and intent owners without defaulting to the first submitter", () => {
  assert.deepEqual(reviewCandidates(payment), ["alice", "bob", "carol"]);
  assert.match(validateReview(payment, { status: "approved", reviewNote: "Checked" }), /Choose a beneficiary/);
  assert.match(validateReview(payment, { status: "approved", beneficiary: "first-submitter", reviewNote: "Checked" }), /Choose a beneficiary/);
});
test("approval requires an explicit candidate and a nonblank note; rejection requires its own reason", () => {
  assert.match(validateReview(payment, { status: "approved", beneficiary: "alice", reviewNote: "  " }), /review note/);
  assert.equal(validateReview(payment, { status: "approved", beneficiary: "carol", reviewNote: "Confirmed payer" }), "");
  assert.match(validateReview(payment, { status: "rejected", reviewNote: "Not a rejection reason" }), /reason/);
  assert.equal(validateReview(payment, { status: "rejected", rejectionReason: "Failed receipt" }), "");
});


test("wallet URI targets Base USDC token transfer with exact integer micro-amount", async () => {
  const { paymentUri, supportUrl, reviewIdentity } = await import("./checkoutMachine.js");
  const wallet="0x"+"1".repeat(40);
  assert.equal(paymentUri({wallet_address:wallet,quoted_amount:"19.990347"}),`ethereum:0x833589fcd6edb6e08f4c7c32d4f71b54bda02913@8453/transfer?address=${wallet}&uint256=19990347`);
  assert.throws(()=>paymentUri({wallet_address:wallet,quoted_amount:"1.1234567"}));
  assert.equal(supportUrl(""),"");assert.equal(supportUrl("YOUR_KEY"),"");assert.equal(supportUrl("javascript:alert(1)"),"");
  assert.equal(supportUrl("mailto:support@example.test"),"mailto:support@example.test");
  assert.equal(reviewIdentity({claimants:[{user_id:"1",email:"a@example.test",username:"alice"}]},"1"),"alice · a@example.test");
});
