> **Current Basic-only launch:** use [the readiness runbook](docs/payments-launch/basic-launch-readiness.md).
> Candidate base: `launch/paid-plans` (PR #18). `feat/payments` is retired.
> API: `https://api.swiftchart.xyz`, direct browser requests; CORS: `https://swiftchart.xyz` only.
> `PRO_PLAN_ENABLED=false` and `VITE_PRO_PLAN_ENABLED=false`. All data, including closed outcomes, is paid.
> The older stage notes below are historical and do not authorize a deployment.

# SwiftChart VPS Deployment

This guide replaces the old Render bot workflow with a Contabo Ubuntu VPS workflow.

**Paid launch:** follow the ordered [runbook](#ordered-paid-launch-runbook) below;
it supersedes earlier examples. Do not run legacy `deploy.sh` for this launch: it
pulls an unpinned branch and restarts unrelated execution services.

## Paid plans database: Stage 1

Billing state belongs in Supabase/Postgres, outside the shared SQLite database
used by the existing trading services. Review `supabase/20261130_paid_plans.sql`
and the migration notes in `supabase/README.md` before applying anything to the
live database. Apply after `supabase/profiles.sql` as the Supabase `postgres`
role, only after approval. The migration adds paid-plan schema and expiry RPCs;
it does not activate checkout or configure the daily worker.

Payment intents bind a random six-decimal USDC quote to its owner for 30 minutes.
Stage 2 must match an exact on-chain amount and the Base block timestamp within
an intent's inclusive creation/expiry window, then atomically credit its owner.
On-time transfers remain eligible after an intent expires; verification time
must not decide eligibility. Persist the Base timestamp in
`payments.block_timestamp` and include historical expired intents in matching.
The quote service uses the atomic `reserve_payment_intent` RPC to prevent
reuse of amounts created within 24 hours, regardless of status. Run both
`sweep_expired_subscriptions` and `sweep_expired_payment_intents` in the daily
worker. Manual overrides without a matching intent require `reviewed_by`, a
nonblank `review_note`, and a null `intent_id`.
Unmatched hashes require review. Re-posting a pending hash must reverify its
existing row. These rules replace automatic activation based on a pasted hash
and an amount greater than or equal to the base price. The full implementation
contract is documented in `supabase/README.md`.

Stage 1 introduces no environment variables. Keep service-role credentials on
the backend; they must never appear in frontend/Vite configuration. Existing
profiles remain intact and need an explicitly verified plan and expiry before
later payment gates can grant access. Run the local database checks documented
in `supabase/README.md` before deployment.

Stage 2/4 gates must check both active status and a future expiry at access time.
Stage 4 must translate an already-linked Telegram chat's unique-constraint
conflict into a clear user message and roll back the link transaction.

## Payment API: Stage 2

The backend routes are implemented in `backend/app/routes/payments.py`. Keep
checkout disabled until migrations and backend configuration have been applied
and reviewed. This code change does not deploy or modify a live database.

Apply the reviewed SQL as `postgres`, in this order:

1. `supabase/profiles.sql` (initial setup only; its policies are not rerunnable).
2. `supabase/20261130_paid_plans.sql` (approved Stage 1 schema).
3. `supabase/20261130_payment_api.sql` (Stage 2 settlement and rate-limit RPCs).
4. `supabase/20261130_payment_review.sql` (claims, explicit beneficiaries and Pro protection).

The Stage 2 migration is transactional and rerunnable. It adds no SQLite tables.
The backend never applies SQL at startup. Settlement, rate-limit and admin-context
RPCs are service-role only. `record_payment_decision` settles payments,
`consume_payment_rate_limit` shares counters between API processes, and
`payment_review_context` supplies review evidence. Normal frontend Supabase roles
cannot call these RPCs or write billing records.

Apply the review migration before deploying the revised API. It removes the
obsolete settlement overload that permitted approval without a beneficiary and
reloads PostgREST's schema cache. Always replay migrations in order, including
the review migration, when recreating a database or reapplying Stage 2 SQL.
`payment_claims` records each distinct authenticated submitter on accepted hash
submissions, including repeat submissions of terminal payments. Claims start
with this revision; old payment owners are not backfilled as claimants because
ownership is not proof of who originally submitted a hash.

Configure these backend variables in the root `.env` used by the VPS, or
`backend/.env` if starting the API from that directory. Examples are in both
corresponding `.env.example` files:

The repository security hook requires `YOUR_*` placeholders for every value in
these example files, including existing settings. Replace the placeholders with
the documented values before starting the application.

| Variable | Value/purpose |
| --- | --- |
| `SUPABASE_URL` | Project URL, `https://YOUR_PROJECT.supabase.co` |
| `SUPABASE_ANON_KEY` | Auth API key; optional when using the service-role key as the Auth API key |
| `SUPABASE_SERVICE_ROLE_KEY` | Private backend service-role key for PostgREST; never a `VITE_` variable |
| `ADMIN_USER_IDS` | Comma-separated Supabase Auth user UUIDs allowed to review payments |
| `BASE_RPC_URL` | Private HTTPS Base **mainnet** JSON-RPC endpoint |
| `BASE_USDC_ADDRESS` | `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913` |
| `BASE_MIN_CONFIRMATIONS` | Positive confirmation count; default `3`, inclusive of the mined block |
| `PAYMENT_WALLET` | Receiving wallet; the existing SwiftChart wallet is `0xF5b655697DE8E1f053ABD64d303A94DfF7074175` |
| `PAYMENTS_USER_RATE_LIMIT_PER_MINUTE` | Shared limit across all payment/plan endpoints for a user; default `30` |
| `PAYMENTS_IP_RATE_LIMIT_PER_MINUTE` | Shared limit including unauthorized requests from a peer IP; default `60` |
| `PAYMENTS_REQUEST_TIMEOUT_SECONDS` | Supabase/Base request timeout; default `10` seconds |

The native Base USDC address was verified against
[Circle's official contract list](https://developers.circle.com/stablecoins/usdc-contract-addresses)
on 2026-11-30. The verifier requires that address and checks `eth_chainId = 8453`.
It verifies successful receipts, canonical block hashes, confirmations and ERC-20
Transfer logs, sums only native USDC transfers to the configured wallet, and
uses the block's timestamp rather than verification time.

Bearer sessions are verified by the project's Supabase Auth `/auth/v1/user`
endpoint, following the server-side
[getUser verification model](https://supabase.com/docs/reference/python/auth-getuser).
There is no unsigned-JWT or development bypass. `SUPABASE_JWT_SECRET` is retained
for existing configuration compatibility but is not required by payment auth.
The Auth request's user bearer token never replaces the private database
client's service credentials. Service credentials are never sent to Base RPC.

The rate limiter uses the ASGI peer IP, not a request's raw `X-Forwarded-For`.
With Nginx on this VPS, run Uvicorn with trusted proxy handling restricted to
the actual proxy (for example, `--proxy-headers --forwarded-allow-ips=127.0.0.1`),
replace forwarded headers at that proxy, and keep port 8000 bound to loopback.
Do not configure a public backend to trust forwarded headers from every peer.

### Vercel rewrites and client-IP attribution

For `browser -> Vercel rewrite -> Nginx -> Uvicorn`, Nginx must restore the real
client address from a Vercel-supplied forwarded header. Otherwise Vercel's egress
address becomes the payment IP bucket and unrelated users share the limit.
Vercel documents its client-IP headers, including `X-Vercel-Forwarded-For`, in
[request headers](https://vercel.com/docs/headers/request-headers).

Restrict origin access and Nginx's trusted source list to the **verified Vercel
egress networks for this rewrite path**. Confirm the header at the origin for
that path; its name alone does not authenticate a sender. Never use
`set_real_ip_from 0.0.0.0/0` or `::/0`. The following example assumes the verified
allowlist is installed separately, as `set_real_ip_from <verified CIDR>;` entries:

```nginx
# In the API server block. Populate this file only with verified Vercel sources.
include /etc/nginx/snippets/verified-vercel-egress.conf;
real_ip_header X-Vercel-Forwarded-For;
real_ip_recursive on;

location /api/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

This uses Nginx's [real-IP module](https://nginx.org/en/docs/http/ngx_http_realip_module.html)
to replace the address only for trusted peers, then overwrites the upstream
forwarded header with the resulting address. Uvicorn must trust only Nginx's
loopback connection as described above. Before rollout, check that two external
clients through the rewrite produce different client addresses at Nginx/Uvicorn,
and that a direct origin request with forged forwarding headers cannot change
its address. Do not enable header trust until the Vercel origin sources have
been verified for this deployment.

Startup logs `Payments client IP source: ASGI request.client.host` and explains
that normalization occurs upstream. The API does not infer Vercel authenticity
from a raw header. This line identifies the application's source; the two-client
check verifies the deployment actually supplies distinct client addresses.

All routes require `Authorization: Bearer <Supabase access token>`:

| Method/path | Request/response |
| --- | --- |
| `POST /api/payments/intents` | `{plan}`; sweeps/reserves a quote, returns wallet/network/token plus `upgrade_starts_fresh_term` and `upgrade_message` |
| `POST /api/payments/submissions` | `{plan, transaction_hash, sender_wallet?}`; returns persisted verification status and reason |
| `GET /api/payments/submissions/me` | Owner's payment rows; `limit` 1–100 (default 50), `offset` for pagination |
| `GET /api/payments/admin/access` | `{is_admin}` from `ADMIN_USER_IDS` |
| `GET /api/payments/admin/submissions` | Admin-only pending/needs-review rows with claimants, on-chain evidence and closest intent candidates; same pagination |
| `POST /api/payments/admin/submissions/{id}/review` | Admin-only `{status: "approved" or "verified" or "rejected", beneficiary?, review_note?, rejection_reason?}`; approval requires beneficiary and note |
| `GET /api/me/plan` | `{plan, status, expires_at, days_left, telegram_linked}`; expiry checked at request time |

Submission hashes are normalized to lowercase and validated as 32-byte hex.
Checkout returns `409` without issuing a quote when the authenticated user's
profile has not been created yet, and `503` if checkout configuration is missing.
A pending hash is reverified on the same row. A verified hash returns its
existing result without another extension. Rejected/needs-review hashes require
admin review. If someone other than the beneficiary posts a hash, the API may
verify it for the correct owner but returns only a generic status/hash response
to the submitter; it does not expose the owner's ID, payment ID or profile.
An optional sender-wallet hint never determines ownership or blocks a valid
intent; sender metadata is derived from the transfer logs.

An automatic activation requires a unique exact quote/block-time match. Missing,
under/overpaid or out-of-window matches become `needs_review`. Unmined receipts,
insufficient confirmations and transient canonical-block changes stay `pending`
and can be retried. RPC/storage failures return a clear `503`, retain an existing
pending row, and log the public transaction hash with the failure reason. A
failed on-chain transaction is `rejected`.

The settlement RPC serializes each hash, locks its intent and beneficiary profile,
then updates the payment, marks the intent paid and grants the plan in one
transaction. Another payment cannot consume the same intent. Any activation
failure rolls back all three changes. Same-tier renewals extend a currently
active future expiry by 30 days. Active Pro users requesting a Basic quote get
`409` with "You're on Pro. Renew Pro to extend it." If an older Basic quote is
paid after a Pro upgrade, settlement returns `needs_review`, leaves the Pro term
unchanged and does not consume the intent. Manual approval also cannot silently
downgrade active Pro. A Basic-to-Pro upgrade starts 30 fresh days; the intent
response exposes `upgrade_starts_fresh_term` and `upgrade_message` so Stage 3
can disclose before payment that unused Basic days are not carried over.
Expired, free or null-dated profiles
start a new 30-day term. Only `active` status **and** a future expiry confer
entitlement; appropriate Basic/Pro tier checks remain required by consumers.

Manual approval requires `beneficiary` (also accepted as `p_beneficiary`) and a
nonblank `review_note`, records the allowlisted reviewer's UUID, and leaves
`intent_id` null. The RPC's `p_beneficiary` determines who is credited, regardless
of the first submitter or previous payment-row owner. The beneficiary must have
a profile; this is checked again inside the transaction. A verified payment
cannot be rejected, reassigned or activated again. Rejection requires a nonblank
`rejection_reason` and does not require a beneficiary.

Admin queue rows include `claimants` (`user_id`, `claimed_at`) alongside
`sender_wallet`, `received_amount`, and `block_timestamp`. `closest_intents`
contains up to five candidates whose payment windows intersect the block time
±1 hour, ranked by absolute quote/received-amount difference, then creation-time
distance and ID. Candidates include `owner`, `plan`, `quoted_amount`, `created_at`,
`expires_at` and `status`. Missing block time or received amount yields no
candidates. Claims and proximity are evidence for investigation, not ownership
proof. Stage 3 must require an explicit beneficiary selection and note rather
than defaulting to the first claimant or existing payment-row owner.

Run focused checks without live credentials or the trading/scanner startup:

```bash
python3 -m pip install -r backend/requirements-payments-test.txt
npm install --prefix /tmp/swiftchart-payments-db-test --no-audit --no-fund --ignore-scripts @electric-sql/pglite@0.6.1
PYTHONPATH=backend SWIFTCHART_TEST_PGLITE=/tmp/swiftchart-payments-db-test/node_modules/@electric-sql/pglite/dist/index.js python3 -m pytest backend/tests/test_payments_api.py backend/tests/test_payment_intents.py -q
node supabase/tests/paid_plans.test.mjs /tmp/swiftchart-payments-db-test/node_modules/@electric-sql/pglite/dist/index.js
```

`SWIFTCHART_TEST_PGLITE` is only a test-runner dependency path, not an application
environment setting. The pytest suite mocks Base/Supabase HTTP and also runs
the actual Stage 1/2 SQL in isolated PostgreSQL through PGlite. The CI workflow
runs these checks. Validate the migrations/API on a Supabase staging project
before a production rollout; neither checkout nor Telegram gates are enabled
by this Stage 2 commit.

## Website checkout: Stage 3

The website now has Basic (`basic_monthly`, 9.99 USDC / 30 days) and Pro
(`pro_monthly`, 19.99 USDC / 30 days). There is no lifetime plan. The receiving
wallet and unique six-decimal quote come from the authenticated intent endpoint;
the frontend never substitutes a base price or a hard-coded wallet at checkout.

`VITE_PAYMENTS_ENABLED` remains off by default. Set it to `true` in the frontend
build environment, then rebuild, to enable only `/app/upgrade`, `/admin/payments`
and the account's plan section. Other legacy commerce paths keep their existing
redirects. With the flag off, the original account/Telegram row and commerce
redirect behavior remain; no payment or plan API calls are made by those views.
The existing `frontend/.env.example` includes this flag. It is a build-time Vite
setting, not a runtime backend switch. This change does not enable production
checkout or deploy the site.

Apply all reviewed payment migrations and configure the Stage 2 API first.
The checkout sends authenticated requests to the existing `VITE_API_BASE`; keep
the proxy's client-IP normalization described above. An active Pro user's Basic
quote conflict offers **Renew Pro**. An API-provided upgrade message appears
before payment and explains that unused Basic days do not carry over.

The UI shows the exact amount to six decimals, copies that exact string, and
encodes an EIP-681 Base USDC token transfer in the QR. Users must verify Base,
native USDC, recipient and the exact amount in their wallet. Address/amount copy
is available as a fallback. Wallet/copy controls disappear or disable when
a quote expires/is cancelled, or when verification starts. The site warns users
to use a self-custody wallet because exchange withdrawals may change the amount.
There is no client-side cancel operation; the site does not falsely mark an open
backend quote cancelled when the user leaves the page.

Pending submissions retry the same hash every 10 seconds. Rate-limit responses
honor `Retry-After`. Retries continue after quote expiry because an on-time mined
payment is still valid. The user can also submit an on-time hash after expiry.
Quote/hash state is saved per authenticated user in session storage, without
tokens, so a reload can resume verification. Terminal states stop retries and
use `GET /api/me/plan` to show actual access and expiry. A generic verified
response for someone else's beneficiary never displays active access. Temporary
plan-read failure keeps a verified payment in a syncing state and retries the
plan read; it never asks the user to pay again.

The account section reads the API's current plan/status/days/expiry, with renew
and upgrade buttons. **Connect Telegram** now creates a one-time link, with
connection refresh and unlink controls as described in Stage 4 below. Admin review shows all claimants, on-chain evidence and nearby
intents. It never preselects a beneficiary. Approval requires a candidate and a
note; rejection requires a separate reason. A `needs_review` response to approval
remains in the queue with its reason, rather than being shown as approved.

Checks and visual QA:

```bash
cd frontend
npm test
VITE_PAYMENTS_ENABLED=true npm run build
VITE_PAYMENTS_ENABLED=false npm run build
```

The `Payments website` workflow runs these checks plus browser QA with mocked
API responses at desktop and mobile widths. Screenshot evidence and reproduction
instructions are in `docs/screenshots/payments/README.md`. Test-only development
auth is guarded by `import.meta.env.DEV` and never bypasses production auth.

## Existing VPS services

The VPS runs:

- React/Vite frontend, built into `frontend/dist` and served by Nginx.
- FastAPI backend on `127.0.0.1:8000`, managed by PM2.
- Telegram bot in polling mode, managed by PM2.
- Execution bot on `127.0.0.1:8100`, managed by PM2, defaulting to paper trading.
- One shared SQLite database at `/opt/swiftchart/swiftchart.db`.

## Project Setup Detected

Frontend:

```text
Framework: React + Vite
Install: cd frontend && npm install
Build: cd frontend && npm run build
Output: frontend/dist
```

Backend:

```text
Framework: FastAPI
Install: python3 -m venv backend/.venv && backend/.venv/bin/pip install -r backend/requirements.txt
Start: backend/.venv/bin/uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
Health check: /health
```

Telegram bot:

```text
Framework: python-telegram-bot
Install: python3 -m venv bot/.venv && bot/.venv/bin/pip install -r bot/requirements.txt
Start: bot/.venv/bin/python -m bot.main
Mode: polling
```

Execution bot:

```text
Framework: FastAPI
Install: python3 -m venv execution_bot/.venv && execution_bot/.venv/bin/pip install -r execution_bot/requirements.txt
Start: execution_bot/.venv/bin/uvicorn execution_bot.main:app --host 127.0.0.1 --port 8100
Mode: paper by default
```

Database:

```text
Type: SQLite
VPS path: /opt/swiftchart/swiftchart.db
Shared by: backend + Telegram bot
```

## 1. Connect To VPS

Run this from your computer:

```bash
ssh root@YOUR_SERVER_IP
```

## 2. Install Server Packages

Run this on the VPS:

```bash
apt update && apt upgrade -y
apt install -y git curl nginx python3 python3-venv python3-pip ufw
curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
apt install -y nodejs
npm install -g pm2
apt install -y certbot python3-certbot-nginx
```

What this does:

- Installs Git so the VPS can pull from GitHub.
- Installs Python for the backend and bot.
- Installs Node.js for the frontend build.
- Installs PM2 so SwiftChart stays online.
- Installs Nginx to serve the website.
- Installs Certbot for SSL.

## 3. Open Firewall Ports

Run this on the VPS:

```bash
ufw allow OpenSSH
ufw allow 'Nginx Full'
ufw --force enable
ufw status
```

## 4. Clone The Project

Run this on the VPS:

```bash
mkdir -p /opt
cd /opt
git clone https://github.com/OffsetOWS/swiftchart.git
cd /opt/swiftchart
```

If the repo already exists:

```bash
cd /opt/swiftchart
git pull
```

## 5. Create The VPS Environment File

Run this on the VPS:

```bash
cd /opt/swiftchart
cp .env.example .env
nano .env
```

Use this template:

```env
VITE_API_BASE=
APP_NAME=SwiftChart
ENVIRONMENT=production
DATABASE_URL=sqlite:////opt/swiftchart/swiftchart.db
HYPERLIQUID_BASE_URL=https://api.hyperliquid.xyz
VARIATIONAL_ENABLED=true
VARIATIONAL_API_BASE_URL=https://omni-client-api.prod.ap-northeast-1.variational.io
VARIATIONAL_API_KEY=
VARIATIONAL_CANDLES_PATH=/candles
FRONTEND_ORIGINS=https://YOUR_DOMAIN
LIVE_TRADING_ENABLED=false
DEFAULT_EXCHANGE=all
DEFAULT_TIMEFRAME=4h
DEFAULT_ACCOUNT_SIZE=10000
DEFAULT_RISK_PER_TRADE=1
DEFAULT_MIN_RR=2
DEFAULT_MAX_OPEN_TRADES=3
MIN_PERP_VOLUME_24H=100000
TRADE_HISTORY_EXPIRY_BARS=12
TELEGRAM_BOT_TOKEN=PASTE_YOUR_BOT_TOKEN_HERE
TELEGRAM_ALERT_CHAT_IDS=
ALERTS_ENABLED=true
ALERT_EXCHANGE=all
ALERT_SCAN_INTERVAL_SECONDS=1800
ALERTS_RUN_SECRET=CHANGE_THIS_RANDOM_SECRET
BOT_STATE_PATH=/opt/swiftchart/.swiftchart_bot_state.json
HYPERLIQUID_API_KEY=
EXECUTION_DATABASE_URL=sqlite:////opt/swiftchart/execution_bot.db
EXECUTION_WEBHOOK_SECRET=CHANGE_THIS_RANDOM_SECRET
EXECUTION_MODE=paper
EXECUTION_LIVE_CONFIRM=false
EXECUTION_EXCHANGE=mock
STARTING_BALANCE=100
TARGET_BALANCE=1000
BASE_RISK_PERCENT=2
MAX_RISK_PERCENT=5
MAX_DAILY_LOSS_PERCENT=8
MAX_WEEKLY_LOSS_PERCENT=15
MAX_OPEN_TRADES=2
MAX_LEVERAGE=5
MIN_CONFIDENCE_TO_TRADE=75
MIN_PERP_VOLUME_24H=100000
API_RATE_LIMIT_PER_MINUTE=120
SCANNER_RATE_LIMIT_PER_MINUTE=20
EXECUTION_CORS_ORIGINS=
EXECUTION_AUTH_CLOCK_SKEW_SECONDS=300
EXECUTION_NONCE_TTL_SECONDS=900
EXECUTION_SYMBOL_ALLOWLIST=BTCUSDT,ETHUSDT,SOLUSDT
MAX_ENTRY_DEVIATION_PERCENT=0.75
MAX_SIGNAL_CANDLE_AGE_SECONDS=900
MAX_RISK_PER_TRADE_PERCENT=5
CIRCUIT_BREAKER_MAX_FAILURES=3
CIRCUIT_BREAKER_WINDOW_SECONDS=900
```

If you do not have a domain yet, keep `YOUR_DOMAIN` as a placeholder and use the IP address first.

## 6. Stop Telegram From Using Render Webhook

Replace `PASTE_YOUR_BOT_TOKEN_HERE` with your real bot token:

```bash
curl "https://api.telegram.org/botPASTE_YOUR_BOT_TOKEN_HERE/deleteWebhook?drop_pending_updates=true"
```

Then pause or delete the old Render service.

## 7. Deploy SwiftChart

Run this on the VPS:

```bash
cd /opt/swiftchart
bash deploy.sh
```

This command installs dependencies, builds the frontend, starts the API, Telegram bot, and execution bot with PM2, and configures Nginx.

## 8. Exact PM2 Command

If you only want to start or restart the app with PM2:

```bash
cd /opt/swiftchart
pm2 startOrReload ecosystem.config.js
pm2 save
```

Make PM2 restart automatically after VPS reboot:

```bash
pm2 startup systemd -u root --hp /root
```

PM2 will print one command. Copy and run the printed command.

## 9. Exact Nginx Config

Create the config:

```bash
nano /etc/nginx/sites-available/swiftchart
```

Paste this:

```nginx
server {
    listen 80;
    server_name YOUR_SERVER_IP YOUR_DOMAIN;

    root /opt/swiftchart/frontend/dist;
    index index.html;

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /health {
        proxy_pass http://127.0.0.1:8000/health;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /execution/ {
        rewrite ^/execution/(.*)$ /$1 break;
        proxy_pass http://127.0.0.1:8100;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

Enable it:

```bash
ln -sf /etc/nginx/sites-available/swiftchart /etc/nginx/sites-enabled/swiftchart
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx
```

## 10. SSL With Certbot

SSL requires a real domain pointed at the VPS IP.

In your domain DNS, create this record:

```text
Type: A
Name: @ or app
Value: YOUR_SERVER_IP
```

Then run this on the VPS, replacing `YOUR_DOMAIN`:

```bash
certbot --nginx -d YOUR_DOMAIN
```

Check auto-renew:

```bash
certbot renew --dry-run
```

## 11. Update The App After New GitHub Code

Run this on the VPS whenever you push new code to GitHub:

```bash
cd /opt/swiftchart
git pull
bash deploy.sh
```

## 12. Check If SwiftChart Is Running

Check PM2:

```bash
pm2 status
```

Check backend:

```bash
curl http://127.0.0.1:8000/health
```

Check website from the VPS:

```bash
curl "${SWIFTCHART_BACKEND_ORIGIN}/health"
```

Check Nginx:

```bash
systemctl status nginx
```

Check logs:

```bash
pm2 logs swiftchart-api
pm2 logs swiftchart-bot
pm2 logs swiftchart-executor
tail -f /var/log/nginx/error.log
```

Restart commands:

```bash
pm2 restart swiftchart-api
pm2 restart swiftchart-bot
pm2 restart swiftchart-executor
systemctl restart nginx
```

## 13. Important Notes

- Do not commit `.env`.
- Do not paste API keys into GitHub.
- Render is no longer needed for the Telegram bot.
- The website and Telegram bot share the same SQLite DB because both use `DATABASE_URL=sqlite:////opt/swiftchart/swiftchart.db`.
- The bot uses Telegram polling on VPS, so it does not need `TELEGRAM_WEBHOOK_URL`.

## Telegram access: Stage 4 and checkout review fixes

Keep `VITE_PAYMENTS_ENABLED` unset or `false` by default. This change does not
apply migrations, enable payments, restart production bots, or send real messages.
Review [the Stage 4 migration](supabase/20261201_telegram_access.sql), then apply it
as `postgres` **after all three `20261130_*` migrations** before deploying this
API/bot version. The migration is transactional and rerunnable. Backend startup
never applies SQL. Keep service-role credentials private in every process.

| Variable | Configure in | Purpose |
| --- | --- | --- |
| `TELEGRAM_BOT_USERNAME` | API/root `.env` | Signals bot username without `@`; used to generate the account link. It must match `TELEGRAM_BOT_TOKEN`. No hardcoded bot name. |
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | API, signals bot and Agent Swift environments | Same Supabase project; required for linking and every paid access check. Missing/unavailable configuration denies access. |
| `APP_BASE_URL` | API/root and both bots | Public HTTPS app origin, default `https://swiftchart.xyz`; denial and renewal messages link to `/app/upgrade`. |
| `VITE_SUPPORT_URL` | Frontend build environment | Optional Telegram HTTPS support link or `mailto:` address. Contact support is hidden if unset or invalid. Never put credentials in this value. |

Examples use `YOUR_KEY` as required by the repository security hook. Set actual
values only in untracked deployment environments. Existing bot tokens remain
`TELEGRAM_BOT_TOKEN` and `TRADING_AGENT_TELEGRAM_BOT_TOKEN` respectively. Only the
signals bot consumes account link codes. Agent Swift uses the same Telegram
private chat ID and Supabase entitlement; the old static Agent allowlists no
longer grant or restrict paid Pro access. Model/provider configuration is unchanged.

`POST /api/me/telegram/link` authenticates the Supabase session, creates a 15-minute
code, invalidates previous unused codes, and returns a configured `t.me` link.
Only active Basic/Pro users can create/consume codes. `/start link_<code>` accepts
private chats only, atomically consumes the code and links the profile. A chat
already owned by another account gets a clear message; neither account is changed
and the code is not burned. `DELETE /api/me/telegram` unlinks the authenticated
owner and invalidates outstanding codes. Account refresh also detects bot linking.
Codes and billing records stay in Postgres, never SQLite or browser local storage.

`telegram_has_access` is the single tier/expiry predicate: linked private chat,
`subscription_status = 'active'`, `subscription_expires_at > now()`, Basic/Pro for
signals, Pro for Agent Swift. Commands and all outbound signal/TP/lifecycle
messages check access at use/send time; daily sweep timing cannot extend access.
`/subscribe` and `/unsubscribe` set a private database delivery preference.
An unpaid/unlinked `/subscribe` gets one short checkout reply. Opting out of
signals does not remove the link or Pro access to Agent Swift.

Forex source files are intentionally untouched. At signals-bot startup the
explicit adapter in `telegram_dispatch.py` replaces the legacy module's recipient
resolver with Supabase recipients. Existing queues, scanner and signal logic
remain intact. The bot passes a paid transport into those dispatchers, so queued
JSON/env recipients still cannot bypass the live paid check. Crypto recipient
lookups also use Supabase; legacy JSON and `TELEGRAM_ALERT_CHAT_IDS` do not grant
access. Run bot entry points normally so the startup adapter is installed.

The signals bot starts `daily_subscription_loop` on startup, then every 24 hours.
It calls both expiry sweeps and claims renewal notices within 3 days of expiry,
and expiry notices after the term ends. Unique `(user_id, term_expires_at, kind)`
claims prevent repeated/concurrent jobs from sending twice per term; the target
is rechecked for renewal/unlink before sending. Control notices intentionally
bypass signal gating so an expired user can receive their expiry notice.
Claims are persisted **before** Telegram I/O. A crash or ambiguous network timeout
can leave an unsent claim; it is logged/recorded and is not automatically retried,
because Telegram sendMessage has no idempotency key. Inspect
`subscription_notifications` for missing `sent_at`/errors and investigate delivery
before any manual resend. This chooses at most one attempt, avoiding duplicate
notices on restart. A renewed expiry creates a new notification term.

Checkout QR codes now contain an [EIP-681 token-transfer URI](https://eips.ethereum.org/EIPS/eip-681)
for native USDC on Base: token contract `0x833589fcd6edb6e08f4c7c32d4f71b54bda02913`,
chain `8453`, recipient `PAYMENT_WALLET`, and `uint256` equal to the **exact integer
micro-USDC quote**. Mobile users get Open in wallet. Address/amount copy remains
available; always verify Base / USDC / exact amount in the wallet.
**Before launch, test QR scanning and Open in wallet with MetaMask and Coinbase
Wallet on a real phone**, confirming recipient, chain, token and all six decimals.
Desktop browser automation validates the URI but cannot certify real wallet apps.
Inter and IBM Plex Mono (already declared app families) are now bundled locally
with OFL licenses, so payment/account/admin routes do not depend on remote fonts.
Admin identities are enriched from profiles using service-role lookup only after
the admin allowlist check; approval starts with an empty beneficiary and requires
a selected user plus a nonblank note.

Validation (no live DB, funds, bot messages, or model calls):

```bash
node supabase/tests/telegram_access.test.mjs /tmp/swiftchart-payments-db-test/node_modules/@electric-sql/pglite/dist/index.js
PYTHONPATH=backend:. python -m pytest backend/tests/test_telegram_access.py backend/tests/test_payments_api.py backend/tests/test_payment_intents.py -q
npm --prefix frontend test
```

The payments CI workflows include these checks and desktop/mobile browser QA.
See [captured account states](docs/screenshots/payments/README.md); screenshots use
mocked HTTP and development authentication, never production credentials.


## Stage 4 review amendment

Apply `supabase/20261201_telegram_review.sql` after `20261201_telegram_access.sql`
when this review is approved. No live migration is applied by these code changes.
Expired notices are claimed only for terms ending within the last two days,
strictly `subscription_expires_at > now() - interval '2 days'`; old imports and
historical expired profiles do not get a backlog of messages.

Set `ADMIN_TELEGRAM_CHAT_ID` in the signals/Agent environments to the admin's
Telegram chat ID. The admin must have started the sending bot (or made it an
admin of the destination chat). Outage notices use `TELEGRAM_BOT_TOKEN`, falling
back to `TRADING_AGENT_TELEGRAM_BOT_TOKEN` when the signals token is absent.
Failures in `telegram_signal_recipients`, `telegram_has_access` or delivery access
remain fail closed, log the failure, and attempt one short admin alert. Both
failure types share a 15-minute throttle, including failed/ambiguous sends.
The operational throttle uses a locked timestamp file under
`<tempdir>/swiftchart-telegram-admin-alerts`, written before sending, so processes
sharing that directory and process restarts cannot duplicate the alert. This is
operational state only; billing and entitlements remain in Supabase. For multiple
containers/hosts, supply the same shared temporary directory (standard `TMPDIR`)
to coordinate this throttle; separate filesystems have independent throttles.
File operations run off-thread. No access-service failure requires the failed
Supabase connection to report itself. Missing alert configuration is logged.
Bot tokens and exception URLs are excluded/redacted in these logs.

`signal_chat_ids` and `get_subscribers` are async. Bot scans await the recipient
RPC and supply a task-local snapshot to the legacy synchronous Forex resolver.
No network I/O occurs in that resolver and Forex source files remain untouched.
Every actual signal/TP send still checks the live entitlement separately.

Bundled Inter/IBM Plex Mono use private payment font aliases under
`.payment-ui` and `.payment-account`. Original global font tokens and platform
fallbacks are restored outside those regions. Account Telegram buttons now sit
side by side at equal size. Active main-app bottom navigation uses white.
See `docs/payments-stage4-review/README.md` for the font comparison and the full
pre-review working-tree inventory/branch plan. The independent Agent worker is
on `codex/agent-background-alerts` with its Pro gate and tests in one commit.
It is absent from the payments checkout; the conversation engine remains separate.


## Paid launch Step 1: hard entitlement boundary

Every data router requires `require_plan('app')`: verified Supabase bearer,
Basic/Pro, active status and future expiry. Unpaid returns HTTP 402 with
`{ "code": "plan_required", "checkout_url": ".../app/upgrade" }`. Supabase
failures return no data. No frontend flag, admin allowlist, IP or preview token
bypasses the gate. Docs/OpenAPI endpoints are disabled. Paper trades bind the
verified owner and reject another `user_id`.

Frontend data views wait for `/api/me/plan` before mounting/fetching; unpaid goes
to checkout and signed-out goes to login with checkout as the return path.
Every 402 redirects; exact expiry removes access before the daily sweep.
Account/support remain reachable without market requests. With payments disabled,
checkout displays a paused page; the hard paywall still applies. Existing shared
payment auth limits are also consumed by data entitlement checks: size those
user/IP rate limits accordingly.

The admin API `/api/payments/admin/complimentary` accepts `user_id`, `plan`
(basic/pro), `days` (1–365) and required `note`. It requires a verified admin,
records `reviewed_by`, old/new entitlement and grant ID atomically, extends
same-tier terms, starts fresh on Basic→Pro, and refuses an active Pro downgrade.
The admin form includes an explicit Use my account action. This is an audited
grant, not a bypass list.

The updated fifth migration `20261201_telegram_review.sql` includes the grant
schema/RPC. Review it and replay the same five migrations in order for staging
and production. App startup applies no SQL. No live database was changed here.


## Paid launch Step 2: HTTPS, bot mode, and proxy trust

The raw-IP rewrite is removed. Static `vercel.json` keeps Git deployment policy
readable before any build; `feat/payments` automatic deployment is disabled.
Before an explicit staging or approved production CLI deployment, export
**API_ORIGIN** (the verified HTTPS API domain, no IP/path/credentials) and set
`API_TRANSPORT=direct` for this launch, then run:

```bash
node scripts/generate_vercel_config.mjs
```

Direct mode generates only the SPA fallback from `config/vercel-base.json` and
preserves the branch policy. Explicit `API_TRANSPORT=rewrite` generates API/health
proxy routes for environments with independently validated proxy trust. Both
modes refuse missing or invalid HTTPS origins. Run in a
throwaway clean release copy, then deploy that copy manually; do not commit the
generated environment-specific file. The committed config has no external API
fallback. Static JSON cannot interpolate environment variables. A programmatic
config was insufficient to prevent Git-triggered previews in rehearsal; use the
static policy instead. See [Vercel Git configuration](https://vercel.com/docs/project-configuration/git-configuration).
Set `VITE_API_BASE` to the explicit HTTPS origin for this direct launch, with exact
frontend origins in `FRONTEND_ORIGINS`. Empty API base is only for rewrite mode.

Both bots now support **polling only**. Set `TELEGRAM_DELIVERY_MODE=polling` and
`TRADING_AGENT_TELEGRAM_DELIVERY_MODE=polling`. The old `bot.webhook` entry fails
startup deliberately; remove/stop its Render/VPS/container service before
starting the poller. Each post-init clears and verifies the webhook before
workers start, preserves pending updates, and logs its mode. Run exactly one
replica per token. Use separate staging bot tokens; never rehearse against a
production poller token. Existing webhook URL settings no longer select a mode.
The [PTB startup lifecycle](https://docs.python-telegram-bot.org/en/v21.10/telegram.ext.application.html)
requires this setup before polling. Roll back by stopping the new poller before
starting a prior bot version; do not run a webhook and poller simultaneously.

Nginx accepts client IP metadata only from verified project proxy host addresses
listed in **VERCEL_TRUSTED_PROXY_CIDRS** (`/32` IPv4 or `/128` IPv6). Do not guess
ranges from DNS/ASNs or trust all of Vercel/the internet. Obtain and verify the
actual rewrite egress addresses for this deployment before enabling the rewrite
path; static IP options for builds/functions do not by themselves prove rewrite
egress. If they cannot be established, stop that rollout and resolve routing
before launch. The generator fails on missing/broad/private/wildcard trust:

```bash
backend/.venv/bin/python scripts/render_proxy_trust.py --require-vercel --output /etc/nginx/swiftchart/vercel-realip.conf
```

Nginx includes that file, uses `real_ip_header X-Vercel-Forwarded-For` and
`real_ip_recursive off`, then **replaces** downstream X-Forwarded-For with
`$remote_addr`. Untrusted direct callers' supplied headers are ignored. Keep
Uvicorn bound to `127.0.0.1:8000` with
`--proxy-headers --forwarded-allow-ips=127.0.0.1`; only Nginx may reach it.
The Python limiter now reads only the normalized ASGI peer. See
[Vercel headers](https://vercel.com/docs/headers/request-headers) and
[Uvicorn trusted-proxy settings](https://uvicorn.dev/settings/).
Back up the existing include/vhost before replacing it, run `nginx -t`, and
restore both immediately if validation/reload fails. Do not expose port 8000.


## Paid launch Step 3: existing free-user announcement command

The read-only production dry-run found 31 legacy subscriber chats and no extra
`TELEGRAM_ALERT_CHAT_IDS` recipients. A local private snapshot was used; identities
are never committed or printed. The public receipt is
`docs/payments-launch/announcement-dry-run.json`. This is a snapshot, not an
announcement: **zero messages were sent**. Recount immediately before Step 6.

```bash
python -m bot.announce_paid_plans --state-file /opt/swiftchart/.swiftchart_bot_state.json --env-file /opt/swiftchart/.env
```

Dry-run prints the deduplicated count and the exact message:
`SwiftChart is moving to paid plans  <TBA>.` No date is chosen here. Only after
explicit Step 6 approval and the actual effective date, use a frozen audience
snapshot and a verified Supabase administrator session in **ADMIN_ACCESS_TOKEN**
(read it privately, never put it in shell arguments/history). The command also
needs `SUPABASE_URL`, `SUPABASE_ANON_KEY` (or service key), `ADMIN_USER_IDS`, and
`TELEGRAM_BOT_TOKEN`. These values remain private environment configuration.

```bash
read -rs ADMIN_ACCESS_TOKEN; export ADMIN_ACCESS_TOKEN
python -m bot.announce_paid_plans --state-file /PRIVATE/FROZEN_AUDIENCE.json --effective-date 'on APPROVED_DATE' --send --approval-reference 'APPROVED_CHAT_REFERENCE' --ledger /var/lib/swiftchart/.paid-plan-announcement-v1.json
unset ADMIN_ACCESS_TOKEN
```

The fixed campaign claims each chat durably before sending. It refuses a changed
message, skips prior claims, and stops on the first failure; ambiguous attempts
are never blindly retried. Keep the ledger on persistent private storage. Do not
restore an older ledger to retry: that can duplicate messages. On failure, stop,
retain its delivery evidence, report partial/unknown delivery, and ask for a
reviewed recovery. A message already read cannot be reliably rolled back.


## Ordered paid launch runbook

Production is unchanged. New plans: **Basic $9.99 / Pro $19.99, each 30 days**,
plus the exact six-decimal quote suffix. No lifetime or discounted test plan.
Current user-approved scope is web, data API and Telegram Signals. **Agent Swift
is excluded**: do not configure, start, restart, deploy or make model calls for it.
Its separate staging bot stays inactive. Earlier Agent reference material below
is retained for a future, separately authorized release, not this launch.
Staging project, HTTPS origins, receiving wallet, date and release SHA must be
verified before remote changes; placeholders are not deployment configuration.

### Release and environment manifest

The permanent payments checkout is now
`/Users/doflam/Documents/New project/.worktrees/feat-payments` on `feat/payments`.
The main project root stays on its preservation branch with the unrelated work
and 26 deletions unchanged. See the [owner's exact DNS/Nginx/Vercel worksheet](docs/payments-launch/production-domain.md)
for the selected **direct HTTPS API** topology and its maintenance rollback.

Use the exact green `launch/paid-plans` candidate SHA. Automatic Vercel deployment is disabled
for this branch: push runs CI only. Manual staging is Step 5; manual production
is Step 7 after explicit approval. Preserve the independent dirty checkout and
all 26 analysis-output deletions. The background-alert worker on
`codex/agent-background-alerts` is not included; never deploy it without its Pro
gate and tests. Do not overwrite newer deployed strategy/scanner/Forex/signal
code with the older baseline in this branch. Compare deployed source first;
stop and resolve a reviewed integration if the baselines differ.

Keep a private release record outside Git: SHA, app/API/showcase domains,
staging/production project refs, wallet, bot usernames, admin UUIDs, proxy hosts,
backup IDs/checksum, previous process/deployment IDs and migration checksums.
Record secret references only. Environment/password files must be mode 600.
API and Signals share one Supabase project per environment; staging must not
use production bot tokens, database, SQLite/state files or environment symlinks.

| Variable | Where / explicit value |
| --- | --- |
| `SUPABASE_URL` | API + Signals: environment's HTTPS project URL |
| `SUPABASE_ANON_KEY` | API: same project's public anon key |
| `SUPABASE_SERVICE_ROLE_KEY` | API + Signals: private service role; never Vite |
| `ADMIN_USER_IDS` | API/announcement: verified Auth UUIDs, comma separated; administration only, never entitlement bypass |
| `ADMIN_TELEGRAM_CHAT_ID` | API/Signals: admin chat that started sending bot |
| `BASE_RPC_URL` | API: Base mainnet RPC; verify `eth_chainId=0x2105` |
| `BASE_USDC_ADDRESS` | API: native Base USDC constant in `backend/app/services/payment_config.py` (exact address in EIP-681 section above) |
| `PAYMENT_WALLET` | API: owner-confirmed Base receiving address |
| `BASE_MIN_CONFIRMATIONS` | API: explicit positive integer, initially 3 |
| `PAYMENTS_USER_RATE_LIMIT_PER_MINUTE` | API: initially 60; includes data entitlement calls |
| `PAYMENTS_IP_RATE_LIMIT_PER_MINUTE` | API: initially 120; verify real IPs first |
| `PAYMENTS_REQUEST_TIMEOUT_SECONDS` | API: initially 10 |
| `APP_BASE_URL` | API + Signals: exact environment HTTPS app origin |
| `FRONTEND_ORIGINS` | API: exact comma-separated app origins, no credentialed wildcard |
| `API_ORIGIN` | Vercel: verified HTTPS API domain origin, required in production; no IP/path |
| `API_TRANSPORT` | Deployment generator: `direct` for this launch; produces no Vercel API proxy routes |
| `VERCEL_TRUSTED_PROXY_CIDRS` | Nginx: verified rewrite egress host /32 or /128 only |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_BOT_USERNAME` | Signals: environment-specific token/username; API needs username for links |
| `TELEGRAM_DELIVERY_MODE` | Signals: `polling` |
| `BOT_STATE_PATH` | Signals: persistent private alert-dedupe path; JSON membership grants no access |
| `TMPDIR` | Signals: same private persistent host directory for admin-alert throttle |
| `VITE_SUPABASE_URL` / `VITE_SUPABASE_ANON_KEY` | Frontend: matching public project URL/anon key only |
| `VITE_API_BASE` | Frontend: empty for validated rewrite, or HTTPS API origin with exact CORS |
| `VITE_PAYMENTS_ENABLED` | Default `false`; staging `true`; production `true` only after API/Signals |
| `VITE_DEV_AUTH_BYPASS` | All deployed builds: `false` |
| `VITE_SUPPORT_URL` | Frontend: approved Telegram HTTPS or mailto; blank hides contact |
| `VITE_TELEGRAM_BOT_URL` | Frontend: environment's signals bot HTTPS link |
| `VITE_PRODUCTION_APP_URL` / `VITE_PUBLIC_SITE_URL` | Frontend: verified app/showcase HTTPS origins |
| `ADMIN_ACCESS_TOKEN` | Announcement only: short-lived verified admin session, read privately before approved send; unset after |

Retain existing market/provider/risk settings unchanged: `DATABASE_URL`, OANDA,
Hyperliquid, Variational, CMC and all existing strategy and execution settings.
Do not restart the unrelated executor or Agent Swift. For a future separately
authorized Agent release only, retain validated
`TRADING_AGENT_AWS_REGION`, `TRADING_AGENT_BEDROCK_MODEL_ID`,
`TRADING_AGENT_BEDROCK_ENDPOINT_URL`, role credentials or `AWS_PROFILE`
(temporary `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` only
when necessary), `HERMES_AGENT_PATH` if installed from source,
`TRADING_AGENT_HERMES_HOME`, `TRADING_AGENT_STATE_PATH`, `TRADING_AGENT_LOG_PATH`;
optional `XAI_API_KEY`, `XAI_API_BASE_URL`, `TRADING_AGENT_GROK_MODEL`,
`TRADING_AGENT_GROK_TIMEOUT_SECONDS`; existing `TRADING_AGENT_MAX_HISTORY_MESSAGES`,
`TRADING_AGENT_MAX_TOOL_ITERATIONS`, `TRADING_AGENT_MAX_RESPONSE_TOKENS`,
`TRADING_AGENT_TOOL_TIMEOUT_SECONDS`, `TRADING_AGENT_HERMES_TIMEOUT_SECONDS`,
`TRADING_AGENT_CACHE_TTL_SECONDS`, `TRADING_AGENT_RELEVANT_HISTORY_MESSAGES`,
`TRADING_AGENT_ZONE_NEAR_PERCENT`. Confirm selected Region in AWS Settings or
`~/.aws/config` and load the applicable AWS skill before AWS/model operations;
do not copy example or cross-Region model settings blindly. Old Agent allowlists
cannot grant paid access.

Preflight smoke: project IDs, bot identities, TLS/DNS, native USDC, chain, wallet
and actual proxy hops match manifest; no service keys in browser assets. With
direct mode, two real browser clients must produce distinct normalized IPs and
forged forwarding headers must not affect the peer. Vercel is not a proxy hop.
Any future rewrite mode requires verified egress; never trust broad ranges.
Rollback: no writes yet; correct private config and repeat the preflight.

### Steps1–4: code, security, dry run and CI

1. Run full backend/bot tests, three DB suites, frontend tests, both flag builds,
   checkout/paywall/font/login desktop/mobile browser suites. Save outputs/SHA.
2. Verify HTTPS domain config, private/no-store data responses, only real proxy
   hops, polling-only startup, route-walk coverage and exact expiry fail closed.
3. Dry-run legacy subscribers only. Receipt currently 31, exact message
   `SwiftChart is moving to paid plans  <TBA>.`, sent 0. Identities stay private.
4. Normal non-force push `feat/payments`; wait for **Paid plans database** and
   **Payments website**, every job green on that exact SHA. No automatic deploy.

Smoke: green workflow URLs/artifacts, no private audience/secrets tracked,
unrelated checkout untouched. On code/CI failure stop this step, fix in a new
commit and rerun; do not advance to staging while red. Production has no changes
to roll back. Keep screenshot labels explicit: mocked local evidence is not a
real payment or Telegram delivery.

### Step 5: staging rehearsal

Create/use a separate staging Supabase project. Configure private PostgreSQL
service entries `swiftchart-staging` and later `swiftchart-production`, verified
TLS and private password file. Use `PGSERVICE`; never passwords in arguments.
On a fresh staging project only, initialize existing `supabase/profiles.sql`
once before paid migrations. This bootstrap is not a sixth paid migration.
Do not replay non-rerunnable bootstrap policies on an existing production DB.

Apply as privileged project postgres, exact order, stopping on the first error:

```bash
export PGSERVICE=swiftchart-staging
psql -X -v ON_ERROR_STOP=1 -f supabase/20261130_paid_plans.sql
psql -X -v ON_ERROR_STOP=1 -f supabase/20261130_payment_api.sql
psql -X -v ON_ERROR_STOP=1 -f supabase/20261130_payment_review.sql
psql -X -v ON_ERROR_STOP=1 -f supabase/20261201_telegram_access.sql
psql -X -v ON_ERROR_STOP=1 -f supabase/20261201_telegram_review.sql
```

Each file is transactional. Record checksums and successes; smoke RPC/RLS as
anon/authenticated/service roles, audited grants and both sweep RPCs. On failure
stop; discard/restore disposable staging only, retaining real payment evidence.

Run two separate supervised processes from the pinned release with exported
staging config and Python 3.12 isolated venvs: install
`backend/requirements.txt` and `bot/requirements.txt` into their respective venvs.
Commands:

```bash
backend/.venv/bin/uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips=127.0.0.1
bot/.venv/bin/python -m bot.main
```

One replica per token. Check empty webhooks and no other consumers. Manual
staging frontend deployment first runs the config generator above, then uses this SHA, staging HTTPS origins, bypass `false`,
payments `true`. Rollback failed startup: stop staging processes, retain sanitized
logs, restore staging configuration; never restart a production bot for rehearsal.

Use fresh unpaid payer/observer users and separate admin. Record screenshot and
HTTP/DB evidence for each item, without tokens/private chat IDs:

1. Both unpaid: every data route 402 with plan_required/checkout_url; every data
   screen redirects; signed-out login→checkout. Account/support reachable. No
   Signals. Supabase outage yields no data/delivery.
2. Payer reserves a **new-plan Basic $9.99 or Pro $19.99 plus exact suffix**. Check quote window, wallet,
   Base 8453 / native USDC. User makes a real self-custody mainnet transfer with ETH
   gas; do not round/reuse an expired quote. Save transaction hash/block time.
   Submit/retry 10s through confirmations; verified payment, paid intent and owner
   profile update once atomically. Resubmit as both users; only intent owner gets
   the selected plan and repeated hash does not extend expiry. No mock receipt or discounted
   price can satisfy this step.
3. Link payer Telegram; connected reply / account loaded desktop+mobile screenshots;
   normal paid signal delivery. Observer gets only
   short checkout reply. Test code reuse/expiry/chat conflict without stealing links.
4. Active Basic gets signals (a separate audited staging-only Basic
   grant is acceptable for this check). Basic→Pro shows fresh 30-day warning;
   active Pro→Basic returns 409.
5. Force **only staging payer** expiry past while status remains active. Before
   sweep: API402, web redirect, no Signals. Then service-role
   `sweep_expired_subscriptions` and `sweep_expired_payment_intents`; expired
   status and one notice per term; rerun no duplicate, old expiry no notice.
   Keep private SQL/actor/time record.
6. On real phones test **MetaMask and Coinbase Wallet** QR/Open in wallet:
   chain 8453, nativeUSDC, recipient and exact integer micro-amount, plus copy
   fallback. Record device/results; browser automation cannot certify handoff.
   Opening the URI does not require another payment.

Report staging URLs, sanitized hash/intent/window, paid/unpaid/expired matrix,
bot modes and screenshots. Any failure: stop rehearsal, stop affected staging
processes, restore staging-only config/entitlement, keep payment evidence and
report. Confirmed transfers cannot be automatically rolled back; a refund needs
separate explicit instruction. Do not advance to Step 6 until staging passes.

### Step 6: APPROVAL — announce

Recount frozen audience; show count and exact dated text, then wait for user's
**yes** (recommended 2–3 days prelaunch). `<TBA>` cannot be sent. Use the admin
command above with approval reference/private persistent ledger only afterwards.
Smoke acknowledgements/claims; stop on first failure. Rollback: stop sending,
preserve ledger and partial/unknown delivery; read messages cannot reliably be
undone. No duplicate retry or follow-up message without reviewed instruction.

### Step 7: APPROVAL — production

First show actual release SHA, domains/project, five migration checksums, backup
path, process names/downtime, user's beneficiary UUID/complimentary Pro days and
all rollbacks. Wait for **yes**. Staging must already pass. Do not infer approval
from time, successful tests or the instruction to use the new plans.

1. Maintain public data behind maintenance during replacement of the old free
   API; pause signal senders during cutover. Inventory all Render/webhook/PM2/
   container consumers, prior release IDs/env/Nginx backups. Compare protected
   strategy/scanner/Forex/signal source before replacing files; stop if different.
   Back up full production DB (auth/public, permissions) using provider restorable
   backup plus privileged dump. Set real private off-repo `BACKUP_DIR` first:

   ```bash
   umask 077
   export PGSERVICE=swiftchart-production
   pg_dump --format=custom --file="$BACKUP_DIR/swiftchart-pre-paid.dump"
   pg_dumpall --roles-only --file="$BACKUP_DIR/swiftchart-roles.sql"
   test -s "$BACKUP_DIR/swiftchart-pre-paid.dump"
   pg_restore --list "$BACKUP_DIR/swiftchart-pre-paid.dump" > "$BACKUP_DIR/contents.txt"
   sha256sum "$BACKUP_DIR/swiftchart-pre-paid.dump" > "$BACKUP_DIR/SHA256SUMS"
   ```

   Confirm provider backup ID, size/checksum and **isolated restore**. Missing
   auth/roles permissions or failed restore means stop and obtain full backup.
   Smoke backup exists/restores. Rollback no migration yet; retain maintenance.
2. Exact old-data check:
   `select subscription_status, count(*) from public.profiles group by 1;`
   Stop on anything outside free/active/expired, including null. Record aggregate
   counts only; never silently remap. Rollback no mutation; report invalid status.
3. Apply five files above with same checksums/order/ON_ERROR_STOP, now production
   PGSERVICE. Verify RLS/RPC/schema reload. On failure file transaction rolls back;
   stop, retain maintenance and prefer reviewed forward fix. Never drop billing
   records. Full restore only offline after reconciling post-backup payments.
4. Set **all manifest env values** in production, frontend flagfalse until ready.
   Back up Nginx include/vhost, generate exact proxy trust, verify HTTPS/TLS,
   `nginx -t` then reload. API stays loopback/firewalled. Smoke two real IPs and
   spoof rejection. Rollback restore prior config only with gate/maintenance
   retained; never weaken trust to pass smoke.
5. Deploy pinned API, then restart Signals under inventoried actual
   supervisors. Stop all old token consumers first. PM2 existing names can use
   `pm2 restart swiftchart-api swiftchart-bot --update-env` after installing pinned
   release/env at their paths. Leave Agent and executor supervisors untouched. Check health,
   startup IP-source log, empty webhooks / one poller, unpaid 401/402. Only then manually
   generate routing config above in a release copy and deploy frontend from this SHA
   with payments `true` / bypass `false` / production origins.
   Smoke login→checkout and loaded account/support. Rollback paused checkout
   **retaining hard gate**, stop unhealthy bot delivery, retain paid API or
   maintenance. Never restore free data or ungated JSON delivery.
6. Via `/admin/payments` authenticated verified admin, grant user's approved
   account complimentary Pro for the approved duration with required launch note.
   Confirm grant reviewed_by and future expiry. No unlogged direct profile write.
   Smoke user's web/API/linkedTelegram. If wrong beneficiary/duration stop,
   preserve audit ID and request reviewed audited correction; never delete audit.
7. New unpaid account blocked on every data screen/API/Signals; granted user
   works. One real **new-plan exact quote** USDC/Base payment activates fresh payer,
   correct owner/expiry/idempotency/linking. Record hash and phone checks. On any
   failure pause checkout, retain hard gate/maintenance, stop affected delivery and
   report. Preserve payment evidence for review; never claim activation on error.

### Step 8: showcase after production checkout works

Repo `OffsetOWS/swiftchart-showcase`, `black-sells` containing `618c86f`. Only after
Step 7 passes set `config/products.ts` pricing.checkoutAvailable=true,
pricing.checkoutUrl to verified live app `/app/upgrade`, siteConfig.publicOrigin
to verified showcase domain. Build, open PR to main with checkout smoke evidence,
merge after production checkout success. Smoke pricing links/canonical origins.
Rollback revert config commit and redeploy prior showcase; paid gates retained.

Final report separates actually live services from local/staging evidence, with
URLs/CI, test counts, sanitized payment/screenshots and remaining phone checks.


## Staging database rehearsal — December 1, 2026

Separate project: `swiftchart-staging`, ref `eshcdicbwisiisfvsgrh`, Ireland.
The existing production project `yuaofhmhsiqitkqxyjcw` was not changed. Initialized
`profiles.sql` once, then applied all five paid migrations in the documented order
from release `716030d8`. All eight public tables have RLS; privileged payment/link/
reminder/grant RPCs deny anon and authenticated execution and allow service_role.

`supabase/tests/staging_smoke.sql` runs synthetic database-only checks against an
isolated staging database, rolling back its fixture users/payments/quotes/grants/
notices. It is not a migration and is never a production command. All 11 checks
passed on managed Postgres 17: quote uniqueness/cooldown, block-time settlement,
intent-owner credit, resubmission/claimants, manual beneficiaries/reviewers,
Basic/Pro/expired/unlinked gates, link reuse/expiry/conflict and once-per-term
notices. Confirmed zero fixture rows remained afterwards. No Telegram sends or
real Base transfers were involved; this does **not** complete the end-to-end test.

The live advisor found the bootstrap timestamp trigger's mutable search path.
The fifth migration now pins it; replay only that idempotent fifth file on this
already-initialized staging project after CI, then rerun the checks. Fresh staging
and production still apply the same five final files in order. The advisor's
remaining authenticated SECURITY DEFINER warning for
`refresh_my_subscription_status()` is intentional: it has no user-ID input and
can only expire the caller's own already-ended term. It cannot grant or extend
access. Existing profile-owner policy init-plan warnings concern performance,
not extra access; retain those policy semantics during launch.

Backend/auth/browser and Signals runtime rehearsal results follow below.
Real payment verification and phone wallet handoffs remain unverified. Keep
production and announcement approval gates closed; simulation is not evidence
that an on-chain transfer succeeded. Agent is excluded by user instruction.


Staging uses a modern Supabase `sb_secret_` backend key in the existing
`SUPABASE_SERVICE_ROLE_KEY` variable. The API and Telegram RPC clients send that
opaque key only in `apikey`; a legacy JWT service-role key also supplies bearer
authorization. Auth user verification always supplies the user's own session JWT.
See [Supabase API key compatibility](https://supabase.com/docs/guides/getting-started/api-keys).
Never put either server-key format into a Vite variable.

No separate staging API configuration or bot tokens were found locally, in other
SwiftChart worktrees, the VPS or Vercel preview settings. With explicit user
permission, two new bots were created: `SwiftChartStagingSignalsBot` and
`SwiftChartStagingAgentBot`. Both tokens were verified with read-only getMe and
stored in private mode600 files outside Git. These are separate from production;
no production webhook or poller was changed. The Agent bot was never started and
is outside the remaining rehearsal and launch scope.

For the current rehearsal only, an isolated local backend may use a temporary
[Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
HTTPS origin, with frontend requests going directly to that API origin and exact
CORS. Record its generated hostname; it changes when restarted and is not a
production endpoint. Stop the tunnel to remove public staging access. Base's
public `https://mainnet.base.org` RPC is acceptable for this small rehearsal;
production requires a configured dedicated provider with adequate rate limits.

### Simulated runtime rehearsal — December 1, 2026

Runtime code was pinned to `150868153df1a22fb8ba8e460617bc8b38288a37` with both
GitHub workflows green. The user chose to simulate access instead of making the
real transfer. The unused Basic quote was cancelled. The staging admin created
an audited 30-day complimentary Basic grant with a required note explicitly
stating that no payment was made or verified. No fake transaction hash, verified
payment, or paid intent was created.

Verified against the separate staging Supabase project, real Auth sessions and
the approved temporary HTTPS tunnel, without auth bypass or mocked HTTP:

- All 37 data routes denied an unpaid account with 402 and a signed-out caller
  with 401; forged forwarding headers did not bypass the trusted client IP.
- Desktop and mobile browser checks redirected all nine data screens for the
  unpaid account, while account and support stayed reachable.
- The complimentary Basic account accessed market data. Paper-trade ownership
  held, and an unpaid admin remained subject to the market-data paywall.
- The actual Signals `/start` handler consumed the account's one-time link and
  replied with Basic and its expiry. A clearly labeled delivery test passed the
  real paid send gate and arrived in that linked staging chat. It was a transport
  test, not a new strategy signal or trade recommendation.
- Forced expiry denied all 37 data routes and prevented a Signals send at the
  live send boundary before the daily sweep. Home and Scan redirected to checkout.
  Two private test-harness route-field/method errors were corrected after restoring
  the staging fixture; the final route walk passed. No product fix was required.
- The daily job swept subscriptions/intents, sent one expiry notice, and sent
  zero on its second run. The staging payer remains expired with Telegram linked.
  Loaded account screenshots were captured at desktop and 390px mobile widths.

Private evidence, test sessions and screenshot files stay outside Git. No legacy
subscriber announcement was sent and no production database, service or frontend
was changed. This is a **partial simulated rehearsal**, not completion of the
real-payment launch gate. Still required: a real new-plan native-USDC/Base transfer
through confirmation/settlement, and MetaMask/Coinbase Wallet handoffs on a real
phone. Permanent production HTTPS API/proxy configuration and approval steps 6/7
remain pending. Do not enable the showcase checkout before production checkout
has actually passed its smoke test.

### Phone attempt cancelled; permanent local previews

The owner reached Basic/Pro checkout and reserved a fresh Basic quote, then chose
not to pay because funds were unavailable. Cancelled only that unpaid quote and
stopped this task's payment watcher and Cloudflare tunnel. The old tunnel returned
530 after shutdown. No hash, block time, verified payment, plan activation or
post-payment signal exists for this attempt. MetaMask/Coinbase prefill was not
confirmed. Keep those fields untested rather than replacing them with simulation.

Local read-only design previews run on `http://127.0.0.1:5276`:
`/app/upgrade`, `/app/account`, `/admin/payments`. They use clearly labeled demo
data, no Supabase credentials, and reject every API write. Their ignored helper
is `.local/ui-preview/start.mjs`; restart with `node .local/ui-preview/start.mjs`
from the permanent checkout. It binds loopback only and is never a deployed build.
The owner can describe edits in chat; editing the source updates the Vite preview.
