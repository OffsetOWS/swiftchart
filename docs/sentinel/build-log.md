# Sentinel build log

## 3 December — qualification explanations and chart signals

- Added plain-language explanations on individual asset pages below the chart and setup information. They show measured values against current thresholds, completed candle coverage and qualification readiness, including clear Watchlist and stale states. Explanation generation is read-only and does not change qualification or strategy decisions.
- Added opt-in signal rendering for Sentinel: shaded entry zone, entry bounds, stop-loss and both targets, using the selected timeframe's existing confirmed long opportunity. Invalid/incomplete/unready/stale ideas draw no signal. The chart scale includes the complete signal range and small token prices retain meaningful precision. Forex callers keep their existing default chart behavior.
- Verified real Watchlist explanations and the explicitly labeled development opportunity preview in both themes, including timeframe changes. The preview's explanatory evidence is clearly marked sample data; no synthetic signal was added to live data. Backend: 542 tests passed. Frontend: 76 tests passed. Production build and whitespace checks passed; development sample data is absent from production bundles. No deployment or release soak was performed.

## 3 December — owner-requested general volume floor

- Added a configurable general $1,000,000 minimum in selected-pool 24-hour USD volume (later updated to $200,000 on 6 December 2026), inclusive at the boundary. It gates every tier and final admission; unknown/invalid volume fails closed. Other qualification and trading rules are unchanged.
- Applied the same floor to existing cached public rows, catalog search before its limit/count, and public detail lookup. The full private catalog/history remain available for subsequent refreshes; reads do not rewrite prior evidence. Low-volume tokens do not reach new candle qualification.
- Backend regression suite: 538 passed, including 29 Sentinel cases covering threshold boundaries, unknown volume, cached qualification invalidation, search pagination and direct detail access. No production deployment or release soak performed.

## 3 December — complete CoinGecko Solana catalog

- Replaced the six ranked-pool pages with the complete active CoinGecko Solana mint catalog and 50-mint onchain market batches. Native SOL is explicitly mapped to its wrapped pool identity; symbols never determine identity. Base/quote orientation and token-specific capitalization remain explicit.
- Added a durable catalog index and local catalog-wide search. Exact tickers rank first; short text queries do not match thousands of unrelated mint suffixes. Search results show qualification/data status, and never admit a coin or trigger a trade. Missing onchain coverage is recorded rather than omitted. Normal browse filters and qualification thresholds remain unchanged.
- Retained budget/cache/lease controls, added a discovery scope for the first catalog migration, and rotated candle slots across eligible candidates. Catalog market checks and partial technical checks have separate internal receipts. Sized the broader local schedule only after verifying the provider quota privately; no subscription or overage setting was changed.
- Completed an authenticated full catalog pass in the isolated local database. Coverage and representative token evidence are in owner-only artifacts outside Git. This replaces the initial sample as the local discovery universe; it does not establish production or full technical-analysis readiness.
- Full backend regression run: 533 passed. Final expanded Sentinel subset after follow-up fixes: 25 passed. Frontend: 72 passed; production build passed. Private coverage evidence is separate from these fixture tests. No deployment, production database change or release soak was performed.

## 2 December 2026 — Phase 1

- Read the release brief and navigation requirements before changing application source.
- Located the completed terminal redesign on `release/redesign`, commit `fe0ac2ee2c015a0da04362aa48f5fbbd9c9ba120`. The original chat checkout is an older payments/preservation branch with unrelated uncommitted changes; it is not the integration base.
- Created an isolated managed worktree and branch `codex/sentinel-integration` from that exact redesign commit. No original working files were overwritten, reverted, staged or deleted.
- Verified remote default branch `main` at `c510294c3e5abe35c3c4cfa9ca77720ba1371693`; the public frontend release manifest reports `3d3d5dcb56337f1dd000f21682bd43a320d0bbce`. These identify different things: remote branch tip and deployed frontend artifact. No production backend revision has been verified.
- Reused the existing redesign release notes and crypto release gate. The earlier frontend-only soak exception does not cover a Sentinel backend release.
- Confirmed no existing Sentinel/CoinGecko service or local CoinGecko credential in the inspected environment. Requested secure local key configuration. No discovery experiments or qualification counts have been produced.

See [repository audit](repository-audit.md) and [provider investigation](provider-investigation.md).

## 2 December 2026 — Initial implementation and evidence

- Owner configured a private backend key locally; Pro API access verified without displaying/copying the credential into source.
- Verified network identifier `solana`, Megafilter relationships, token metadata and real 1H/4H/1D responses. Expanded the initial liquidity-only probe to two rankings. Fixed real historical pagination after observing the six-month per-request range cap.
- Implemented an independent provider, persistent cache/request budgets/scan lease, provisional qualification/history/observations, stale suspension, a spot-only existing-strategy adapter and authenticated manual discovery. Feature and automatic admission default off. Existing crypto/Forex/strategy source is unchanged.
- Added native center Sentinel navigation on the completed terminal redesign, with its dedicated route/active state, categories/search/sorting, metrics, qualification detail, chart/technical surfaces and attribution. No new execution/paper/wallet/bot flow.
- Live cycle: 120 pools, 117 base mints, 115 excluded, 2 watchlist, 0 admitted; 18 HTTP requests for the final cycle. Metrics-only accepted SOL/cbBTC remain unqualified with 215/220 daily bars and no sustained observation history. No counts or signals were fabricated.
- Final local validation: **525 backend tests passed** (including 16 Sentinel tests), **69 frontend tests passed**, production frontend build passed, **44 existing redesign browser scenarios passed**, and **8 Sentinel viewport/theme scenarios passed** (320/390/768/1440 pixels in dark/light modes). Staged-file security, whitespace and direct private-key checks across source/built assets passed. Existing framework/dependency deprecation warnings remain. These are local checks, not production smoke tests or the required backend soak.
- No production deployment or admission enablement. See [release readiness](release-readiness.md) for unresolved evidence and rollout/rollback boundaries.

## 3 December 2026 — Sentinel presentation cleanup

- Removed the requested identity, security/concentration and qualification-history sections from the public asset detail. Backend records remain intact.
- Added an explicitly labeled, development-only opportunity preview for layout review. Its sample fixture is excluded from production bundles; it is not live qualification or trade evidence.
- Simplified the market page to Sentinel/Solana heading, icon refresh, search and Qualified/Setups/Watchlist filters. Rows now show token identity, price, 24h change and a ready-setup label. Removed promotional copy, counters, sort controls, rejected-asset browsing, tier tabs, coverage notices and policy messages.
- Detailed metrics and data-related qualification breakdown remain in asset detail; internal policy controls are suppressed in the presentation. Snapshot refresh is a read-only GET. Existing backend qualification, discovery, persistence and strategy files are unchanged.
- Frontend unit suite: 72 passed. Local browser review covered both themes, all three filters, search/empty states, detail navigation, attribution and refresh. Production bundle builds and excludes the development fixture. No deployment or release-soak claim is made.
