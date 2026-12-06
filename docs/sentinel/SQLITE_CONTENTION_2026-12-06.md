# SQLite contention investigation — 6 December 2026

**New candidate: `5ed419cf7bb34620fc8dc24594b8e94ef3cc0f30`** on branch `codex/sqlite-contention-fix` (based on `0403f92`, the failed-gate record on `codex/sentinel-integration`).

Production is unchanged. No production command, deployment, cutover, database change, DNS or env edit was made. D4 remains on hold. Forex is out of scope by owner instruction; Forex source is byte-identical to `0403f92`.

## What could not be done from this session

- **Production logs were not read.** This cloud session has no SSH access to the VPS and no folder on the owner's Mac was shared, so neither the production API/bot logs nor the private production-sized copy, candles and CoinGecko capture under `/private/tmp/...` were reachable. Every finding below comes from code inspection and an isolated reproduction on a **synthetic** database. The read-only checks to run on the VPS are listed at the end.
- **The 900-second soak below is not release-qualifying.** It ran against the exact commit, but on the synthetic fixture and without the Sentinel capture. AGENTS.md and `docs/crypto_release_gate.md` require the private production-sized copy (and the Sentinel capture for this candidate). That run has to happen on the owner's Mac.

## Who writes `swiftchart.db`

| Process | Writes | Where the SQL runs |
|---|---|---|
| API (`swiftchart-api`) | scan persist (score archive, trade ideas, signal reviews), lifecycle `update_outcome` (one `BEGIN IMMEDIATE` transaction **per trade**), stale-trade release, paper trades | Worker threads (`crypto-work`, `api-read`). No crypto/API SQL runs on the event loop after startup (traced: max 1.7 ms). |
| Bot (`swiftchart-bot`, production source `255351c`) | `claim_telegram_dispatches` (`BEGIN IMMEDIATE`, then a `datetime()`-filtered scan of `trade_ideas`), outcome-event `claim`/`finish`, Forex dispatch | **The bot's own event loop.** A lock wait there stalls only the bot. |
| Executor | Its own `execution_bot.db` only | Not a contender. |

Neither process set a journal mode, so the shared file uses SQLite's default **rollback journal** (`journal_mode=delete`). Each commit there takes an exclusive lock that blocks every reader and costs several `fsync` calls. The busy timeout was Python's implicit 5 s.

## Reproduction (isolated synthetic copy, delivery disabled)

Fixture: `scripts/sqlite_contention_fixture.py` (seeded; 40,500 trades, 1,050,000 reviews, 50 markets of 4h candles, 3.46 GB, rollback journal). Every run copies it fresh. The bot writer (`scripts/crypto_soak_bot_writer.py`) runs the **production bot source `255351c`** dispatch loops in a separate process, started before the API (as in an API-only cutover). Telegram is replaced by a recorder, all external sockets are blocked, and every failed loop counts as a failure. `scripts/sqlite_lock_trace.py` records write-lock holds, busy failures and main-thread SQL in both processes.

All 300 s diagnostics; candidate `0403f92` backend unless marked fix.

| Run | /health worst | API loop lag | API probe failures | `database is locked` | longest API write hold | bot loop lag |
|---|---|---|---|---|---|---|
| 4 CPU, bot writer | 0.138 s | 0.20 s | 0 | 0 | 0.34 s | 0.02 s |
| 1 CPU, bot writer | 0.022 s | 0.08 s | 0 | 0 | 0.44 s | 0.01 s |
| 1 CPU, +100 ms fsync, no bot | 0.096 s | 0.09 s | **6** (reads > 2 s) | 0 | 0.94 s | — |
| 1 CPU, +100 ms fsync, bot writer | 0.016 s | 0.10 s | **4** | **2** (API reads, 5.01 s) | 1.04 s | **3.19 s** |
| **fix**, 1 CPU, +100 ms fsync, bot writer | 0.060 s | 0.08 s | 0 | 0 | 0.32 s | 2.04 s |

The `+100 ms fsync` rows use an `LD_PRELOAD` shim that delays each `fsync`/`fdatasync`. This stands in for VPS disk latency under a write burst. The 100 ms value was chosen, not measured on the VPS. Without it, synthetic data on this machine's disk did not reproduce any failure. The soak runner accepts the shim only in `--diagnose` and refuses it for a release gate.

