# Crypto-only backend release candidate — 6 December 2026

This candidate combines the SQLite contention changes from `5ed419c` with the owner's explicitly requested removal of Forex from the SwiftChart product. It is prepared locally only. No production service, configuration, database or journal mode was changed by this work.

## Findings and implementation

Read-only inspection confirmed that the rolled-back production API still contains Forex startup and that its existing configuration enables it. The API still runs `c510294`; the bot remains on `255351c` and the executor is unchanged. The failed candidate's actual traceback confirms `sqlite3.OperationalError: database is locked` during the Crypto lifecycle outcome commit. Production uses rollback journaling. The 20-second Forex startup is a concrete source of unwanted startup work; timestamp coincidence alone does not prove it caused the health stall.

The new API no longer imports/registers the Forex public router, creates Forex schemas on startup, verifies Forex providers, or starts Forex scanning/lifecycle workers. A legacy enable flag cannot reactivate removed startup calls or routes. Legacy modules and historical records remain available for compatibility; existing bot/executor code and historical read tools are not redeployed by this change.

The reviewed SQLite candidate enables WAL with FULL synchronous durability and the unchanged five-second busy timeout. Scanner SQLite errors propagate as workload failures rather than being silently skipped. Schema initialization now explicitly closes its connection, removing the need for garbage collection in the existing lock-release regression test. Tests cover an already-open bot connection across the API's WAL transition, subsequent writes and preservation of existing records.

**WAL is a persistent shared-database change.** Source rollback does not restore the prior journal mode. Before another production attempt, obtain explicit approval for the candidate and WAL transition, including a consistent SQLite online-backup/recovery plan. Do not copy an active WAL database as a standalone file. No production migration or journal-mode switch is authorized by local validation.

## Validation and handoff

Full backend/executor/agent suite: **689 passed**. Frontend: **99 passed**. New regressions verify removed Forex routes return 404, a lingering Forex enable flag cannot start workers, existing Forex rows survive startup, and an existing bot connection remains usable across the WAL switch. No trading strategy, outcome policy, qualification threshold, bot formatter or executor source was changed.

Run the exact committed candidate for the full 900-second gate using the owner's private frozen production database, stored candles, recorded CoinGecko responses, 100 real agent questions and a concurrent writer from the exact deployed bot revision. The writer starts before the API and records delivery without network access. Generated fixtures and short diagnostics cannot substitute for this release receipt. Timing limits and packer/preparation guards remain unchanged.

The receipt is generated after this commit. Confirm its actual outcome before deployment; this document does not assert that an uncompleted run passed. Private evidence root:
`/private/tmp/swiftchart-crypto-only-20261206/`

Expected files: `soak-optimized/report.json`, `backend-cache-final.private.log`, `frontend-tests.private.log`, `production-inspection.private.json`, source/bundle secret-scan reports and final private release report. Raw logs, source database copies, captured provider data and environment values remain outside Git in owner-only files.

Keep the existing HTTPS API ingress and protected frontend preview. Keep D4 on hold. A passing offline gate is not production approval: the next attempt requires explicit owner approval, API-only rollout, unchanged bot/executor identities, preservation of post-switch writes, the full live 900-second gate and signed-in preview checks before publication. Do not retry the failed `490e7053` candidate.

## Remaining-load diagnosis and optimization

The first combined candidate `3fd5180` completed its real-input 900-second run with 16 scans, seven lifecycle cycles, successful 100-question agent load and zero SQLite/bot failures, but **failed release qualification**: one health timeout around second 633 and two API timeouts. Its private report remains `soak/report.json`; do not use it for deployment.

A separate 45-second profiling diagnostic found millions of repeated normalization/freezing calls for identical immutable raw-provider candle evidence. The archive now uses a bounded 64-entry identity cache for normalized immutable provider provenance. Mutable caller-owned evidence is never cached; current frame rows and metadata are still captured afresh. Regression tests compare JSON, hashes and compressed archive bytes against the uncached path, ensure mutable changes are captured and enforce the cache bound.

A private benchmark using the actual 4,999-row BTC capture and 260 working bars measured 12 snapshot constructions at 0.242 seconds uncached versus 0.050 seconds cached (approximately 4.8x faster), with identical encoded/hash/compressed bytes. This is performance evidence, not a replacement for the full gate. Host memory-pressure measurements and profiling artifacts stay private; they do not excuse a failed gate or prove the production stall's cause.

The new exact-commit run is `soak-optimized/report.json`, with the same real inputs, concurrent deployed-bot writer, features and timing limits. Its result must be read before any deployment. No same-build retry was used to replace the failed first report.

## `d95571e` soak outcome, read-path fixes, and `df0318b` qualification

