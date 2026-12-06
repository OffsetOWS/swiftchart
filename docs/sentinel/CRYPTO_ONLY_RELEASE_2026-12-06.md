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
