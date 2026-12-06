# SwiftChart release handoff — 5 December 2026

## Update — 6 December 2026, 11:40 UTC (latest stopping point)

**New candidate `5ed419cf7bb34620fc8dc24594b8e94ef3cc0f30` on `codex/sqlite-contention-fix` fixes the SQLite write contention. It is not deployed and not yet release-qualified. Production API remains c510294; D4 stays on hold; no second cutover without explicit owner approval.**

- Fix: the shared database runs in WAL mode (full durability, busy timeout unchanged at 5 s), and the crypto scan no longer hides failed review writes. Forex, trading rules, outcome records, the bot and the executor are unchanged.
- Reproduced offline on a synthetic copy with the production bot (`255351c`) writing concurrently and delivery disabled. API reads failed with `database is locked` under slow commit I/O; the fix removed every failure. Exact-commit 900 s soak passed (900/900, worst 0.078 s), as did a 900 s run under injected fsync latency.
- Not done here: production logs were not reachable from that session, and the soak used a synthetic fixture without the Sentinel capture, so it does not qualify for release. Next: read-only production checks and the full gate on the owner's Mac against the private copy.
- The first start of the new API switches the live database to WAL, and backups must then use `sqlite3 .backup`. Both need owner approval.
- Full details: `docs/sentinel/SQLITE_CONTENTION_2026-12-06.md`.

## Update — 6 December 2026, 10:15 UTC (latest stopping point)

**The production cutover of 490e7053 was attempted with owner approval (D1, D2, D3a, D3b). It failed the gate and rolled back automatically. Production API is unchanged (c510294).**

- **Done and still live:** the `api.swiftchart.xyz` DNS record, and the edge container swap to `swiftchart-edge` (staging-api was down for 1.41 s and kept its certificate). The pre-cutover route checks all passed. The website does not use this route yet.
- **Backup:** no fresh backup was taken, by owner decision. On ext4 with live writes, a consistent 15 GiB copy would make production writes time out. The 25 Nov integrity-checked backup is the disaster-recovery copy.
- **Gate result:** 20 s into the gate, a loopback `/health` probe took 2.04 s, over the 2.0 s limit. Up to that point every health, edge and route probe was fast. The new API's log shows a `database is locked` failure on a lifecycle outcome commit during its startup scan burst. This is the same pattern as the failed run-1 offline soak (risk R1).
- **Automatic rollback:** completed in about 4 s. The old API is healthy with its exact original start command. Bot and executor were untouched. The pm2 dump and shared env are unchanged. The live DB was never restored, so post-switch writes are kept.
- Production logs already contained historical `database is locked` errors (23 in the API log, 20 in the bot log).
- The gate script change (`COUNT(*)` → `MAX(rowid)`) was owner-approved; sha256 `da948a10c236c70ccd442b97832cae644d66ddb3af8d86127b30b175d60aa7fc`.
- Executor removal is deferred by the owner to a separate decision after release validation.
- **Next:** do not retry this candidate as-is. Diagnose the startup event-loop stall and SQLite write contention, fix them in a new candidate, and run a new full soak (ideally reproducing the startup burst against a production-sized copy) before another approved attempt. D4 stays on hold.

## Update — 6 December 2026, 10:00 UTC

Private runbook **v4** is ready for owner approval. Nothing in production or staging was changed; server checks were read-only.

- **Automated API-only rollout.** A prepared orchestrator records a pre-cutover baseline of the API, bot and executor before any change, then replaces only `swiftchart-api` and runs the 900-second zero-failure gate. Any of the following triggers an **automatic API-only rollback**: gate failure, nonzero exit, missing or failed report, timeout, exception, or termination signal. The bot and executor must match the pre-cutover baseline before the switch, throughout the gate, and at the end. The live database is never restored, so post-switch writes are kept. pm2's saved process list is updated only after the gate passes, so a reboot mid-gate brings back the old API. A local harness covers 9 scenarios, all passing.
- **Shared env file untouched.** `/opt/swiftchart/.env` is used by the API, bot and executor, so it is never edited. The Sentinel settings and the CoinGecko key go in an API-only env file that only the API's start command reads.
- **Correction:** the running production API already has the production Supabase URL and a valid anon key. No Supabase change is needed.
- Pack only with the run-2 receipt. Run 1's failure stays in the risk assessment.

## Update — 6 December 2026, 00:00 UTC

Private cutover plan **v3** is ready for owner approval. Nothing in production or staging was changed; server inspection was read-only.

- **HTTPS route design:** Vercel → `https://api.swiftchart.xyz` → the existing Caddy edge on :443 → host-gateway → the existing nginx :80 → the production API on loopback :8000. There is no new public port, and nginx, ufw, the API's loopback bind and the staging app stay unchanged. Caddy exposes only `/health` and `/api/*`. The combined config (staging block byte-identical, production block appended) passed `caddy validate` in a throwaway, network-less container. The container-to-host-gateway path was confirmed to reach the production health endpoint.
- **Staging impact:** the current Caddy runs with its admin API off, so applying the config requires one edge-container restart: a few seconds of staging-api downtime. The previous container is kept stopped for rollback.
- **Verification is split in two.** Pre-cutover DNS/TLS/routing checks are functional and security checks only. Performance is judged only by a post-cutover gate run on the VPS: full 900 s, health every second on both loopback and the HTTPS edge, zero failures, nothing over 2 s, the offline gate's route and trade-stats probes, and bot/executor identity checks. It stops at the first failure and requires rollback. The gate script was tested locally against stubs.
- **Backup headroom rule corrected:** the live DB is 15 GiB with 32 GiB free, so the rule is now "free ≥ DB + 10 GiB" (the old 3× rule could never be met).
- Pack only with the run-2 receipt. Run 1's failure stays in the risk assessment.

