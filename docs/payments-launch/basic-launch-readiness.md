# Basic-only payment release

This is the current runbook for `launch/paid-plans` and branches cut from it.
It supersedes the earlier staged `feat/payments` worksheets. Nothing here is
permission to change production. Obtain owner approval before DNS, server
changes, deployment, migrations or any real-USDC payment. Do not deploy the old
August agent bot, `variational_rewards/` or `mql5/`. Pro remains disabled.

## 1. Inputs and DNS (owner)

Required inputs: `API_DOMAIN` (hostname only), the **Contabo** VPS public IPv4
and SSH target, exact frontend origins, a private frozen crypto SQLite backup
with at least 40,000 trades and 1,000,000 reviews, and a directory with at least
45 captured `*_4h.json` candle markets. Do not reuse an old server IP from earlier
launch notes. The owner must also provide a separate non-production Supabase
project and Signals bot for rehearsal; never reuse a production bot token.

The owner selected `API_DOMAIN=api.swiftchart.xyz`,
`FRONTEND_ORIGINS=https://swiftchart.xyz` and `APP_BASE_URL=https://swiftchart.xyz`.
Namecheap DNS: host `api`; confirm the current `swiftchart-vps` public IPv4 before
saving. No `www`, Vercel deployment URL or preview origin is allowed for this launch.

Add exactly this DNS record after approval:

| Type | Name | Value | TTL |
|---|---|---|---|
| A | the full `API_DOMAIN` (or its relative label in your DNS zone) | the Contabo VPS public IPv4 supplied by the owner | 300 seconds |

Do not add AAAA unless that VPS has verified IPv6 and nginx listens on it.
Use DNS-only mode so the verified topology is browser → nginx → Uvicorn.
Check `dig +short A "$API_DOMAIN"` from outside the VPS before TLS issuance.

## 2. HTTPS and raw-port isolation (owner, after release approval)

Use nginx plus Certbot automatic renewal. Keep the existing process manager,
database paths and unrelated virtual hosts; do not replace executor or Forex
configuration. Inspect the saved nginx and service configuration first. Store
those backups outside Git, owner-only. This is a dedicated API vhost.

Set `API_DOMAIN` to the approved hostname and `UVICORN_PORT` to the actual
Uvicorn port in your shell (no secrets). From the exact approved checkout:

```bash
set -eu
umask 077
private_config_dir=$(mktemp -d)
export API_DOMAIN UVICORN_PORT
python3 scripts/render_paid_api_nginx.py --mode http --output "$private_config_dir/bootstrap.conf"
python3 scripts/render_paid_api_nginx.py --mode https --output "$private_config_dir/api.conf"
```

The renderer changes only the hostname and port and preserves nginx variables.
Copy the rendered files to an owner-only staging directory on the Contabo VPS.
Install nginx and Certbot using that host's supported package manager only after
approval. With nginx enabled and ports 80/443 allowed at both host and Contabo
firewalls, the owner runs on the VPS:

```bash
sudo install -d -m 0755 /var/www/swiftchart-acme
sudo install -m 0644 "$private_config_dir/bootstrap.conf" /etc/nginx/sites-available/swiftchart-paid-api
sudo ln -s /etc/nginx/sites-available/swiftchart-paid-api /etc/nginx/sites-enabled/swiftchart-paid-api
sudo nginx -t
sudo systemctl reload nginx
sudo certbot certonly --webroot -w /var/www/swiftchart-acme \
  --domain "$API_DOMAIN" --email "$TLS_EMAIL" --agree-tos --non-interactive
```

The owner chooses `TLS_EMAIL` and accepts the certificate terms. The bootstrap
serves ACME only and returns 503 for all app requests. After the paid backend has
passed its loopback checks, install the rendered TLS vhost:

```bash
sudo install -m 0644 "$private_config_dir/api.conf" /etc/nginx/sites-available/swiftchart-paid-api
sudo nginx -t
sudo systemctl reload nginx
sudo install -d /etc/letsencrypt/renewal-hooks/deploy
printf '%s\n' '#!/bin/sh' 'nginx -t && systemctl reload nginx' | sudo tee /etc/letsencrypt/renewal-hooks/deploy/swiftchart-nginx >/dev/null
sudo chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/swiftchart-nginx
sudo certbot renew --dry-run
sudo systemctl list-timers --all | grep certbot
```

