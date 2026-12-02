// Basic-only launch regression. All API/chain responses are mocked; no funds move.
import assert from 'node:assert/strict';
import {mkdir, writeFile} from 'node:fs/promises';
import {resolve} from 'node:path';
const {chromium} = await import(process.argv[2] || 'playwright');
const output = resolve(process.argv[3]);
const base = process.argv[4] || 'http://127.0.0.1:5194';
await mkdir(output, {recursive: true});
const browser = await chromium.launch({headless: true, executablePath: process.env.PLAYWRIGHT_CHROME_EXECUTABLE ||
  (process.platform === 'darwin' ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : undefined)});
const results = [];
try {
  for (const width of [1440, 390]) {
    const context = await browser.newContext({viewport: {width, height: 900}, reducedMotion: 'reduce'});
    const page = await context.newPage();
    await page.clock.install();
    await page.addInitScript(() => sessionStorage.setItem('swiftchart.appSplashSeen.v1', 'true'));
    const state = {quotes: 0, submissions: 0, active: false, expired: false};
    await page.route('**/api/**', async route => {
      const request = route.request(), path = new URL(request.url()).pathname;
      const now = await page.evaluate(() => Date.now());
      const at = ms => new Date(now + ms).toISOString();
      const json = (body, status = 200) => route.fulfill({status, contentType: 'application/json', body: JSON.stringify(body)});
      if (path === '/api/me/plan') return json({plan: state.active ? 'basic' : null,
        status: state.active ? 'active' : 'free', expires_at: state.active ? at(state.expired ? -1 : 30 * 86400000) : null,
        days_left: state.active && !state.expired ? 30 : 0, telegram_linked: false});
      if (path === '/api/payments/intents') {
        assert.equal(request.postDataJSON().plan, 'basic_monthly'); state.quotes++;
        return json({id: `basic-quote-${state.quotes}`, plan: 'basic_monthly', status: 'open',
          quoted_amount: state.quotes === 1 ? '9.990347' : '9.990348', created_at: at(0), expires_at: at(1800000),
          wallet_address: '0x' + '1'.repeat(40), network: 'Base', token: 'USDC'}, 201);
      }
      if (path === '/api/payments/submissions') {
        assert.equal(request.postDataJSON().plan, 'basic_monthly'); state.submissions++;
        if (state.submissions === 1) return json({id: 'payment-one', status: 'pending', rejection_reason: 'Waiting for Base confirmations.'});
        state.active = true; state.expired = false;
        return json({id: `payment-${state.quotes}`, status: 'verified', user_id: '00000000-0000-4000-8000-000000000001'});
      }
      throw new Error(`Unexpected data request: ${path}`);
    });
    await page.goto(base + '/app/upgrade');
    await page.getByRole('heading', {name: 'Basic.', exact: true}).waitFor();
    assert.equal(await page.getByRole('button', {name: /Get Pro|Renew Pro/}).count(), 0);
    await page.getByRole('button', {name: 'Get Basic', exact: true}).click();
    await page.getByText('9.990347', {exact: true}).waitFor();
    await page.screenshot({path: resolve(output, `${width}-basic-quote.png`), fullPage: true});
    await page.getByPlaceholder('0x… transaction hash').fill('0x' + 'a'.repeat(64));
    await page.getByRole('button', {name: 'Verify payment', exact: true}).click();
    await page.getByRole('heading', {name: 'Waiting for confirmations', exact: true}).waitFor();
    await page.clock.runFor(10100);
    await page.getByRole('heading', {name: 'Your access is active.'}).waitFor();
    assert.equal(state.submissions, 2);
    state.expired = true;
    await page.goto(base + '/app/home');
    await page.waitForURL('**/app/upgrade');
    await page.getByRole('button', {name: 'Get Basic', exact: true}).click();
    await page.getByText('9.990348', {exact: true}).waitFor();
    await page.getByPlaceholder('0x… transaction hash').fill('0x' + 'b'.repeat(64));
    await page.getByRole('button', {name: 'Verify payment', exact: true}).click();
    await page.getByRole('heading', {name: 'Your access is active.'}).waitFor();
    assert.equal(state.quotes, 2); assert.equal(state.submissions, 3);
    results.push({width, passed: true, flow: 'Basic quote → pending retry → active → expired denial → renewed'});
    await context.close();
  }
  await writeFile(resolve(output, 'results.json'), JSON.stringify({mocked: true, results}, null, 2));
  console.log(JSON.stringify({passed: results.length, mocked: true}));
} finally {await browser.close();}
