// Browser QA uses local development auth and mocked HTTP only. No live funds.
import assert from "node:assert/strict";
import { mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const { chromium } = await import(process.argv[2] || "playwright");
const output = resolve(process.argv[3] || "../docs/screenshots/payments");
const enabledUrl = process.argv[4] || "http://127.0.0.1:5188";
const disabledUrl = process.argv[5] || "http://127.0.0.1:5189";
async function waitForPreview(url) {
  for (let attempt = 0; attempt < 30; attempt += 1) {
    try { const response = await fetch(url, { signal: AbortSignal.timeout(2000) }); if (response.ok) return; } catch { /* Wait for the owned local server. */ }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`Preview did not become ready: ${url}`);
}
await Promise.all([waitForPreview(enabledUrl), waitForPreview(disabledUrl)]);
const browser = await chromium.launch({ headless: true,
  executablePath: process.env.PLAYWRIGHT_CHROME_EXECUTABLE || (process.platform === "darwin" ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" : undefined) });
await mkdir(output, { recursive: true });
const USER = "00000000-0000-4000-8000-000000000001";
const OTHER = "00000000-0000-4000-8000-000000000002";
const WALLET = "0xF5b655697DE8E1f053ABD64d303A94DfF7074175";
const HASH = `0x${"a".repeat(64)}`;
const results = [];

async function scenario(width, name, run, { disabled = false, plan = "basic", mode = "verified" } = {}) {
  const context = await browser.newContext({ viewport: { width, height: width < 600 ? 844 : 1000 },
    deviceScaleFactor: 1, timezoneId: "Africa/Lagos", locale: "en-GB", reducedMotion: "reduce" });
  context.setDefaultTimeout(15000);
  const page = await context.newPage();
  console.log("checking", width, name);
  await page.clock.install();
  const state = { plan, mode, quotes: 0, submissions: 0, paid: false, reviewCalls: [], paymentCalls: 0, linked: false, linkCalls: 0, unlinkCalls: 0, paymentWrites: 0, planCalls: 0 };
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.addInitScript(() => sessionStorage.setItem("swiftchart.appSplashSeen.v1", "true"));
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.route("**/api/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const body = request.postDataJSON();
    let now;
    try { now = await page.evaluate(() => Date.now()); }
    catch { await route.abort().catch(() => {}); return; }
    const at = (offset) => new Date(now + offset).toISOString();
    const json = (value, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(value) });
    if (path.startsWith("/api/payments") || path === "/api/me/plan") state.paymentCalls += 1;
    if (path === '/api/me/plan') state.planCalls += 1;
    if (path.startsWith('/api/payments') && request.method() !== 'GET') state.paymentWrites += 1;
    if (path === "/api/payments/intents") {
      state.quotes += 1;
      if (state.mode === "pro_conflict" && body.plan === "basic_monthly") return json({ detail: "You're on Pro. Renew Pro to extend it." }, 409);
      return json({ id: `quote-${state.quotes}`, user_id: USER, plan: body.plan, status: state.mode === "cancelled" && state.quotes === 1 ? "cancelled" : "open",
        quoted_amount: body.plan === "pro_monthly" ? "19.990347" : "9.990347", wallet_address: WALLET,
        network: "Base", token: "USDC", created_at: at(0), expires_at: at(state.mode === "expired" && state.quotes === 1 ? 2000 : 30 * 60_000),
        upgrade_starts_fresh_term: state.plan === "basic" && body.plan === "pro_monthly",
        upgrade_message: state.plan === "basic" && body.plan === "pro_monthly" ? "Upgrading to Pro starts a fresh 30-day Pro term. Unused Basic days are not carried over." : null }, 201);
    }
    if (path === "/api/payments/submissions") {
      state.submissions += 1;
      assert.equal(body.transaction_hash, HASH);
      assert.ok(request.headers().authorization);
      if (state.mode === "verifying") await new Promise((resolve) => setTimeout(resolve, 1000));
      if (state.mode === "rpc_outage" && state.submissions === 1) return json({ detail: "Base RPC unavailable. Retry this hash shortly." }, 503);
      if (state.mode === "session_expired" && state.submissions === 1) return json({ detail: "Your session has expired. Sign in again." }, 401);
      if (state.mode === "pending" && state.submissions === 1) return json({ id: "payment-1", user_id: USER, status: "pending", rejection_reason: "Waiting for Base confirmations." });
      if (["needs_review", "rejected"].includes(state.mode)) return json({ id: "payment-1", user_id: USER, status: state.mode,
        rejection_reason: state.mode === "rejected" ? "Transaction failed on Base." : "Received 9.990300 USDC. No exact intent matched." });
      if (state.mode === "other_owner") return json({ status: "verified", transaction_hash: HASH, message: "Recorded for its beneficiary." });
      state.paid = true; state.plan = body.plan === "pro_monthly" ? "pro" : "basic";
      return json({ id: "payment-1", user_id: USER, status: "verified", transaction_hash: HASH, plan: body.plan });
    }
    if (path === "/api/me/plan") return json({ plan: state.plan, status: "active", days_left: state.paid ? 30 : 14,
      expires_at: at((state.paid ? 30 : 14) * 86400_000), telegram_linked: state.linked });
    if (path === "/api/me/telegram/link") {
      state.linkCalls += 1;
      return json({url:"https://t.me/ConfiguredSwiftBot?start=link_"+"a".repeat(32),expires_at:at(15*60_000)});
    }
    if (path === "/api/me/telegram" && request.method() === "DELETE") {state.linked=false;state.unlinkCalls+=1;return json({telegram_linked:false});}
    if (path === "/api/payments/admin/access") return json({ is_admin: state.mode !== "forbidden" });
    if (path === "/api/payments/admin/submissions") return json([{ id: "payment-review", user_id: OTHER, transaction_hash: HASH,
      plan: "basic_monthly", expected_amount: "9.990347", received_amount: "9.990300", status: "needs_review",
      sender_wallet: "0x2222222222222222222222222222222222222222", submitted_at: at(-15 * 60_000), block_timestamp: at(-16 * 60_000),
      rejection_reason: "No exact quote matched this transfer.", claimants: [{ user_id: OTHER, username:"third-party",email:"claimant@example.test", claimed_at: at(-15 * 60_000) }, { user_id: USER, username:"payer",email:"payer@example.test", claimed_at: at(-10 * 60_000) }],
      closest_intents: [{ id: "nearby-1", owner: USER, owner_username:"payer",owner_email:"payer@example.test", plan: "basic_monthly", quoted_amount: "9.990347", status: "expired", created_at: at(-45 * 60_000), expires_at: at(-15 * 60_000) }] }]);
    if (/\/api\/payments\/admin\/submissions\/.+\/review/.test(path)) {
      state.reviewCalls.push(body);
      if (state.mode === "admin_needs_review") return json({ id: "payment-review", transaction_hash: HASH, plan: "basic_monthly",
        status: "needs_review", rejection_reason: "Beneficiary has active Pro. Basic payment requires review; the Pro plan was not changed." });
      return json({ id: "payment-review", transaction_hash: HASH, status: body.status === "rejected" ? "rejected" : "verified", user_id: body.beneficiary || OTHER, plan: "basic_monthly" });
    }
    if (path === "/api/payments/submissions/me") return json([]);
    if (path === "/api/top-ideas") return json({ ideas: [], pending_setups: [] });
    if (path === "/api/active-crypto-trades") return json({ trades: [] });
    if (path.startsWith("/api/paper-trades")) return json([]);
    if (path === "/api/forex/pairs") return json({ pairs: [] });
    if (path === "/api/forex/signals") return json({ signals: [] });
    return json({ signals: [], pairs: [], opportunities: [], currencies: [] });
  });
  const base = disabled ? disabledUrl : enabledUrl;
  const shot = async (step) => {
    // The account shell has its own splash timer; advance it before capture.
    if (step.startsWith("account")) await page.clock.fastForward(2500);
    // Compact account rows may not use the mono face until details open.
    // Request both assets explicitly so readiness checks do not depend on copy.
    await page.evaluate(async () => {
      await Promise.all([
        document.fonts.load('400 14px "SwiftChart Payment Sans"'),
        document.fonts.load('400 14px "SwiftChart Payment Mono"'),
      ]);
      await document.fonts.ready;
    });
    assert.equal(await page.evaluate(() => document.fonts.check('400 14px "SwiftChart Payment Sans"')),true);
    assert.equal(await page.evaluate(() => document.fonts.check('400 14px "SwiftChart Payment Mono"')),true);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `Horizontal overflow: ${name}/${width}/${step}`);
    await page.screenshot({ path: resolve(output, `${width < 600 ? "mobile" : "desktop"}-${step}.png`), fullPage: true, animations: "disabled" });
  };
  try {
    await run({ page, state, base, shot });
    assert.deepEqual(errors, [], `Browser errors in ${name}`);
    results.push({ name, width, passed: true });
  } finally { await context.close(); }
}

try {
  for (const width of [1440, 390]) {
    await scenario(width, "checkout steps and clipboard", async ({ page, state, base, shot }) => {
      await page.goto(base + "/app/upgrade");
      await page.getByRole("heading", { name: "Choose your plan" }).waitFor();
      assert.equal(await page.getByRole("radio").count(),0);
      assert.equal(await page.getByRole("list",{name:"Checkout progress"}).count(),0);
      assert.equal(state.quotes,0);
      await page.getByRole("button",{name:"Get Basic",exact:true}).waitFor();
      await shot("plans");
      await page.getByRole("button", { name: "Get Pro", exact: true }).click();
      await page.getByText("19.990347", { exact: true }).waitFor();
      await page.getByText(/Unused Basic days are not carried over/).waitFor();
      if (width < 600) assert.equal(await page.getByRole("link", {name:"Open in wallet"}).getAttribute("href"), `ethereum:0x833589fcd6edb6e08f4c7c32d4f71b54bda02913@8453/transfer?address=${WALLET}&uint256=19990347`);
      await shot("quote");
      await page.getByRole("button", { name: "Copy exact amount" }).click();
      assert.equal(await page.evaluate(() => navigator.clipboard.readText()), "19.990347");
      await page.getByRole("button", { name: "Copy wallet address" }).click();
      assert.equal(await page.evaluate(() => navigator.clipboard.readText()), WALLET);
      await page.getByLabel("Already sent it? Verify your transaction.").fill(HASH);
      await page.getByRole("button", { name: "Verify payment", exact: true }).click();
      await page.getByRole("heading", { name: "Waiting for confirmations" }).waitFor();
      assert.equal(state.submissions, 1);
      assert.equal(await page.getByRole("button", { name: "Copy wallet address" }).count(), 0);
      await shot("pending");
      await page.clock.fastForward(9999); assert.equal(state.submissions, 1);
      await page.clock.fastForward(1);
      await page.getByRole("heading", { name: "Your access is active." }).waitFor();
      assert.equal(state.submissions, 2);
      await shot("active");
    }, { mode: "pending" });

    await scenario(width, "expiry and new quote", async ({ page, base, shot }) => {
      await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Basic", exact: true }).click();
      await page.getByText("9.990347", { exact: true }).waitFor(); await page.clock.fastForward(3000);
      await page.getByRole("button", { name: "Get a new quote" }).waitFor();
      assert.ok(await page.getByRole("button", { name: "Copy exact amount" }).isDisabled());
      await shot("expired");
      await page.getByRole("button", { name: "Get a new quote" }).click();
      await page.getByRole("button", { name: "Copy wallet address" }).waitFor();
    }, { mode: "expired" });

    for (const mode of ["needs_review", "rejected", "other_owner"]) {
      await scenario(width, mode, async ({ page, base, shot }) => {
        await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Basic", exact: true }).click();
        await page.getByLabel("Already sent it? Verify your transaction.").fill(HASH);
        await page.getByRole("button", { name: "Verify payment", exact: true }).click();
        await page.getByRole("heading", { name: mode === "needs_review" ? "Payment needs review" : mode === "rejected" ? "Payment rejected" : "Transaction recorded" }).waitFor();
        assert.equal(await page.getByRole("link", {name:"Contact support"}).count(),0);
      await shot(mode);
      }, { mode });
    }

    await scenario(width, "Pro 409 renewal", async ({ page, base, shot }) => {
      await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Basic", exact: true }).click();
      await page.getByRole("button", { name: "Renew Pro", exact: true }).waitFor(); await shot("pro-conflict");
      await page.getByRole("button", { name: "Renew Pro", exact: true }).click();
      await page.getByText("19.990347", { exact: true }).waitFor();
    }, { mode: "pro_conflict", plan: "pro" });

    await scenario(width, "admin evidence and explicit approval", async ({ page, state, base, shot }) => {
      await page.goto(base + "/admin/payments"); await page.getByRole("heading", { name: "Claimants" }).waitFor();
      assert.equal(await page.getByLabel("Beneficiary for approval").inputValue(), "");
      await page.getByRole("option", {name:"Select who gets access", exact:true}).count();
      assert.ok(await page.getByRole("button", {name:"Approve payment",exact:true}).isDisabled());
      assert.equal(state.reviewCalls.length,0);
      await page.getByLabel("Beneficiary for approval").selectOption(USER);
      assert.ok(await page.getByRole("button", {name:"Approve payment",exact:true}).isDisabled());
      assert.equal(state.reviewCalls.length,0);
      await page.getByLabel(/Review note/).fill("Confirmed the payer against their wallet and nearby quote.");
      assert.equal(await page.getByRole("alert").count(), 0);
      await shot("admin");
      await page.getByRole("button", { name: "Approve payment", exact: true }).click();
      await page.getByText("Payment approved for the selected beneficiary.").waitFor();
      assert.equal(state.reviewCalls[0].beneficiary, USER);
      assert.ok(state.reviewCalls[0].review_note);
    });

    await scenario(width, "account Telegram linking and unlinking", async ({ page, state, base, shot }) => {
      await page.goto(base + "/app/account");
      await page.getByRole("button", { name: "Manage plan", exact: true }).waitFor();
      assert.equal(await page.getByRole("button", { name: "Manage plan", exact: true }).getAttribute("aria-expanded"), "false");
      assert.equal(await page.getByText("Days left", {exact:true}).count(),0);
      assert.equal(await page.getByRole("button", { name: "Renew Basic" }).count(),0);
      assert.equal(await page.getByRole("button", {name:"Unlink Telegram"}).count(),0);
      await shot("account-compact");
      await page.getByRole("button", {name:"Manage plan",exact:true}).click();
      await page.getByRole("button", { name: "Renew Basic" }).waitFor();
      await page.getByRole("button", {name:"Manage Telegram",exact:true}).click();
      await page.getByRole("button", { name: "Connect Telegram" }).waitFor();
      assert.ok(await page.getByRole("button", {name:"Connect Telegram"}).isEnabled());
      await shot("account");
      await page.getByRole("button", {name:"Connect Telegram"}).click();
      await page.getByRole("link", {name:"Open Telegram to finish linking"}).waitFor();
      assert.equal(state.linkCalls,1);
      assert.equal(await page.getByRole("link", {name:"Open Telegram to finish linking"}).getAttribute("href"), "https://t.me/ConfiguredSwiftBot?start=link_"+"a".repeat(32));
      await shot("account-telegram-link");
      state.linked=true;
      await page.getByRole("button", {name:"Refresh connection"}).click();
      await page.getByRole("button", {name:"Unlink Telegram"}).waitFor();
      const unlinkBox=await page.getByRole("button", {name:"Unlink Telegram"}).boundingBox();
      const refreshBox=await page.getByRole("button", {name:"Refresh connection"}).boundingBox();
      assert.equal(unlinkBox.y,refreshBox.y);assert.equal(unlinkBox.height,refreshBox.height);
      assert.equal(unlinkBox.width,refreshBox.width);
      assert.equal(await page.locator(".graphite-nav button.active").evaluate(el=>getComputedStyle(el).color),"rgb(255, 255, 255)");
      await shot("account-telegram-connected");
      await page.getByRole("button", {name:"Unlink Telegram"}).click();
      await page.getByRole("button", {name:"Connect Telegram"}).waitFor();
      assert.equal(state.unlinkCalls,1);
      await shot("account-telegram-unlinked");
    });

    for (const mode of ["verifying", "rpc_outage"]) {
      await scenario(width, mode, async ({ page, base, shot }) => {
        await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Basic", exact: true }).click();
        await page.getByLabel("Already sent it? Verify your transaction.").fill(HASH);
        await page.getByRole("button", { name: "Verify payment", exact: true }).click();
        await page.getByRole("heading", { name: mode === "verifying" ? "Verifying your payment" : "Waiting for confirmations" }).waitFor();
        await shot(mode);
        if (mode === "rpc_outage") await page.clock.fastForward(10_000);
        await page.getByRole("heading", { name: "Your access is active." }).waitFor();
      }, { mode });
    }

    await scenario(width, "resume pending after reload", async ({ page, state, base }) => {
      await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Pro", exact: true }).click();
      await page.getByLabel("Already sent it? Verify your transaction.").fill(HASH);
      await page.getByRole("button", { name: "Verify payment", exact: true }).click();
      await page.getByRole("heading", { name: "Waiting for confirmations" }).waitFor();
      await page.reload(); await page.getByRole("heading", { name: "Waiting for confirmations" }).waitFor();
      assert.equal(state.quotes, 1);
      await page.clock.fastForward(10_000); await page.getByRole("heading", { name: "Your access is active." }).waitFor();
      assert.equal(state.plan, "pro");
    }, { mode: "pending" });

    await scenario(width, "verification paused without another payment prompt", async ({ page, base, shot }) => {
      await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Basic", exact: true }).click();
      await page.getByLabel("Already sent it? Verify your transaction.").fill(HASH);
      await page.getByRole("button", { name: "Verify payment", exact: true }).click();
      await page.getByRole("heading", { name: "Verification paused" }).waitFor();
      assert.equal(await page.getByRole("button", { name: "Copy wallet address" }).count(), 0);
      await shot("session-paused");
      await page.getByRole("button", { name: "Retry verification" }).click();
      await page.getByRole("heading", { name: "Your access is active." }).waitFor();
    }, { mode: "session_expired" });

    await scenario(width, "cancelled quote", async ({ page, base }) => {
      await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Basic", exact: true }).click();
      await page.getByText("CANCELLED", { exact: true }).waitFor();
      assert.ok(await page.getByRole("button", { name: "Copy exact amount" }).isDisabled());
      await page.getByRole("button", { name: "Get a new quote" }).click();
      await page.getByRole("button", { name: "Copy wallet address" }).waitFor();
    }, { mode: "cancelled" });

    await scenario(width, "admin rejection reason", async ({ page, state, base }) => {
      await page.goto(base + "/admin/payments"); await page.getByRole("heading", { name: "Claimants" }).waitFor();
      await page.getByRole("button", { name: "Reject payment", exact: true }).click();
      await page.getByRole("alert").filter({ hasText: "reason" }).waitFor(); assert.equal(state.reviewCalls.length, 0);
      await page.getByLabel(/Rejection reason/).fill("The receipt is unrelated to this payment.");
      await page.getByRole("button", { name: "Reject payment", exact: true }).click();
      await page.getByText("Payment rejected. The reason has been saved.").waitFor();
      assert.equal(state.reviewCalls[0].status, "rejected"); assert.equal(state.reviewCalls[0].beneficiary, null);
    });

    await scenario(width, "admin Pro protection response", async ({ page, base }) => {
      await page.goto(base + "/admin/payments"); await page.getByRole("heading", { name: "Claimants" }).waitFor();
      await page.getByLabel("Beneficiary for approval").selectOption(USER); await page.getByLabel(/Review note/).fill("Confirmed payer.");
      await page.getByRole("button", { name: "Approve payment", exact: true }).click();
      await page.getByRole("status").filter({ hasText: "Beneficiary has active Pro" }).waitFor();
      assert.equal(await page.getByRole("button", { name: "Approve payment", exact: true }).count(), 1);
      assert.equal(await page.getByText("Payment approved for the selected beneficiary.").count(), 0);
    }, { mode: "admin_needs_review" });

    await scenario(width, "non-admin access blocked", async ({ page, base }) => {
      await page.goto(base + "/admin/payments"); await page.getByRole("heading", { name: "Admin access required" }).waitFor();
      assert.equal(await page.getByRole("button", { name: "Approve payment", exact: true }).count(), 0);
    }, { mode: "forbidden" });

    await scenario(width, "feature flag off", async ({ page, state, base }) => {
      await page.goto(base + '/app/upgrade');
      await page.getByRole('heading', {name:'Checkout is temporarily unavailable.'}).waitFor();
      await page.goto(base + '/admin/payments'); await page.waitForURL('**/app/scan');
      assert.equal(await page.getByRole('heading', {name:'Choose your plan'}).count(),0);
      await page.goto(base + "/app/account"); await page.getByRole("button", { name: "Settings", exact: true }).waitFor();
      assert.equal(await page.getByRole("region", { name: "Your SwiftChart plan" }).count(), 0);
      assert.equal(state.paymentWrites, 0);
      assert.ok(state.planCalls > 0);
    }, { disabled: true });
  }
  await scenario(320, "narrow mobile quote", async ({ page, base, shot }) => {
    await page.goto(base + "/app/upgrade"); await page.getByRole("button", { name: "Get Pro", exact: true }).click();
    await page.getByText("19.990347", { exact: true }).waitFor(); await shot("quote-narrow");
  });
  await writeFile(resolve(output, "results.json"), JSON.stringify({ mocked: true, results }, null, 2) + "\n");
  console.log(JSON.stringify({ passed: results.length, screenshots: output }));
} finally { await browser.close(); }