Confirm the installed Certbot renewal timer is enabled (package installations
usually use `certbot.timer`; snap installations use the snap renewal timer).
Do not activate TLS proxying if any preceding step failed. Certbot reference:
<https://certbot.eff.org/instructions?ws=nginx&os=snap>.

The API command must bind loopback and trust only nginx:

```bash
backend/.venv/bin/uvicorn app.main:app --app-dir backend \
  --host 127.0.0.1 --port "$UVICORN_PORT" \
  --proxy-headers --forwarded-allow-ips=127.0.0.1
```

Update the existing API service command rather than starting a second scanner.
The server's owner-only environment file must be loaded by the existing service
manager for both API and Signals. For systemd, use
`EnvironmentFile=/etc/swiftchart/payments.env`. For PM2, preserve the existing
launcher and source the same file before `exec`; never serialize secrets into
the tracked process configuration. File owner root/service owner, mode 0600;
parent mode 0700. Reload/restart only after explicit approval and a backup.

At the host and Contabo firewall, deny the Uvicorn port publicly, including IPv6.
Keep SSH open. On a host already using UFW, inspect `ufw status numbered`, remove
any public allow for the raw port, then insert a deny before broader allows:

```bash
sudo ufw insert 1 deny "$UVICORN_PORT/tcp"
sudo ss -lntp
```

Confirm Uvicorn listens only on `127.0.0.1`, and an external connection to the VPS
raw port fails. Inspect existing nginx vhosts: remove any legacy raw-IP/HTTP
`/api` proxy path so callers cannot bypass this HTTPS ingress. Preserve unrelated
routes and back up the exact affected vhost first. No `/internal/` or executor
route is exposed by the dedicated API template.

nginx replaces client-supplied X-Forwarded-For and X-Real-IP with the real peer.
Uvicorn trusts only loopback. Vercel is not a proxy hop; leave
`VERCEL_TRUSTED_PROXY_CIDRS` empty. Never trust `*`, all cloud CIDRs, or arbitrary
incoming forwarding headers. Production CORS accepts only the exact HTTPS
origins supplied in `FRONTEND_ORIGINS`; wildcard, HTTP and IP origins fail startup.

Rollback: return the dedicated API vhost to the ACME/503 bootstrap and reload
only after `nginx -t`. Keep the raw port closed. Restore the previous hard-gated
API/service configuration only if it passes the release gate; otherwise retain
maintenance. Never roll back to an unprotected free-data API.

## 3. Private server environment

Copy `.env.example` to `/etc/swiftchart/payments.env` on the VPS with mode 0600.
Fill values there, never in Git, shell history, Vercel public variables or chat.
The application needs a receiving address only; **no wallet seed or private key**.

