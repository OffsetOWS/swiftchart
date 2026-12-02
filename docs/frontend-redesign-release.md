# Frontend redesign release

Base: `4d463eb5e578acc52601560b2756d0f164eeebcf`, cut as `release/redesign`.
The diff from main is the terminal frontend redesign, Forex hidden, with no paid
entitlement dependency, payment checkout or backend change. Commerce routes stay
disabled. Never merge `launch/paid-plans` or PR #19 as part of this release.

## Owner approval and boundaries

On 2 December 2026 the owner explicitly approved:

> This is a frontend-only Vercel deploy. The backend, bot and database don't change.
> I approve deploying it without the backend soak, because the soak tests the backend
> and the backend isn't changing. Record that approval in the PR.

This exception applies only to this frontend artifact. Payment/backend releases
still require the full exact-candidate soak in `docs/crypto_release_gate.md`.
The deploy helper refuses changed paths outside the frontend, its deploy helper
and this release note relative to the unchanged backend/main baseline `c510294c`.
No server, bot, database, DNS, global Vercel environment or protection settings are changed.

Preview first. Keep Vercel Authentication enabled and never publish a protection
bypass URL. The owner reviews the protected preview on their phone; production
promotion is authorized only by a subsequent **"ship it"** message. Keep both
payment branches unchanged until the redesign merges. Rebase them afterward,
without resuming payment implementation before the owner says to.

## Configuration and commands

Use the existing `swiftchart` Vercel project and its existing live API origin.
Read configuration into an owner-only directory outside the repository. Public
Auth URL/anon key must match production; no service-role key enters the bundle.
The helper supplies these per deployment, without modifying project environments:

```text
VITE_PAYMENTS_ENABLED=false
VITE_FOREX_ENABLED=false
VITE_DEV_AUTH_BYPASS=false
VITE_API_BASE=
SWIFTCHART_BACKEND_ORIGIN=<unchanged existing production proxy origin>
```

From a clean committed `release/redesign`, after loading the private configuration:

```bash
bash scripts/deploy_frontend.sh preview
```

`.vercelignore` uploads only the frontend and routing configuration. Git deploys
remain disabled in `vercel.ts`. The preview preserves `/api/*` and `/health`
rewrites to the live backend. No production alias is touched by preview mode.
Verify unauthenticated preview requests require Vercel login, then inspect the UI
through the owner's authenticated browser. Use read-only GETs for live checks;
do not press live scan/Take Trade or send account/profile writes during automation.

Only after "ship it", merge the approved redesign PR and promote its reviewed
artifact with the approved SHA and URL from the unchanged `release/redesign`
checkout. Main's merge-commit SHA may differ; the promoted artifact must remain
the exact preview the owner reviewed. Source edits after review require a new
preview and review before production promotion.

```bash
APPROVED_FRONTEND_PRODUCTION_SHA=<approved-sha> \
  bash scripts/deploy_frontend.sh production <reviewed-preview-url>
```

Production mode verifies project/SHA, promotes the reviewed artifact and verifies
`https://swiftchart.xyz/release.json`. Roll back a frontend-only production failure
by restoring the previously recorded deployment's production aliases; never run
backend rollback/schema scripts. That action requires production approval.

## Live API compatibility

Read-only checks against production identified:

- Scan response provides `ideas`, `pending_setups`, scan stats and refresh times;
  a valid empty list remains an empty list, never demo signals.
  The market-wide regime score can be null after a completed scan; display an
  unavailable read rather than claiming this is the first scan or a neutral score.
- Active trades/history can time out for larger responses. Each feed now updates
  independently so a slow optional request cannot hold Home or the BTC ticker.
  Existing signals remain visible during a refresh failure.
- `/api/public/recent-outcomes` returns 404. Recent outcomes continue to come from
  the existing `/api/trade-history` feed, and the section hides when unavailable.
- History results may have null gross/net R and cost fields. Unknown R stays a
  dash; the before-cost tape prefers reported gross R when present.
- Active rows omit latest price fields. Signal detail uses the candle GET feed;
  a slow/unavailable history-detail request no longer blocks the price refresh.
- Missing validity/level fields display unavailable/dashes; no zero price or
  invented expiry is presented. Lifecycle timestamps from active rows are kept.
- BTC candles use the supported timestamp/OHLC array. Missing data hides the
  ticker/range instead of inventing values.

Keep raw live responses and verification screenshots outside Git, owner-only.
Run `npm test`, the build, public-environment validation, staged-file security,
and `frontend/verification/redesign.mjs` before preview deployment. The browser
verification rejects non-GET production API requests and checks desktop/mobile,
slow/missing feeds, hidden commerce/Forex, signal detail and the auth boundary.
