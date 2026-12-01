# Announcement and production review

Prepared December 1, 2026. No announcement, production database migration, DNS,
Nginx, certificate, Vercel variable, service restart or production deploy has been
performed. Approval for an announcement and approval for production are separate.

## Announcement dry-run

Read-only refresh of the existing production subscriber state: **31 unique
recipients; 0 sent**. Private audience IDs are outside Git. Default dry-run:

```json
{"dry_run":true,"recipient_count":31,"message":"SwiftChart is moving to paid plans  <TBA>.","campaign":"paid-plans-migration-v1"}
```

The launch date is still unchosen. `<TBA>` must not be sent. Once the owner supplies
the date, show the final dated text and current recipient count, obtain explicit
send approval, then run the authenticated administrator command with a durable
pre-send ledger. Recommended timing remains 2–3 days before launch. Stop on any
failed/ambiguous send and preserve the ledger; no automatic duplicate retries.

## Scope and rehearsal evidence

- Launch scope: web app, data API and Telegram Signals. Agent Swift is **excluded
  from launch**, not merely marked untested. Do not start/restart/deploy it or the
  separate background worker/executor.
- Basic $9.99 and Pro $19.99, each 30 days plus exact quote suffix. Existing Pro
  marketing copy still mentions Agent Swift; revise that offer before publishing
  if Pro will be sold while Agent is excluded. Do not advertise an unavailable
  benefit as delivered.
- Audited complimentary Basic simulation passed Auth, paid API access, actual
  Telegram linking/test delivery and expiry removal. All 37 data routes denied
  expired access; the daily expiry notice was sent once across two runs.
- The owner declined the real phone payment. Its quote is cancelled, watcher and
  tunnel stopped, and the public tunnel is offline. No transaction hash, block
  time or verified settlement exists. Wallet-prefill behavior is unconfirmed.

## Before final production execution approval

1. Preserve deployed API baseline `c510294c3e5abe35c3c4cfa9ca77720ba1371693` and
   Signals baseline `255351c58c9db37583c42565ab73231c69ce3163`. Resolve the payment
   integration against each without changing strategy, Forex scanner, formatter
   or signal decisions. The payments snapshot differs in protected files and
   must not be copied over those releases wholesale. Review the integration and
   rerun CI before presenting its final release SHA for deployment approval.
2. Confirm the owner's **production** beneficiary UUID and a 30-day complimentary
   Pro term (or the owner's explicitly chosen duration), admin UUIDs, admin chat,
   payment wallet, support URL, bot identity and private secret references.
3. Use the [exact manual domain worksheet](production-domain.md): owner creates
   `api.swiftchart.xyz` A record, sets up Nginx/ACME/TLS and Vercel's direct HTTPS
   API variables after approval. No guessed Vercel egress trust.
4. The real transfer and phone handoffs are still unverified; show that fact in
   the approval request. The owner can resume the real rehearsal later; never
   label the complimentary simulation as a payment success.

## Ordered production cutover to approve once preflight is ready

1. Record previous deployments/process paths/env references; pause affected paid
   delivery/data behind maintenance. Back up production auth/public/permissions,
   verify the backup exists and perform an isolated restore. Stop if incomplete.
2. Run `select subscription_status, count(*) from public.profiles group by 1;`.
   Stop on any status other than free/active/expired, including null.
3. Apply the five transactional migrations below in order. Verify RLS, service-role
   RPC privileges and audit constraints. Never erase billing evidence on rollback.
4. Set the complete private production environment manifest in `DEPLOYMENT.md`.
   Owner follows DNS/Nginx/Vercel worksheet. Leave checkout flag false until paid
   backend and Signals pass smoke. Keep API loopback-only and normalize the real
   client IP in Nginx; Uvicorn trusts only 127.0.0.1.
5. Deploy the reviewed per-service integrations. Restart only `swiftchart-api`
   and `swiftchart-bot`, one polling consumer for the Signals token. Verify health,
   signed-out 401, unpaid 402, paid entitlement and fail-closed delivery. Activate
   the HTTPS API vhost only after these checks.
6. Owner deploys the verified Vercel project from the approved green source with
   `VITE_API_BASE=https://api.swiftchart.xyz`, `API_TRANSPORT=direct`, payments true
   and bypass false. Verify release SHA, HTTPS/CORS and all unpaid-screen redirects.
7. Through `/admin/payments`, grant the confirmed owner complimentary Pro with a
   required launch note. Verify beneficiary, reviewed_by, future expiry and access.
8. Smoke new unpaid account, owner access, linked Signals and expiry. A real exact
   native-USDC/Base activation remains a real-money check, not satisfied by the
   simulated grant. Stop/pause checkout on failure; retain paid gates/maintenance.
9. Only after production checkout actually works, update/build/PR the separate
   showcase branch and merge its checkout link change.

### Migration checksums (SHA-256)

| Order / file | Checksum |
| --- | --- |
| 1 · `20261130_paid_plans.sql` | `64da94ddde6469320d181d2b3e354e3906054ecfafee74f49ab7c5ef586f1a27` |
| 2 · `20261130_payment_api.sql` | `139ab608e182c6866bc8b66f2202de00c27f3c7c33539c1529c95bd15d932a30` |
| 3 · `20261130_payment_review.sql` | `466fd9b9d2b6c563927da7e7eeaa06ce1cd2100ac4c10bfc187f585c250dfdb4` |
| 4 · `20261201_telegram_access.sql` | `fbe1ee0d83aa06dffb6e4e6a1af8d67da2f4e5179ccda3c6b093ef76cfe8087e` |
| 5 · `20261201_telegram_review.sql` | `41eed329a7c4bc6892134d6b6689318ec917bc83881f7d8b16954b5e6a5ca69a` |

Exact commands, every environment variable, per-step smoke checks and maintenance
rollbacks remain in `DEPLOYMENT.md`. Before any execution, show the final green
integration SHA, backup location, domain worksheet, dated announcement, confirmed
beneficiary/duration and remaining unverified checks, then wait for the owner.