Findings:

1. **Contention mechanism (reproduced).** The lifecycle commits once per trade (237 commits, 96 s of write-lock time in 300 s). In rollback-journal mode each commit's exclusive lock blocks readers, so API reads (`/api/trade-history`, `/api/active-crypto-trades`) queue behind back-to-back commits and fail with `database is locked` after 5.01 s. The bot's `BEGIN IMMEDIATE` claims add to the queue and wait up to 3.2 s on the bot's loop. Without the bot, the API's own lifecycle writer still starves its reads, so the bot contributes to the problem but does not cause it alone.
2. **Does blocking DB work cause the `/health` stall? Not in crypto/API code.** In every run, including those with 5 s lock failures, `/health` stayed under 0.14 s and the API loop lag under 0.20 s. Python's `sqlite3` releases the GIL during busy waits and commits, and the API runs no SQL on the event loop after startup. Lock waits in worker threads cannot stall `/health`.
3. **Startup contention (partly supported).** Lock waits cluster from about 12–20 s after API start, when the first scan persist and the first lifecycle cycle (10 s startup delay) begin. The `database is locked` failure seen in the gate fits this burst. The 2.04 s `/health` probe is **not** explained by it in this reproduction.
4. **Unverified lead, recorded only (Forex is out of scope).** The Forex worker is on by default (`forex_scanner_enabled=True`) and starts 20 s after the API. Its scan storage calls (`start_scan_run`, `finish_scan_run`, …) run synchronously **on the API event loop**. With it enabled in a diagnostic run, `/health` worst rose to 1.24 s, API loop lag to 1.44 s, and the bot's Forex dispatch failed with `database is locked`. That run is `repro-1cpu-fsync100-bot-forex`. The 20 s start coincides with the gate failing 20 s in. Whether production runs this worker, and whether its log lines sit next to the stall, must be checked in the production API log. No Forex code was changed.

## The fix (`5ed419c`)

- `backend/app/utils/database.py`: `init_db` sets `PRAGMA journal_mode=WAL` and **refuses to start** if SQLite does not confirm it. In WAL mode readers never block on a commit, and a commit needs one `fsync` instead of several. Durability is unchanged (`synchronous=FULL`: every commit is fsynced before it returns). The busy timeout stays 5 s, now explicit. WAL is a property of the database file, so the separately deployed bot (`255351c`) and the old API (`c510294`) use it with no code change.
- `backend/app/services/scanner.py`: the crypto scan logged and skipped any exception at debug level, including a failed signal-review write. SQLite errors now propagate and fail the scan, so the gate's workload-error check counts them. Non-database analysis errors keep their current skip behavior.
- Unchanged: trading/tracking rules, outcome records and their per-trade transaction, Forex, `bot/` (including the formatter), `execution_bot/`, timing limits.
- Soak harness: `--bot-writer-root` (concurrent production bot, delivery disabled), `--lock-trace`, and `--forex-worker` (diagnostics only). Any traced `database is locked`, any bot-writer failure, or a writer that never polled fails the run. The validator in `crypto_soak_gate.py` is unchanged. **Recommendation:** make `--bot-writer-root` mandatory for release soaks, since the gap it closes let the previous candidate pass offline and fail in production. That is a gate-policy change for the owner to approve.

## Validation

