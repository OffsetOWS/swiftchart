# SwiftChart release handoff — 5 December 2026

## Where work stopped

Implementation and protected staging validation are complete for runtime candidate **7b28c1ec3de0dadb6f12aececc724a6c417f9d2f** on `codex/sentinel-integration`. Production remains **NO-GO** pending the prerequisites below and explicit owner approval. No main merge, production deployment, production service restart, subscription migration or stored subscription-status changes were performed.

This handoff is a documentation-only commit after the validated runtime candidate. **Its new HEAD is not covered by the earlier exact-commit soak receipt.** Before deploying any newer commit, run the full 900-second gate again against that exact committed candidate. Do not bypass the packer or preparation checks. The existing receipt applies only to 7b28c1e and expires after 72 hours.

Protected preview: https://swiftchart-bsnfp9fpo-offsetows-projects.vercel.app

The older `swiftchart-i3hjz852c-offsetows-projects.vercel.app` preview is not the latest frontend. Use the new URL above. The preview remains protected, uses isolated staging Auth and databases, and must not be promoted as the production-configured frontend artifact.

## Completed changes

- Preserved the SwiftChart redesign and five-button Home / Scan / Sentinel / History / Account navigation, with Sentinel centered.
- Removed Forex from the new product interface, navigation and history filters at the owner's request. Legacy Forex backend services, strategy behavior and historical data remain preserved.
- Subscriptions and payments remain paused until the hackathon ends. Profile queries support current and legacy schemas without inventing dates or replacing stored subscription status. Production legacy-schema compatibility was checked read-only.
- Secured saved-trade routes using server-verified Supabase identities and owner isolation; missing/forged credentials fail closed. Sentinel scan authorization uses the same verifier.
- Home distinguishes a genuine absence of confirmed signals from API failure and links to real developing setups. No signals were fabricated.
- Sentinel uses live CoinGecko Solana discovery/search, a $1 million primary-pool 24h volume floor, USD stablecoin asset exclusions, concise market lists, asset overview and technical research. Qualification controls/identity sections were removed as requested. Actual strategy evidence drives explanations and chart levels; unavailable information stays unavailable.
- Production-mode bundles exclude synthetic demo assets/signals. Light/dark modes and mobile/desktop layouts were checked.
- Addressed event-loop/storage contention with immutable candle provenance, bounded worker offloading, batched Sentinel reads and reused immutable archive serialization. Real input comparisons preserved financial/source hashes and archived bytes; strategy/tracking rules were not weakened.

## Validation evidence for 7b28c1e

- 675 backend/execution/agent tests passed; 97 frontend tests passed; production-mode build passed.
- Full offline 900-second release soak passed on a private frozen copy with 40,480 trades, 1,627,359 reviews and 114 real stored markets.
- 900/900 health probes succeeded, worst 0.294 seconds; no API probe failures; 16 crypto scans, seven lifecycle cycles and one recorded-real-response Sentinel discovery cycle completed. Event-loop lag peaked at 0.363 seconds. New archival evidence was generated.
- Separate live VPS observation ran for 900 seconds: staging health 180/180 succeeded, worst 0.198 seconds. Top-ideas and Sentinel-universe routes each passed 30/30 probes. Sampled RAM peaked at 234 MiB with a 1 GiB limit; staging has a one-CPU quota. No OOM or restart occurred. More than 5 GiB host memory remained available at the minimum sample.
- Deployed image source verification covered 93 backend files plus dependency hash. Staging runs nonroot, read-only, with a dedicated persistent state mount and loopback port 8101 behind protected HTTPS.
- Google sign-in and profile loading succeeded on the latest preview. Provider logs recorded real successful backend identity verification; missing/forged credentials returned 401. Ownership regression tests passed. No browser tokens were extracted.
- Vercel protection, bypass credentials and production deployment target remained unchanged. Production API/bot/executor process IDs, source paths and restart counts remained unchanged.
- Source and public-bundle secret scans were clean. Two payload findings were independently verified source-file SHA256 values, not credentials.

## Actual qualification findings

The checked live snapshot classified 6,956 catalog assets and exposed 41 watchlist assets, with no stale assets at verification. Full discovery is catalog-wide; expensive candle acquisition is controlled separately (five assets per cycle). Current configured caps are 250 provider requests/cycle, 5,000/day, 150,000/month and 1.2-second request spacing. Provider quota inspection showed a 500,000-credit monthly allowance; this was a point-in-time check, not a permanent remaining-credit guarantee.