| Variable | Processes | Value and source |
|---|---|---|
| `ENVIRONMENT` | API | `production`; selects strict HTTPS CORS validation |
| `DATABASE_URL` | API + Signals | Preserve the existing canonical SQLite path; not the Supabase URL |
| `FRONTEND_ORIGINS` | API | Exact comma-separated HTTPS Vercel/custom site origins; no paths, slash suffix, regex or wildcard |
| `SUPABASE_URL` | API + Signals | Project URL from that environment's Supabase Connect dialog |
| `SUPABASE_ANON_KEY` | API | Publishable/legacy anon project key, used with user tokens for Auth verification |
| `SUPABASE_SERVICE_ROLE_KEY` | API + Signals | Backend secret/legacy service-role key from Supabase API keys; never a VITE value |
| `ADMIN_USER_IDS` | API | Comma-separated owner-approved Supabase Auth user UUIDs; no email or hardcoded bypass |
| `PAYMENT_WALLET` | API | Owner-controlled self-custody Base receiving address; confirm independently |
| `BASE_RPC_URL` | API | Private HTTPS Base mainnet JSON-RPC URL from your provider; never print provider keys |
| `BASE_USDC_ADDRESS` | API | Native Base USDC: `0x833589fcd6edb6e08f4c7c32d4f71b54bda02913`; confirm with Circle |
| `BASE_MIN_CONFIRMATIONS` | API | Owner-approved confirmation threshold, current default `3` |
| `PAYMENTS_USER_RATE_LIMIT_PER_MINUTE` | API | Current default `30` authenticated payment requests/minute |
| `PAYMENTS_IP_RATE_LIMIT_PER_MINUTE` | API | Current default `60` payment requests/minute per real client IP |
| `PAYMENTS_REQUEST_TIMEOUT_SECONDS` | API + Signals | Supabase/payment I/O timeout; current default `10` |
| `API_RATE_LIMIT_PER_MINUTE` | API | In-memory data limiter, current default `240` per verified user/path/minute (IP before verification) |
| `SCANNER_RATE_LIMIT_PER_MINUTE` | API | In-memory scan limiter, current default `120` per verified user/path/minute (IP before verification) |
| `PRO_PLAN_ENABLED` | API + Signals | **`false`**; no Pro quotes, Pro manual approvals or complimentary Pro grants |
| `APP_BASE_URL` | API + Signals | Public HTTPS app origin; checkout/link/renewal denial URL source |
| `TELEGRAM_BOT_USERNAME` | API + Signals | Signals username from BotFather, without `@`; matches token below |
| `TELEGRAM_BOT_TOKEN` | Signals + API alert sender | Signals token from BotFather; unique per environment |
| `TELEGRAM_DELIVERY_MODE` | Signals | **`polling`**; startup deletes old webhook and verifies it is empty |
| `TELEGRAM_WEBHOOK_URL` / `TELEGRAM_WEBHOOK_SECRET` | Signals | Empty: webhook mode is disabled; never start a second poller with the same token |
| `ADMIN_TELEGRAM_CHAT_ID` | API + Signals | Owner's numeric private admin chat ID; owner must start the bot first; access failure alerts are throttled |
| `ALERTS_ENABLED` | Signals | `true` for intended release; every send still checks the linked active plan |
| `BOT_STATE_PATH` | Signals | Preserve private existing state path; JSON subscriber membership grants no paid entitlement |
| `ALERTS_RUN_SECRET` | Existing scheduler | Preserve existing secret if the scheduler uses it; not a customer/admin login key |
| `INTERNAL_API_SECRET` / `AGENT_INTERNAL_API_TOKEN` | Existing internal integrations | Preserve current values and isolation; not frontend keys; do not start/deploy Agent Swift |
| `VERCEL_TRUSTED_PROXY_CIDRS` | Optional legacy proxy renderer | Empty in direct topology |
| `ADMIN_ACCESS_TOKEN` | One-time announcement only | Short-lived signed-in admin user session; not a server service-role key; unnecessary for normal API/bot startup |

Preserve all existing strategy, exchange, lifecycle, execution and Forex settings.
Set archive/outcome release features as required by `docs/crypto_release_gate.md`;
do not use this task to alter the audited trading rules. The Signals daily worker
runs both expiry sweeps and one-per-term reminders. Entitlement is checked live,
so expiry blocks access before the daily sweep runs.

HTTP data entitlement refreshes use one process-wide keep-alive pool. Each
cache key is the SHA-256 digest of the bearer, never the bearer itself. A grant
lasts at most 60 seconds and ends sooner at the subscription or JWT expiry;
negative decisions last 10 seconds. Concurrent requests share one refresh.
Every refresh calls Supabase Auth (including its session lookup), then reads
the authoritative profile. There is no stale-grant fallback after refresh
failure. Session-less custom JWTs cannot grant data access. Sign-out/session
revocation and profile changes are observed on the next refresh, within 60
seconds; a missing bearer or an expired JWT is denied immediately. Successful
settlement, manual approval and complimentary grants invalidate that user's
cached profile in this process. Each API worker has its own bounded cache.

Checkout/admin/account operations use the same HTTP pool but validate Auth on
every request. The Supabase `consume_payment_rate_limit` RPC is called only on
`/api/payments/*`. Data polling uses the in-memory limiter: cached verified users
have individual buckets, while unknown tokens use the existing peer-IP bucket.
Rotating forged tokens cannot create independent authenticated buckets.

Circle source: <https://developers.circle.com/stablecoins/usdc-contract-addresses>.

## 4. Supabase migration order and owner commands

Fresh local/PGlite fixtures first load `supabase/profiles.sql` with Supabase Auth
roles/schema emulated. A real existing Supabase project must already have the
profiles table and real Auth schema; do not replace existing profiles. Payment
application order is exactly:

1. `supabase/20261130_paid_plans.sql`
2. `supabase/20261130_payment_api.sql`
3. `supabase/20261130_payment_review.sql`
4. `supabase/20261201_telegram_access.sql`
5. `supabase/20261201_telegram_review.sql`