**Validated runtime candidate: `df0318b03fe31ee491520a0801d9e5a56f6c56bc`** on `codex/sentinel-integration`. Pack and deploy **only** with `--ref df0318b03fe31ee491520a0801d9e5a56f6c56bc` (this documentation update does not change runtime files, and the soak receipt covers `df0318b` exclusively). Production remains **NO-GO** pending explicit owner approval for the candidate and its persistent shared-database startup changes.

1. **`d95571e` soak failure (`soak-optimized/report.json`):** Failed release qualification with one API probe timeout (`/api/active-crypto-trades` `TimeoutError` at `2.072 s`, probe #428) despite 900/900 health probes (`worst 1.709 s`), 100/100 agent load, and zero SQLite/bot failures. Investigation identified two real read-path bottlenecks (compounded by macOS idle sleep during the run, with probe #428 firing at wake):
   - `list_active_crypto_trades()` scanned 1,990 `result='OPEN'` rows (1,989 `lifecycle_status='no_trade'`) through the single-column `idx_trade_ideas_result` index across scattered DB pages (`10.77 s` total across 86 calls, `1.81 s` max SQL, `1.54 s` pre-sleep).
   - `_release_stale_active_trades()` issued an unconditional write-locking `UPDATE` 945 times per soak even when zero stale active rows existed (`acquire_wait` up to `1.002 s`).
   - `SentinelStore.snapshot(summary_only=True)` re-serialized and parsed all 6,977 `market_assets` rows (`6.27 MB`, `10.93 s` total, `1.43 s` max) per `/api/sentinel/universe` call, and `SentinelStore.search()` ran N+1 single-row `assets` queries (`29,843` queries) plus full 6,977-row catalog parses per search.
2. **Fixes in `df0318b` (no strategy, tracking, bot, or executor behavior changes):**
   - `backend/app/utils/database.py`: added composite index `idx_trade_ideas_result_lifecycle ON trade_ideas(result, lifecycle_status)` in `init_db()` (`EXPLAIN QUERY PLAN` verified; `0.06 ms` vs `1.81 s` max), plus `_INIT_LOCK` around `ensure_db()` to prevent concurrent-thread schema initialization races.
   - `backend/app/services/trade_history.py`: `_release_stale_active_trades()` now runs a read-only `SELECT 1 ... LIMIT 1` pre-check before issuing the `UPDATE`, avoiding write locks when no stale active row exists.
   - `backend/app/sentinel/store.py` and `backend/app/sentinel/service.py`: added a trigger-maintained `snapshot_version` counter in the separate `sentinel.db` backing isolated in-memory summary snapshot and catalog caches (invalidating automatically even on direct raw SQL writes), plus batched `market_assets` reads for service search.
   - New regression suite `backend/tests/test_read_path_optimizations.py`. Full backend/executor/agent suite: **692 passed**, 0 failed (`backend-read-opt-final.private.log`). Pre-commit security checks and gitleaks clean.
3. **Exact-commit 900-second offline release soak (`soak-df0318b/report.json`) — PASSED:**
   - Commit `df0318b03fe31ee491520a0801d9e5a56f6c56bc`, source fingerprint `8b7673ca35397fdc8d884d4ad6f490b90e5cae2f076be136a4a702abf7520a11`, completed `2026-12-06T13:43:33Z` (valid 72 hours), run under `caffeinate -i` with identical real inputs (`40,480` trades, `1,627,359` reviews, `114` markets, `audit-sentinel.private.db`, 100 real agent questions, concurrent `255351c` bot writer).
   - Health: **900/900 passed**, 0 failures, p95 `0.011 s`, worst `0.407 s`. Event-loop lag max `0.507 s`. Process CPU `124.8 s` (down from `819.4 s`).
   - API probes: **0 failures** — `/api/active-crypto-trades` p95 `0.042 s` / max `0.232 s`; `/api/sentinel/universe` med `0.039 s` / max `0.562 s`; `/api/sentinel/search` med `0.050 s` / max `0.604 s`; `/api/trade-stats` 8/8 passed (max `3.14 s` vs `30 s` limit).
   - Workloads: 17 crypto scans, 7 lifecycle cycles, 1 full Sentinel catalog cycle (6,977 assets), 359 new score evaluations, 1,138 new market snapshots, 100/100 agent answers, 31 crypto / 16 forex bot polls (`max_event_loop_lag 0.090 s`), 0 workload errors, 0 SQLite busy failures, 0 stale-trade lock waits.
4. **Protected staging validation — PASSED (production unchanged):**
   - Packed `backend.private.tar.gz` from `df0318b`; gitleaks payload scan reported only the 2 expected SHA-256 digests in `release-manifest.json`.
   - Upgraded isolated `swiftchart-sentinel-staging` with verified online backups and rollback container retained. Postflight (`postflight-df0318b.private.json`) verified 93/93 backend runtime files, immutable image dependency hash, 1 GiB / 1 CPU / read-only / nonroot / loopback isolation, automatic admission/execution/delivery disabled, and unchanged production `pm2` PIDs/restarts (`swiftchart-api` `1127263` on `c510294`, `swiftchart-bot` `844288` on `255351c`, `swiftchart-executor` `844278`).
   - Runtime check (`staging-runtime-df0318b.private.json`): `journal_mode=wal`, `idx_trade_ideas_result_lifecycle` present, zero `/api/forex*` routes registered; startup logs clean (zero Forex/OANDA/lock/traceback lines).
   - Protected HTTPS checks (`staging-api-verification.private.json`): unauthenticated `/health` 401; authenticated `/health` 200 (`sentinel-staging`, `live_trading_enabled=false`); `/api/forex/pairs`, `/api/forex/currency-strength`, `POST /api/forex/scan` all 404; `/api/markets`, `/api/top-ideas`, `/api/active-crypto-trades`, `/api/trade-history`, `/api/sentinel/universe` (25 assets, fresh, no error), `/api/sentinel/search?q=pump` all 200; `/api/paper-trades` 401.
   - 180-second live read-only staging observation (`staging-observe-df0318b.private.json`): **180/180** 1-second health probes passed (p95 `0.067 s`, worst `0.475 s`); `/api/active-crypto-trades` 12/12 med `6.4 ms` / max `27.6 ms`; `/api/sentinel/universe` 12/12 med `76.9 ms` / max `356 ms`; `/api/sentinel/search?q=pump` 12/12 med `21.5 ms` / max `390 ms`; RAM steady `174–184 MiB / 1 GiB`; 0 restarts/OOM; production processes identical before and after.

**Next step (awaiting owner approval):** Obtain explicit owner approval for (a) API-only production rollout of `df0318b03fe31ee491520a0801d9e5a56f6c56bc` and (b) its persistent shared-database startup changes (`PRAGMA journal_mode=WAL` with `synchronous=FULL` + `idx_trade_ideas_result_lifecycle` index), following `production-cutover-addendum.private.txt`. D4 remains on hold.

## Approved API-only production rollout & frontend preview verification (completed 6 December 2026)

With explicit owner approval, the API-only production rollout of **`df0318b03fe31ee491520a0801d9e5a56f6c56bc`** completed and passed all gates. **D4 (website promotion to `swiftchart.xyz`) remains on hold awaiting explicit publication approval.**

1. **Pre-cutover baseline, WAL transition, and fresh online backup:**
   - Verified `test_api_cutover.py` (9/9 scenarios passed), `api_cutover.py` and `post_cutover_gate.py` SHA-256 digests, and disk headroom (`28.62 GiB` free >= `25.06 GiB` required).
   - Applied approved persistent `PRAGMA journal_mode=WAL` (`0.005 s`, keeping `synchronous=FULL` and 5 s busy timeout), then took a single-pass non-blocking online SQLite backup (`15.06 GiB` in `80.8 s`, `PRAGMA quick_check = ok`, `41,153` trades / `1,814,649` reviews / `461,690` tracking corrections, `13.54 GiB` free remaining; `production-backup-df0318b.private.json`).
   - Staged `df0318b` (`131/131` manifest files verified, `require_soak` passed, clean smoke import with `0` Forex routes, `pip check` clean).
2. **API-only cutover & full 900-second live production gate (`cutover-df0318b/report.json`) — PASSED (`CUTOVER-PASSED`):**
   - Executed via durable systemd unit `swiftchart-api-cutover-df0318b.service`.
   - **Health (900/900 each, 0 failures):** loopback p95 `0.153 s` / worst `0.698 s`; HTTPS edge (`https://api.swiftchart.xyz/health`) p95 `0.159 s` / worst `0.698 s`.
   - **Routes (433/433 passed, 0 failures):** `/api/top-ideas` max `0.406 s`; `/api/active-crypto-trades` max `0.630 s`; `/api/trade-history` max `0.684 s`; `/api/sentinel/universe` max `0.674 s`; `/api/sentinel/search?q=SOL` max `0.951 s`; `/api/trade-stats` 8/8 passed (max `5.80 s`).
   - **Workloads & process integrity:** `439` new live score snapshots written; `29` identity checks passed; `pm2 save` ran only after gate pass. `swiftchart-bot` (PID `844288`, `255351c`, `0` restarts), `swiftchart-executor` (PID `844278`, `0` restarts), and shared `.env` remained untouched.
   - **Phase 8 checks (`phase8-https-checks.private.json`):** 131/131 manifest files verified; `journal_mode=wal` and `idx_trade_ideas_result_lifecycle` present; `/api/forex/*` 404 (GET/POST); `/api/paper-trades` and `POST /api/sentinel/scan` 401 on missing/forged Bearer; `/api/sentinel/universe` 200 (live Solana assets, fresh, `admission_enabled=false`); zero `database is locked` or Forex startup lines in production logs.
3. **Production-configured frontend preview (`dpl_8uxwRiKc4mca9ZQUfSiuMwzo6TQ7`) — READY FOR PUBLICATION APPROVAL:**
   - Preview URL: `https://swiftchart-9ta4006ha-offsetows-projects.vercel.app` (Vercel remote build from exact `git archive df0318b03fe31ee491520a0801d9e5a56f6c56bc`, `SWIFTCHART_BACKEND_ORIGIN=https://api.swiftchart.xyz`, production public Supabase Auth, payments/dev-bypass off, `vercel_authentication` intact, production target `dpl_AGBsgdio4o8UkDgAHHvpAFZc5CFg` unchanged).
   - Local bundle audit & gitleaks: clean (`release.json == df0318b`, production Auth present, staging Auth/API, demo assets, and `service_role` all absent).
   - Live signed-in browser verification (`prodcfg-preview-df0318b-verification.private.json`): `/release.json` returns `df0318b03fe31ee491520a0801d9e5a56f6c56bc`; `/_vercel/insights/script.js` returns `200 application/javascript` and `POST /_vercel/insights/view` returns `200` on direct load (`/` and `/docs`) **and** on client-side tab transitions; live Crypto APIs, signed-in profile & `/api/paper-trades` (31 saved trades), and Sentinel (23 live Solana assets, search, asset detail) all return `200`; zero Forex UI/filters; zero console errors; zero 4xx/5xx HTTP errors.

**Ready for D4 approval:** Promote `dpl_8uxwRiKc4mca9ZQUfSiuMwzo6TQ7` to `swiftchart.xyz` once explicitly approved by the owner.

## D4 Website Publication to `swiftchart.xyz` — COMPLETED (6 December 2026)

With explicit D4 owner approval, candidate **`df0318b03fe31ee491520a0801d9e5a56f6c56bc`** is now live on **`https://swiftchart.xyz`**:

- **Production Deployment:** `dpl_HTHByXkhpikB2qVcrpMVaZg2zoem` (deployed directly to Vercel `production` target from the exact verified `df0318b` archive with identical production build-env after `vercel promote` failed closed when rebuilding without CLI `-b SWIFTCHART_BACKEND_ORIGIN`; rollback target `dpl_AGBsgdio4o8UkDgAHHvpAFZc5CFg` preserved).
- **Automated Post-Promotion Checks (`post-promote-verification-df0318b.private.json`):**
  - `https://swiftchart.xyz/release.json` returns `{"release":"df0318b03fe31ee491520a0801d9e5a56f6c56bc"}` (`Cache-Control: no-store, max-age=0`).
  - All 5 served production bundle hashes (`index.html`, CSS, JS chunks) match the verified local/preview artifact byte-for-byte.
  - `https://swiftchart.vercel.app/` returns `308` permanent redirect to `https://swiftchart.xyz/`.
  - `https://swiftchart.xyz/_vercel/insights/script.js` returns `200 application/javascript; charset=utf-8` (`4,518` bytes).
  - Same-origin `/health` `200`, Crypto & Sentinel routes `200` (`admission_enabled=false`), Forex routes `404` (GET/POST), `/api/paper-trades` & `POST /api/sentinel/scan` fail closed `401` on missing/forged Bearer; Vercel project settings unchanged.
- **Live Browser Verification (`https://swiftchart.xyz`):**
  - Public UI loads without SSO wall; 5-button navigation (`Home`, `Scan`, `Sentinel`, `History`, `Account`) with zero Forex tabs/filters; live Crypto setups, Sentinel universe/search/asset detail, Account/History auth gating (production Supabase sign-in form), `/docs`, and direct + client-side `POST /_vercel/insights/view` (`200`) beacons all verified with **0 console errors** and **0 HTTP 4xx/5xx errors**.
- **15-Minute External Probes (`post-promote-15m-probes.private.json`) & Final VPS Check (`final-vps-post-publish.private.json`):**
  - `180/180` external `/health` probes passed (`0` failures, med `0.264 s`, p95 `0.543 s`, worst `1.800 s`); `15/15` periodic probes passed across `/release.json`, `/_vercel/insights/script.js`, `/api/top-ideas`, `/api/active-crypto-trades`, and `/api/sentinel/universe` (`admission_enabled=false`).
  - Production VPS unchanged and healthy: `swiftchart-api` (`df0318b`, PID `1157079`), `swiftchart-bot` (`255351c`, PID `844288`), and `swiftchart-executor` (PID `844278`) all `online` with `0` restarts and `0` `database is locked` errors; `journal_mode=wal` (`wal_bytes=0`, `max_snap_rowid=599292`, `13.42 GiB` free).