HYPE and KMNO met mandatory market/history checks at captured times, including 260 complete 1H bars, 260 complete 4H bars and 220 daily bars. They remained Watchlist because automatic admission is deliberately disabled. Actual strategy evaluation found no confirmed spot long. PRIME had candle gaps and insufficient daily history; BIRB and NVDAX had 218 of the required 220 daily bars. Do not weaken thresholds or label these assets actionable to populate the UI.

Automatic admission, execution and Telegram delivery remain disabled in staging. No actual confirmed live Sentinel opportunity was observed; do not claim that live scenario has passed. Real no-trade reasoning and recorded-evidence/regression scenarios were validated instead.

## Remaining production blockers and next steps

1. The older unchanged production API still had **16 timeouts in 180 live health probes**. Earlier diagnosis captured correlated direct/proxy stalls and main-thread candle metadata copying/serialization plus storage contention, rather than host resource exhaustion alone. Candidate staging results are strong evidence for the repairs but do not establish production recovery before an approved cutover.
2. Finalize the production API upstream transport/DNS and production-configured frontend artifact. `api.swiftchart.xyz` had no DNS record at the readiness check. Do not point production at the staging database/Auth project, and do not promote the staging-configured artifact unchanged.
3. The production API needs its existing public Supabase URL/key configured for new bearer verification during an approved cutover. Values are prepared privately; no subscription schema migration or billing activation is needed.
4. The protected prebuilt preview's Vercel analytics script currently falls through to HTML. Core market/Auth routes work; validate correct production telemetry routing before publication. Do not route staging telemetry into production as a shortcut.
5. Prepare an **API-only** production cutover and rollback. The legacy combined helper also restarts the bot and restores old databases; it must not overwrite the independently deployed bot formatter or post-release trading writes. Preserve production bot source 255351c58c9db37583c42565ab73231c69ce3163 and existing execution services. Current production API source remains c510294c3e5abe35c3c4cfa9ca77720ba1371693.
6. Obtain the owner's explicit approval for the concrete reviewed production plan before changing production services/DNS/aliases or merging main. After any newer source commit, rerun all appropriate checks and the complete exact-candidate 900-second soak. Then verify sustained production health through worker startup before publishing the frontend.

Rollback-ready staging retains the previous container/image and checked SQLite backups. Roll back source/config with current persistent state; do not automatically overwrite newer trading writes with an old database. Sentinel can be independently disabled with `SENTINEL_ENABLED=false`.

## Private local evidence — never add to Git

All raw databases, candles, profiles, environment values, provider responses and recipient evidence remain outside Git in owner-only artifacts. No credentials or private server addresses are included in this handoff.

Current evidence root: `/private/tmp/swiftchart-release-completion-20261205/`

- `final-release-report.private.txt` and `.json`: final report, evidence index and GO/NO-GO limits.
- `release-cutover-plan.private.txt`: production preparation/rollback plan, not deployment authorization.
- `soak-7b28c1e/report.json`: successful exact-candidate gate receipt.
- `live-impact.private.json`, `postflight-final.private.json`, `preview-security.private.json`: VPS, image/isolation and preview-protection checks.
- `production-profile-compatibility.private.json`, `auth-positive-evidence.private.json`, `qualification-audit.private.json`: read-only schema, identity and real-market qualification evidence.
- `upgrade_staging.py`, `deploy_preview.py`, `verify_live.py`, `live_monitor_remote.py`, `postflight_remote.py`: receipt-gated coordinated staging helpers. They are private staging tooling, not production deployment scripts.
- `backend-archive-final-tests.private.log`, `frontend-final-tests.private.log`, `frontend-build.private.log`: test/build records.

Earlier diagnosis and frozen release inputs: `/private/tmp/swiftchart-release-phase2-20261204/`. Python validation environment: `/private/tmp/swiftchart-paid-readiness/venv/bin/python`. Follow `docs/crypto_release_gate.md` for exact gate commands and input requirements. These temporary paths can disappear; preserve any needed evidence in owner-only storage outside Git before cleanup or machine reset.

Work was stopped after staging verification and reporting to conserve the owner's remaining credits. Next work is release blocker resolution and approval preparation, not further UI redesign or feature expansion.
