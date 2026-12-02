# Manual production HTTPS API setup

Prepared December 1, 2026. These are instructions for the owner, not commands
already run on production. DNS, certificates, Nginx and Vercel remain unchanged.
Perform the production steps only after approving the launch plan in
`DEPLOYMENT.md`. Agent Swift and the executor are outside this launch.

Use **browser → https://api.swiftchart.xyz → Nginx → 127.0.0.1:8000**.
Vercel hosts the frontend and is not an API proxy in this topology. This avoids
guessing Vercel egress ranges. The browser sends the existing Supabase user token
directly to the HTTPS API; exact CORS and all paid API dependencies still apply.

## 1. DNS — owner in Namecheap

Domain List → `swiftchart.xyz` → Manage → Advanced DNS → Host Records:

| Type | Host | Value | TTL |
| --- | --- | --- | --- |
| A | `api` | `13.140.179.82` | 5 minutes / Automatic |

The value above was read from the existing `swiftchart-vps` SSH alias. Recheck
the server IP before saving; if it changed, stop and update this worksheet.
`api.swiftchart.xyz` had no A record at preparation time. Remove a conflicting
record for **api only**, if one exists. Do not change apex/www/showcase records,
nameservers, mail records or add an AAAA record without configured server IPv6.

```bash
dig +short api.swiftchart.xyz A
```