SQL tests create isolated, fresh PostgreSQL/PGlite databases. They test real
constraints, RLS, service-only RPCs, atomic activation, ownership, idempotency,
expired quotes, Telegram links and reminders. Run all three:

```bash
node supabase/tests/paid_plans.test.mjs "$PGLITE_MODULE"
node supabase/tests/payment_api.test.mjs "$PGLITE_MODULE"
node supabase/tests/telegram_access.test.mjs "$PGLITE_MODULE"
```

Production commands below are **owner-run only after explicit approval**. Create
an owner-only libpq service file (`PGSERVICEFILE`) and password file (`PGPASSFILE`)
from Supabase Connect's direct/session-pooler database settings; use SSL and the
database-owner/postgres user. Service name: `swiftchart-prod`. Never pass a
credential-bearing URL on the command line. Use the exact tested release SHA.

```bash
set -eu
umask 077
test "$(git rev-parse HEAD)" = "$release_sha"
test -z "$(git status --porcelain)"
test -f "$PGSERVICEFILE"
test -f "$PGPASSFILE"
pg_dump --dbname='service=swiftchart-prod' --format=custom --file="$private_backup_file"
test -s "$private_backup_file"
pg_restore --list "$private_backup_file" > "$private_backup_file.list"
psql -X 'service=swiftchart-prod' -v ON_ERROR_STOP=1 \
  -c 'select subscription_status, count(*) from public.profiles group by 1;'
```

Stop if any status other than `free`, `active`, `expired` appears, or any is null.
The backup must also be restorable to a disposable database before continuing.
Use a maintenance window; each migration has its own transaction and lock timeout.
The owner then runs, stopping at the first failure:

```bash
for migration in \
  supabase/20261130_paid_plans.sql \
  supabase/20261130_payment_api.sql \
  supabase/20261130_payment_review.sql \
  supabase/20261201_telegram_access.sql \
  supabase/20261201_telegram_review.sql
do
  psql -X 'service=swiftchart-prod' -v ON_ERROR_STOP=1 -f "$migration"
done
psql -X 'service=swiftchart-prod' -v ON_ERROR_STOP=1 \
  -c "select public.telegram_has_access('0','signals') as invalid_chat_has_access;"
```

The invalid chat check must return false. Run `supabase/tests/staging_smoke.sql`
against the separate staging project, where its disposable records roll back.
Run Supabase Database/Security Advisors afterwards and
confirm service-role-only execute permissions. Do not validate legacy NOT VALID
constraints until the old-row audits in `supabase/README.md` are clean.
If a migration fails, that file rolls back. Stop, retain maintenance and the
backup, and inspect before retrying. Do not blindly drop tables or restore over
post-backup payments; restoration requires separate approval and reconciliation.

## 5. Vercel values (owner sets; never set by this task)

| Variable | Value |
|---|---|
| `VITE_PAYMENTS_ENABLED` | `true`, only after backend/DB/rehearsal gates pass |
| `VITE_PRO_PLAN_ENABLED` | **`false`** |
| `VITE_API_BASE` | `https://<API_DOMAIN>` |
| `SWIFTCHART_BACKEND_ORIGIN` | The identical `https://<API_DOMAIN>` |
| `API_TRANSPORT` | `direct` |
| `VITE_DEV_AUTH_BYPASS` | **`false`** |
| `VITE_SUPABASE_URL` | Public URL of the matching environment's Supabase project |
| `VITE_SUPABASE_ANON_KEY` | That project's publishable/legacy anon key only |
| `VITE_SUPPORT_URL` | Approved HTTPS Telegram or `mailto:` support address; blank hides support |
| `VITE_TELEGRAM_BOT_URL` | `https://t.me/<SignalsBotUsername>` |
| `VITE_PRODUCTION_APP_URL` | `<app origin>/app/home` |
| `VITE_PUBLIC_SITE_URL` | Approved public site origin |
| `VITE_FOREX_ENABLED` | Preserve the launch setting, currently `false` |

`API_ORIGIN` is a legacy alias for `SWIFTCHART_BACKEND_ORIGIN`; omit it or set it
identically. Production builds reject mismatched origins, HTTP/IP API targets,
missing auth, auth bypass or Pro enabled. Automatic Git deployment stays disabled
for every branch. Do not put the Supabase service key, RPC key or bot token here.

