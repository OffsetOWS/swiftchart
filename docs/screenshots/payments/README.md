# Stage 3 checkout screenshots

These screenshots use the real frontend with mocked payment API responses and
the existing development-only auth mode. No real payment was sent, and no live
subscription or database was changed. Desktop is 1440 × 1000; mobile is
390 × 844, plus a 320px-wide layout check. Screenshots capture the full page.

| Step | Desktop | Mobile |
| --- | --- | --- |
| Choose Basic / Pro | [Plans](desktop-plans.png) | [Plans](mobile-plans.png) |
| Exact quote, QR, countdown and upgrade disclosure | [Quote](desktop-quote.png) | [Quote](mobile-quote.png) |
| Verifying | [Verifying](desktop-verifying.png) | [Verifying](mobile-verifying.png) |
| Waiting for confirmations | [Pending](desktop-pending.png) | [Pending](mobile-pending.png) |
| Active plan and new expiry | [Active](desktop-active.png) | [Active](mobile-active.png) |
| Expired quote | [Expired](desktop-expired.png) | [Expired](mobile-expired.png) |
| Needs review | [Review](desktop-needs_review.png) | [Review](mobile-needs_review.png) |
| Rejected payment | [Rejected](desktop-rejected.png) | [Rejected](mobile-rejected.png) |
| Pro renewal conflict | [Pro conflict](desktop-pro-conflict.png) | [Pro conflict](mobile-pro-conflict.png) |
| Session expired during verification | [Paused](desktop-session-paused.png) | [Paused](mobile-session-paused.png) |
| Admin evidence and explicit beneficiary | [Admin](desktop-admin.png) | [Admin](mobile-admin.png) |
| Account plan section | [Account](desktop-account.png) | [Account](mobile-account.png) |

[Narrow mobile quote](mobile-quote-narrow.png) ·
[Browser check results](results.json)

## Reproduce

Start the two local Vite previews from `frontend/`, with public mock-only auth:

```bash
VITE_PAYMENTS_ENABLED=true VITE_DEV_AUTH_BYPASS=true VITE_API_BASE=http://127.0.0.1:5188 npm run dev -- --host 127.0.0.1 --port 5188 --strictPort
VITE_PAYMENTS_ENABLED=false VITE_DEV_AUTH_BYPASS=true VITE_API_BASE=http://127.0.0.1:5189 npm run dev -- --host 127.0.0.1 --port 5189 --strictPort
```

Run each server in its own terminal. Install the isolated test driver and run
the browser checks from the repository root:

```bash
npm install --prefix /tmp/swiftchart-payments-browser --no-audit --no-fund --ignore-scripts playwright@1.58.2
node frontend/verification/payments.mjs /tmp/swiftchart-payments-browser/node_modules/playwright/index.mjs docs/screenshots/payments
```

macOS uses the installed Google Chrome. Linux uses Playwright's bundled Chromium
(install with its CLI first). `PLAYWRIGHT_CHROME_EXECUTABLE` optionally selects
another local executable. The driver intercepts API calls; production auth is
never bypassed. Tests cover exact copying, 10-second retries, expiry/cancellation,
reload recovery, other-beneficiary protection, transient outages, session errors,
admin validation/rejection, Pro protection, unauthorized admin access and the
payments-disabled app. `results.json` records every scenario that ran.