- New `backend/tests/test_sqlite_contention.py` (7 tests): WAL stored in the file for any connection; busy timeout and `synchronous=FULL` not weakened; refusal when WAL is unavailable; API reads complete while another process holds `BEGIN EXCLUSIVE`; API writes commit while another process holds a read snapshot; a locked review write fails the scan; non-database errors still skip. **Against the unfixed code, the two cross-process tests fail with a real `database is locked` and the scan test fails.**
- `test_stats_releases_reader_before_enrichment_and_keeps_snapshot` now switches its own database back to rollback journaling, so it still proves `stats()` releases its reader early under the stricter locking. It was not loosened.
- `scripts/check_stage1.py`: 682 passed (backend, executor, agent). Gitleaks 8.28.0 pre-commit scan: no leaks.
- **Exact-commit 900 s soak, release mode, `5ed419c`, synthetic fixture, 1 CPU, production bot writer, no fault injection — passed, first and only run:** 900/900 health, worst 0.078 s, p95 0.003 s; event-loop lag 0.10 s; 17 scans, 6 lifecycle cycles, 0 workload errors; 102 new score evaluations and 298 new snapshots; 266 API probes, 0 failures (top-ideas, active trades, history, stats); 0 busy failures; longest API write hold 0.014 s; bot writer 31 crypto and 16 Forex polls, 0 failures. Fingerprint `ae2bd45bfb91cfe3fcf006ef073c89cb3cbaaf47972285cd3cf50b84bdb8b306`. Sentinel was off (no capture available). Not release-qualifying, as explained above.
- **Exact-commit 900 s diagnostic under the reproducing fault (1 CPU, +100 ms fsync, bot writer):** passed: 900/900 health, worst 0.089 s; event-loop lag 0.10 s; 17 scans, 4 lifecycle cycles, 0 errors; 0 API probe failures (slowest `/api/trade-stats` at 2.01 s, against its 30 s limit); 0 busy failures; longest API write hold 0.33 s (unfixed: 1.04 s with 5 s lock failures); bot writer 0 failures, bot loop lag 1.57 s (see implication 4).

## Production implications that need owner approval

1. **The first start of the new API switches the live database to WAL.** This is a persistent change to the production file, not just code. It creates `swiftchart.db-wal` and `swiftchart.db-shm` next to the database (the directory is already writable, since the rollback journal works the same way). The switch needs a brief exclusive lock. If it cannot get one within 5 s, the API refuses to start and the automatic rollback applies.
2. **Rollback stays safe.** The old API `c510294` and the bot run unchanged on a WAL database. To return to rollback journaling, stop all writers and run `PRAGMA journal_mode=DELETE`.
3. **Backups must change.** A plain file copy of a live WAL database can miss committed transactions held in `-wal`. Use `sqlite3 swiftchart.db ".backup '<dest>'"` (online and consistent) or copy all three files with writers stopped. This also matters for the cutover runbook's backup decision.
4. Not fixed here (bot not redeployed in an API-only cutover): the bot still runs its SQL on its own event loop, and `claim_telegram_dispatches` holds `BEGIN IMMEDIATE` while it scans `trade_ideas`. WAL reduces how long it waits; the remaining bot-loop lag (2.0 s under the injected fault) needs a separate bot change and approval.

## Read-only production checks to run before any approval

```bash
sqlite3 -readonly /opt/swiftchart/swiftchart.db 'PRAGMA journal_mode;'
grep -n "database is locked" <api log> <bot log> | tail -50
grep -nE "Forex scheduled scan|Forex timeframe worker|Forex lifecycle" <api log> | tail -20
grep -n "^FOREX_SCANNER_ENABLED" /opt/swiftchart/.env
```

For the failed gate window, line up the 2.04 s probe timestamp with the API log lines around it. A Forex scan start just before it supports finding 4; a lifecycle or scan burst alone supports finding 3.

## Remaining steps before another approved cutover attempt

1. On the owner's Mac, run the full gate for `5ed419c` against the private production-sized copy and Sentinel capture, with the bot writer pointed at a `255351c` checkout:
   `python scripts/crypto_soak.py --database "$private_frozen_db" --candles "$private_candles_dir" --sentinel-fixtures "$private_coingecko_capture_db" --bot-writer-root "$checkout_255351c" --output "$new_private_soak_directory"`
   Pack only with `--ref 5ed419cf7bb34620fc8dc24594b8e94ef3cc0f30`. Later documentation commits are not covered by the receipt.
2. Run the read-only checks above and settle finding 4 (production Forex worker) before trusting the `/health` margin.
3. The owner approves the WAL switch and the backup procedure change as part of a new cutover plan. No second cutover without that explicit approval.

Synthetic evidence summaries are in `docs/sentinel/evidence/sqlite-contention-2026-12-06.json`. Raw reports, traces and the fixture stayed outside Git in a temporary cloud container and are not retained.