## Update — 5 December 2026, 23:30 UTC

- Private cutover plan corrected to v2: packing must use the **run-2** receipt (`soak-490e705-run2/report.json`). The v1 plan had cited the failed run-1 report. Run 1's failure stays in the risk assessment.
- **Analytics verified working**, not just "not HTML": a protected preview built by Vercel from exactly 490e7053 with production public Auth (`swiftchart-b0wb7px6g-offsetows-projects.vercel.app`) served `/_vercel/insights/script.js` as JavaScript and its pageview beacon returned 200 on direct loads. A client-side route-change pageview was not observed while the browser pane was hidden; recheck with the pane visible. Nothing was promoted or aliased; project protection and the production target are unchanged.
- **API route:** production is currently reached over plain HTTP on the VPS. The recommended route is `https://api.swiftchart.xyz`, using the same Caddy and Let's Encrypt setup already verified for `staging-api` (TLS 1.3, HSTS). It needs owner approval for one DNS record and one Caddy site block. The preview above already targets this origin, so its `/api` calls fail until the route exists.
- Production remains NO-GO pending owner approval of D1–D4 in the private plan v2.

## Update — 5 December 2026, 22:50 UTC (supersedes "Where work stopped" below)

**Current deployment candidate: `490e7053ee9a77a1e0eb11be693585d2b82211d9`.** It is 7b28c1e plus one fix: the `vercel.ts` SPA fallback no longer rewrites `/_vercel/*` to `index.html`, with a routing regression test. Backend runtime files are byte-identical to 7b28c1e. Any later commit on this branch (including the documentation commit that adds this section) is **not** covered by the soak receipt: pack with `--ref 490e7053ee9a77a1e0eb11be693585d2b82211d9`.

Production remains **NO-GO** pending explicit owner approval. Production, main, DNS, Vercel aliases and production environment were not changed.

Validation for 490e7053:
- 675 backend/execution/agent tests and 99 frontend tests passed; pre-commit secret scan clean.
- Exact-candidate 900-second soak, **run 1 failed** (897/900 health; three timeouts around 308–366 s; peak event-loop lag 2.25 s). It was not bypassed. **Run 2 passed** (900/900, worst 1.78 s, peak lag 1.62 s, 16 scans, 7 lifecycle cycles, 0 API failures). The gate validator and packer accept run 2; the receipt expires 72 hours after 2026-12-05T22:46:52Z.
- Margin caveat: the same backend measured peak lag 0.36 s (7b28c1e), 2.25 s and 1.62 s on the same local machine. The 2-second margin is load-sensitive; residual local stalls exist and were not attributed (30-second watchdog dumps were too coarse).
- Payload packed (131 files); the two payload secret-scan hits are again verified SHA-256 file digests in the release manifest.
- A production-configured frontend was built locally only (not deployed): correct release SHA, production public Auth, no staging Auth/API, demo assets, elevated keys or server addresses.

Blocker status:
1. **Production API instability still present.** Public `/health` through swiftchart.xyz, 180 probes (22:15–22:30 UTC): 6 failed, 13 exceeded 2 s, worst 10.0 s. Only the approved API-only cutover can address it; recovery is not claimed.
2. **Ingress/DNS needs an owner decision.** `api.swiftchart.xyz` still has no DNS record. Options (keep the current server-side backend origin after confirming it is HTTPS, or add an `api` record plus TLS proxy) are in the private cutover plan. The production frontend must be a Vercel remote build of 490e7053, never the staging-Auth preview.
3. **Production API Auth config verified ready** (production project, publishable key; production Auth accepts it and rejects forged bearers). Apply only during the approved cutover. No subscription change or migration.
4. **Analytics root cause fixed in source.** The protected preview was deployed with a hand-written prebuilt route table whose catch-all served HTML for `/_vercel/insights/script.js`. Live production (a Vercel remote build) serves that script as JavaScript. Verify on the production-configured preview before promotion.
5. **Approval request is ready.** Concrete API-only rollout and rollback: private `release-cutover-plan-490e705.private.txt`. GO/NO-GO: private `go-no-go-report.private.txt`.

Next step: the owner reviews and approves (or declines) decisions D1–D4 in the private cutover plan. Nothing further should be executed against production before that. If approval arrives after the receipt expires, or after any source change, rerun the full gate.

Evidence root for this update: `/private/tmp/swiftchart-release-final-20261205/` (soak-490e705, soak-490e705-run2, payload, production probe log, local production build, plan, report). Earlier roots below remain relevant. These are temporary paths; move them into owner-only storage outside Git before cleanup.

---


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
