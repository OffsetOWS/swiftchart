# Sentinel release readiness

## Research interface validation — 3 December 2026

The research implementation and its data/decision boundaries are documented in [research.md](research.md). The final local candidate passes the complete stage-one backend/execution-bot/agent gate (624 tests), all 84 frontend tests and the production frontend build. No strategy, Forex, audited tracking or execution-engine source changes were made in this research pass.

Live CoinGecko overview data, exact-match cached enrichment, device-saved personal watchlists, safe public analysis links, keyboard research tabs and grouped qualification were checked locally. The synthetic development scenarios use actual existing detector outputs and are excluded from the production bundle. A private replay of five captured CoinGecko assets across ten timeframe assessments produced zero approved spot-long opportunities; it is not represented as a live qualified trading example.

Live admission remains disabled. Production sign-in/subscription smoke tests and a protected live qualified assessment remain environment-specific checks. No production deployment or production approval is claimed. The disable/rollback procedure remains below and is also summarized in the research document.



## Earlier validation record

Status: **local implementation and initial live investigation; not ready for production**.

The completed redesign is preserved on the integration branch. No production API, database, bot, frontend alias, deployment environment or public repository was changed.

## Verified locally

- Repository/redesign audit and isolated branch from `release/redesign` at `fe0ac2ee`.
- Real authenticated CoinGecko network, Megafilter, token metadata and OHLCV responses; bounded findings in [qualification-results.md](qualification-results.md).
- Dedicated center Sentinel route, shield icon and active state, equal-width navigation, search, tier filters, liquidity/volume/activity, qualification reasons, stored candles/analysis surfaces and attribution.
- Separate provider/universe storage and budgets, history, stale handling, independent disable switches and a long-only strategy adapter. Admission remains off.
- Frontend build passes; 69 frontend tests and 525 backend tests pass. Responsive verification passes at four widths in both themes (8 Sentinel scenarios), plus 44 existing redesign browser scenarios. Staged-file security, whitespace and direct private-key checks across source/built assets pass. This does not replace the required exact-candidate backend soak.
- Browser checks use captured real data plus explicitly isolated fixtures for states that live discovery did not produce. They make no writes to production services.

## Required before release

1. Validate full active CoinGecko Solana catalog discovery, 50-mint pool batches, missing-data records and plan-appropriate budgets in the intended runtime. The 3 December local implementation replaces the initial pool sample; it is not deployment approval. Calibrate the provisional policy, including candle context and independently meaningful security/concentration checks. Establish qualifying live examples without forcing a count.
2. Observe multiple real discovery cycles over time. Verify promotion/demotion, sustained liquidity/volume, stale handling, request consumption and runtime reliability. One snapshot is insufficient.
3. Exercise existing strategy outputs on genuinely qualified live/historical spot data, including invalidation, entry, stops, targets, RR and no unsupported shorts. No profitability improvement is established.
4. Verify production backend revision, deploy target and runtime environment. Verify Sentinel database path/permissions, first-install schema, backups, persisted budget/history behavior and restart/multi-process coordination against the intended deployment topology.
5. Verify live sign-in, existing subscriptions and data-provider failure behavior in staging. Existing commerce remains disabled and Forex remains paused; restoring a public Forex category requires its own configuration and regression evidence.
6. Commit the exact backend candidate, run the required offline crypto soak with a new private production-sized database/candle copy and intended release flags for at least 900 seconds after readiness, then follow normal backend packaging/preparation checks. The earlier redesign's frontend-only exception does not apply.
7. Deploy/validate a protected staging or preview artifact with the actual staged Sentinel backend. A local page and mocked browser scenarios do not establish a working public demonstration. Source edits after preview review need a new preview.
8. Record the prior backend artifact, Sentinel state backup and frontend deployment IDs for rollback. Have the owner review the concrete preview/readiness evidence before requesting production `ship it` under the existing release instructions.

## Rollback plan

First disable Sentinel with `SENTINEL_ENABLED=false` on the backend and restart through the normal deployment procedure; verify existing crypto/Forex APIs and workers remain healthy. Preserve Sentinel's separate database and request/history evidence for diagnosis. If a wider application rollback is necessary, restore the previously verified API artifact and reviewed frontend deployment using the normal backup/restore process; do not restore old trading databases over new production writes. Sentinel adds no columns to the existing crypto/Forex/Supabase databases.

No rollback has been executed. Deployment IDs, production state backups, exact-candidate soak receipt and production smoke tests are still pending. Do not treat this plan as evidence that a release passed.