The frontend deployment helper also refuses to contact Vercel until the owner
sets `APPROVED_RELEASE_SHA` to the exact approved commit and supplies a valid
`RELEASE_SOAK_REPORT`. These are local invocation inputs, not VITE variables.

Transport audit: public API routing in `vercel.ts`, its optional config generator,
the frontend build validator and production env template all use the HTTPS
origin from env. The obsolete literal VPS address was removed from the old DNS
worksheet. `http://localhost` development instructions, test fixtures, nginx's
loopback upstream and the current agent's **private** loopback-only internal API
are intentional HTTP uses; they are not public API origins. The Signals bot
imports backend services and talks to Supabase over its configured project URL;
it has no hardcoded public VPS endpoint. `EXECUTION_PUBLIC_ORIGIN` in the separate
executor documentation must be HTTPS if that service is ever exposed; this
payment release does not expose or redeploy it.

## 6. Exact-candidate offline gate and preparation

Commit source first, run all backend/bot/agent/SQL/frontend/browser tests, then
scan tracked source and payload for secrets and raw server addresses. Keep logs,
DBs, candle snapshots and recipient evidence in a new owner-only directory
**outside Git**. Do not log server env contents. Follow
`docs/crypto_release_gate.md` without a short-run substitution:

```bash
release_sha=$(git rev-parse HEAD)
export SWIFTCHART_TEST_PGLITE="$PGLITE_MODULE"
python scripts/check_stage1.py
python scripts/check_staged_security.py --tracked
gitleaks dir --redact=100 --no-banner --config .gitleaks.toml .
python scripts/crypto_soak.py --database "$private_frozen_db" \
  --candles "$private_candles_dir" --output "$new_private_soak_directory" \
  --agent-questions 100 --agent-forex-fixtures "$private_forex_fixtures"
python -m scripts.final_phase_pack --ref "$release_sha" --output "$payload" \
  --soak-report "$new_private_soak_directory/report.json"
```

The current packer includes the **current** `agent/` source and consequently
requires its existing 100 offline factual question check and private captured
Forex chart fixtures. This runs no bot or model provider and does not authorize
an Agent deployment. Do not remove that packer check for this Basic launch.
Missing DB/candles/fixtures or a failed report blocks packing/deployment.

Extract the payload into a new private directory and run the same receipt
validation used by backend preparation (`scripts.final_phase_admin.require_soak`).
Then, after deployment approval only, the existing release preparation must run
its full baseline/process checks on the server. Never call `activate`, `schema`
or a restart as a substitute for preparation. The report must match the exact
SHA/fingerprint, cover 900 seconds after readiness and be no more than 72 hours
old. Any source change requires a new committed candidate and a new soak.

## 7. Staging rehearsal and launch stop points

Use separate staging credentials and an owner-controlled wallet. First run all
offline/browser tests. Then on staging: real sign-up → unpaid data 402/redirects
→ Basic quote → independently inspect Base/native USDC/recipient/exact six-decimal
amount → **stop for real-USDC approval** → owner sends → record public tx hash,
block time, confirmations, verified row, paid intent and 30-day profile → link
Signals via the one-time code → receive one authorized test signal → expire only
the disposable staging profile → API/web/Signals denied immediately → renew with
a new quote and separately approved payment → access and delivery restored.

Do not claim mocked receipts prove settlement, real sign-up or Telegram delivery.
Base Sepolia is rejected by the production verifier; this code is Base mainnet
only. The quote is 9.99 plus its random exact suffix; sending exactly 9.99 will
not auto-activate. Test MetaMask and Coinbase Wallet deep links on a real phone:
Base (8453), native USDC, recipient and exact amount must prefill correctly.
Record screenshots without tokens, keys, seed phrases or other private data.

After a passed rehearsal and fresh soak, show the owner the exact SHA, backup,
migration order, env manifest, nginx/firewall change and smoke/rollback plan.
Wait for production approval. Backend and Signals first, paid frontend last.
Verify a new unpaid account is blocked on every data route/screen, the admin
action is allowlisted only, active Basic works, Pro checkout returns a denial,
expired users receive no signal including TP hits, and TLS renewal works.
On failure stop and use the relevant maintenance rollback above; do not reopen
free access or automatically try another deploy. Announcements require separate
approval and are not part of enabling checkout.
