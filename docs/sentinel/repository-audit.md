# Sentinel repository and redesign audit

Audit date: 2 December 2026. This is a source/deployment-identity audit, not production release approval.

## Integration baseline

| Item | Verified finding |
| --- | --- |
| Repository | `OffsetOWS/swiftchart`; separate Agent Swift remote also exists |
| Remote default/production branch | `origin/main`, `c510294c3e5abe35c3c4cfa9ca77720ba1371693`, verified with `git ls-remote` |
| Public frontend artifact | `https://swiftchart.xyz/release.json` reports `3d3d5dcb56337f1dd000f21682bd43a320d0bbce` |
| Completed new build | `release/redesign`, `fe0ac2ee2c015a0da04362aa48f5fbbd9c9ba120`, local and remote refs match |
| Integration branch | `codex/sentinel-integration`, based on that redesign |
| Backend production revision | Unverified; a frontend release manifest does not establish the running API revision |

The redesign checkout was clean. It includes terminal styling, Home overview, chart-backed trade details in a compact sheet, Scan opportunities, closed History outcomes, a persistent white/dark theme switch, and preview-local authentication callbacks. Source is `frontend/`, not the showcase/marketing copies. Existing auth remains in place. Forex is paused behind `VITE_FOREX_ENABLED`; commerce is disabled. Do not merge the unrelated paid-plans work to obtain Sentinel.

The original chat checkout is `codex/preserve-local-work-before-paid-launch` at `98b31f33`. Its 41 modified tracked files, 26 tracked research deletions, and 832 untracked files predate this task. The [complete path inventory](original-working-tree.txt) records that state without reading credential values or private databases. Existing payment review documentation already explains its crypto, Forex, agent, history and unrelated-project groups. No stashing, resetting, restoring, staging or cleanup was performed there.

## Existing application

| Area | Source and integration implications |
| --- | --- |
| Frontend | React 19/Vite 6 SPA; `App.jsx` routes paths, `MobileDemo.jsx` owns shared shell and tabs, `global.css` plus `terminal.css` supply the completed redesign. Lucide icons and existing chart/state components can be reused. Both route parsing and active-pill geometry currently assume four tabs. |
| API | FastAPI in `backend/app/main.py`; routes under `/api`; separate market-data, strategy, lifecycle and Forex modules. Startup starts crypto scanner/lifecycle and optional Forex workers. |
| Hyperliquid discovery | `exchanges/hyperliquid.py` loads exchange market metadata. `services/market_data.py` caches markets for 1,200 seconds. `services/scanner.py` normalizes active symbols, deduplicates within an exchange, applies perpetual-volume filtering and selects rotating windows. This symbol-based perpetual workflow must not become the identity or admission policy for Solana spot assets. |
| Crypto scanning | 120-second cache/loop, up to 45 markets per 4H window (24 for 1H), concurrency 8. Prefilter and full analysis request 260 candles. Higher-timeframe context requests 220 candles: 1H uses 4H/1D, 4H uses 1D. A source minimum of 80 bars exists; that minimum alone is not evidence of full indicator readiness. |
| Strategy | Existing `analyze_dataframe` and decision engine generate regime, bias, zones, entries, stops, targets, RR, rejection reasons and archived evidence. Preserve rules. Sentinel needs a separate data adapter and spot-only output gate; short candidates must not be published. Audit higher-timeframe coverage and complete/continuous candles before strategy admission. |
| Canonical candles | Exchange cache marks candle completeness using request time and interval. The CoinGecko adapter validates mint/pool identity, orders bars chronologically, rejects duplicates, excludes incomplete bars and verifies timestamp spacing/freshness. Missing-data evidence is preserved; admission never uses synthetic gap filling. |
| Database | Core market/history and Forex storage use SQLite, not a generic SQLAlchemy/Postgres backend. `utils/database.py` explicitly rejects non-SQLite URLs. Forex maintains persisted candles, locks, per-candle evaluations and lifecycle records. Supabase is used separately for frontend identity/profile and existing user trade integration. Do not migrate existing stores as part of this feature. |
| Background work | API-process async crypto scan/lifecycle loops; Forex per-close/lifecycle workers; separate bot dispatch processes. Sentinel must have its own enable flag, schedule, rate budget and persistence, and must not enroll Solana assets in perpetual execution/Telegram paths. |
| Deployment | `vercel.ts` uses deployment-provided backend origin for API/health rewrites, public release SHA, and disabled Git deployments. `scripts/deploy_frontend.sh` validates project/artifact and separates protected preview from production promotion. Backend packaging/preparation has an exact-candidate offline crypto soak requirement. |

## Release constraints and unresolved evidence

- At audit start no provider key was configured locally. The owner subsequently supplied it through a private environment file. Initial authenticated response experiments and real counts are now documented in `qualification-results.md`; final threshold calibration and qualifying live examples remain pending.
- Thresholds in the brief are hypotheses. Missing market capitalization cannot be filled with FDV. Holder/security fields remain unavailable until actually verified.
- A complete Sentinel release changes the backend and cannot use the earlier frontend-only soak exception. Follow `docs/crypto_release_gate.md` with an exact committed candidate and private production-sized database/candle artifacts.
- The existing redesign release instructions reserve production promotion for a later explicit `ship it` after protected-preview review. This task has not deployed anything.
- Preserve the current paused Forex setting during development. Restoring three public market categories requires deliberate release configuration and Forex regression evidence; this audit has not enabled it.
- Production API/backend identity, credentials, live database schema readiness, provider limits, preview deployment, mobile review, soak, rollback receipt and real sign-in/subscription checks remain unverified.

## Next sequence

1. Verify authenticated CoinGecko Solana Megafilter, token/pool metadata and historical OHLCV responses; retain private raw evidence with no credentials.
2. Measure provisional qualification stages against those responses; report real counts, missingness and pagination limits before finalizing filters.
3. Add separately disabled provider/universe/strategy services, then the native Sentinel view. Navigation order is Home, Scan, Sentinel, History, Account, with one center shield/radar entry.
4. Run source regression, provider-failure, security and responsive checks; prepare exact-candidate soak and staging/rollback evidence before any production promotion.