Expected: the VPS IP above. See [Namecheap A records](https://www.namecheap.com/support/knowledgebase/article.aspx/319/2237/how-can-i-set-up-an-a-address-record-for-my-domain/).
DNS rollback: restore the prior api records from a screenshot/export. Do not
redirect users back to an ungated HTTP API.

## 2. Nginx and certificate — owner over SSH

Observed host: Ubuntu 24.04, Nginx real-IP module available, snap installed,
Certbot absent, UFW already allows Nginx Full. Existing vhost is
`/etc/nginx/sites-available/swiftchart`, enabled by a symlink. Do not replace it:
it also routes the separate executor. Add a dedicated API vhost instead.
The provider firewall must also permit inbound TCP 80/443. If DNS resolves but
ACME/HTTPS times out, stop and check that outer firewall before continuing.

First back up Nginx. Retain this path in the private launch record:

```bash
ssh swiftchart-vps
umask 077
DOMAIN_BACKUP="/root/swiftchart-domain-backups/$(date -u +%Y%m%dT%H%M%SZ)"
install -d -m 700 "$DOMAIN_BACKUP"
cp -a /etc/nginx "$DOMAIN_BACKUP/nginx"
nginx -T > "$DOMAIN_BACKUP/nginx-before.txt" 2>&1
```

From the permanent local payments checkout, copy the two prepared templates:

```bash
scp config/nginx/swiftchart-api-http.conf swiftchart-vps:/root/swiftchart-api-http.conf
scp config/nginx/swiftchart-api-https.conf swiftchart-vps:/root/swiftchart-api-https.conf
```

Back on the VPS, install the maintenance-only bootstrap and issue a certificate.
The Certbot command prompts for your monitored email and agreement; complete
those yourself. No private key is copied into Git or Vercel.

```bash
install -d -m 755 /var/www/swiftchart-acme/.well-known/acme-challenge
install -m 644 /root/swiftchart-api-http.conf /etc/nginx/sites-available/swiftchart-api
ln -s /etc/nginx/sites-available/swiftchart-api /etc/nginx/sites-enabled/swiftchart-api
nginx -t
systemctl reload nginx
snap install --classic certbot
/snap/bin/certbot certonly --webroot -w /var/www/swiftchart-acme -d api.swiftchart.xyz
```

If the new vhost name/symlink already exists, stop and compare it instead of
overwriting. On a failed command, stop before the next command; never reload a
failed Nginx configuration. See [Certbot instructions](https://certbot.eff.org/instructions?ws=nginx&os=snap).

Only after the production database/env/paid API deployment and loopback 401/402
smoke in the approved runbook, activate HTTPS proxying:

```bash
install -m 644 /root/swiftchart-api-https.conf /etc/nginx/sites-available/swiftchart-api
nginx -t
systemctl reload nginx
install -d -m 755 /etc/letsencrypt/renewal-hooks/deploy
cat > /etc/letsencrypt/renewal-hooks/deploy/swiftchart-nginx <<'SH'
#!/bin/sh
set -eu
/usr/sbin/nginx -t
/bin/systemctl reload nginx
SH
chmod 750 /etc/letsencrypt/renewal-hooks/deploy/swiftchart-nginx
/snap/bin/certbot renew --dry-run
```

The deploy hook reloads Nginx after successful real renewals so workers serve the
new certificate. Run the hook once yourself after installation to verify it;
Certbot's normal dry-run does not execute deploy hooks.

The API must listen on loopback, with Uvicorn arguments
`--host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips=127.0.0.1`.
Nginx trusts only its loopback peer and replaces forwarding headers. Do not set
`forwarded-allow-ips=*`, trust all Vercel/cloud ranges, or use incoming XFF as the
rate-limit key. See [Nginx real IP](https://nginx.org/en/docs/http/ngx_http_realip_module.html).

API production environment: `APP_BASE_URL=https://swiftchart.xyz` and
`FRONTEND_ORIGINS=https://swiftchart.xyz`. Set all other private manifest values
from the approved runbook. If the app domain changes, use its actual origin in
both values; never add credentialed wildcard CORS. Do not restart Agent/executor.

Nginx rollback after a failed smoke: restore the maintenance bootstrap for this
new hostname, test, reload, and retain the certificate/backup for inspection.
Do not restore a public free-data path. Leave the existing executor vhost alone.

## 3. Vercel — owner in project swiftchart

Settings → Environment Variables → **Production**, set:

| Variable | Value |
| --- | --- |
| `VITE_API_BASE` | `https://api.swiftchart.xyz` |
| `API_ORIGIN` | `https://api.swiftchart.xyz` |
| `API_TRANSPORT` | `direct` |
| `VITE_PRODUCTION_APP_URL` | `https://swiftchart.xyz` |
| `VITE_DEV_AUTH_BYPASS` | `false` |
| `VITE_PAYMENTS_ENABLED` | `false` until the API/Signals cutover passes; `true` for final approved deployment |

Also set matching **public production** Supabase URL/key, support URL and Signals
bot URL from the runbook. No secret/service-role/bot key belongs in any Vite value.
Changing variables affects a new deployment, not the already-built frontend.
See [Vercel environment variables](https://vercel.com/docs/environment-variables/managing-environment-variables).

After production approval, use a disposable release copy of the exact green SHA,
generate its routing configuration, link the verified project, then deploy:

```bash
API_ORIGIN=https://api.swiftchart.xyz API_TRANSPORT=direct node scripts/generate_vercel_config.mjs
npx vercel link --scope offsetows-projects --project swiftchart
npx vercel --prod --scope offsetows-projects --build-env SWIFTCHART_RELEASE_SHA=APPROVED_GREEN_SHA
```

Replace `APPROVED_GREEN_SHA` with the reviewed full commit SHA. Inspect
`.vercel/project.json`: the project must be
`prj_ISXZ98mUW2ymsbiBvIKfLIWNDeog`. Stop on a mismatch. Do not use the old
`scripts/deploy_frontend.sh`, whose branch policy is for main/mobile releases.
The generated direct-mode config has only the SPA fallback, no external API or
health rewrite. Keep automatic `feat/payments` deployment disabled. Do not run
the generator in the clean Git checkout; its release-copy output is intentional.

Vercel rollback: deploy the same hard-gated release with payments false or show
maintenance. Do not promote the previous free-app build. Preserve the prior
deployment ID and the newly active paid backend.

## 4. Smoke before advertising checkout

- Valid certificate and `https://api.swiftchart.xyz/health` succeeds.
- Signed-out data request returns 401; an authenticated unpaid account returns
  402 with the checkout URL; an audited active account works.
- Browser requests go to the HTTPS API hostname, with no mixed content/CORS
  errors. Account, support and checkout load at the app origin.
- Phone cellular and another client produce distinct real client IPs. Spoofed
  `X-Forwarded-For`/`X-Real-IP` cannot change an Internet client's rate-limit key.
- API data responses stay private/no-store. Only one Signals poller is running.

Any failure stops launch; use the maintenance rollback for that step. The phone
rehearsal was cancelled without payment, so no real hash, block time or settlement
success can be claimed. Wallet prefill remains unconfirmed.

## Release integration still required

Read-only inspection found API running from `c510294c...` and Signals running from
`255351c5...`. The payments branch differs in protected Forex/scanner/formatter
files. Do **not** install this older complete repository snapshot over those
services. Preserve each deployed strategy/signal baseline, integrate only the
reviewed payment/access changes into release candidates, rerun tests and inspect
the protected-file comparison before requesting final deployment approval.
