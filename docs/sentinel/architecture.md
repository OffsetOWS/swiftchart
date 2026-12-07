# Sentinel implementation

```mermaid
flowchart LR
  CG[CoinGecko Pro API] --> P[Rate limited provider and persistent cache]
  P --> D[Full active CoinGecko Solana catalog and mint/pool identity]
  D --> Q[Provisional metric and candle qualification]
  Q --> S[Separate Sentinel SQLite state and history]
  S --> A[Qualified spot-only strategy adapter]
  A --> E[Existing SwiftChart strategy rules]
  E --> L[Long READY TRADE outputs only]
  S --> API[Sentinel API]
  L --> API
  API --> UI[Native center Sentinel tab]
```

## Boundaries

`backend/app/sentinel/` owns its own settings, provider, cache, request counters, scan lease, observations, universe, qualification transitions and analysis. Its database is separate from the existing crypto/Forex databases. The existing exchange factory, scanner, strategy source, lifecycle, bot and execution paths are unchanged. No Sentinel trade is sent to paper trading, execution, wallets, Telegram or signing flows.

The provider uses the Pro API key header only. Settings use `SecretStr`; exceptions expose no response body, headers or credential-bearing URL. Every HTTP attempt, including retries, consumes persisted daily/monthly limits. A cycle budget bounds work. Cached reads do not consume provider credits. A database lease prevents concurrent workers on the same state database from multiplying scans; shared-state coordination across different database files/hosts is not provided.

Discovery uses the complete active `/coins/list?include_platform=true` catalog, selecting exact Solana platform mints. Native SOL maps explicitly to its canonical wrapped mint for pool analysis. Aliases are deduplicated by mint, never ticker. Catalog replacement is atomic and refuses an empty/invalid upstream index. Every indexed mint is checked through `/onchain/networks/solana/tokens/multi/{addresses}?include=top_pools` in batches of at most 50. There is no top-ranked-pool page cap. This covers active CoinGecko Solana listings, not every token ever minted onchain or every pool.

Token and pool identities must agree with the requested Solana mint. Quote-side assets use their own verified capitalization, FDV and pool price; the base token's daily percentage change is not reused for the quote. Catalog normalization preserves the existing candle and qualification rules, apart from the owner-requested general volume floor described below. Missing onchain data creates an explicitly unavailable, unqualified record rather than silently dropping a listed coin. A complete coverage receipt is saved only after all token batches succeed; failure retains the previous completed receipt and reports an error. Provider budgets still stop work and must be sized for the catalog and plan; a failed/budget-limited pass is never reported as complete.

Qualified/Setups/Watchlist browse lists expose eligible public rows. Search queries the entire local catalog index by name, ticker, CoinGecko ID or mint without a new upstream call per keystroke. Exact ticker matches rank first. It returns at most 50 matches with a total count and qualification/data status; engine diagnostics and candles are excluded from this response. Search does not grant qualification or trigger trades. Former listings remain in audit storage but leave the current browse/search universe. Stored snapshots age out and lose qualification at the freshness boundary.

## Qualification and analysis

Asset detail responses also include a deterministic, read-only qualification explanation. It uses the current configured thresholds, recorded metrics, completed candle counts and assessment status to explain passed, unmet and unconfirmed checks in plain language. It does not classify assets, enable admission or manufacture a trading rationale. Watchlist and stale assets are described explicitly; provider restrictions and price-consistency failures remain visible as understandable blockers. The detail screen displays this explanation below the chart and setup information.

The Sentinel chart opts into the shared chart renderer's signal overlay only for a fresh, fully qualified Long/TRADE/READY opportunity on the selected timeframe, with complete and consistently ordered entry/stop/target prices. A shaded entry zone and labeled entry, stop and target lines reuse the engine's exact values; vertical scaling includes every signal level. No historical entry arrow or entry time is invented. Missing/unready/stale opportunities produce no signal overlay. Sentinel supplies price precision for small token prices; other chart callers retain their default behavior. The development preview remains explicitly labeled sample data, including inside the chart.

The volume rule enforces a general **$200,000 minimum 24-hour USD volume** (updated from $1,000,000 on 6 December 2026) consistently across discovery, search, browse, asset detail, tier qualification (`ESTABLISHED`, `EMERGING`, `WATCHLIST`), candle qualification, and final admission. The metric is the selected Solana pool's 24-hour volume, matching the asset detail page. The boundary is inclusive; missing/invalid volume does not pass. It also filters search before the result limit/count and removes cached below-floor assets from public browse, search and detail access immediately. Full catalog indexing is retained so liquidity/volume changes can be detected on subsequent cycles. All existing market capitalization, liquidity, pool age, candle continuity, security, price-consistency, staleness, and strategy rules remain unchanged; lower tier-specific volume settings cannot override the general floor.

Initial tier metric hypotheses match the brief and can be configured using `SENTINEL_ESTABLISHED`, `SENTINEL_EMERGING`, `SENTINEL_WATCHLIST` JSON settings. Market cap and FDV remain separate. Positive activity, real completed/continuous/fresh candles, at least one sufficiently separated recent liquidity/volume observation and discovered-pool price consistency are required for admission. A provider-reported honeypot blocks admission. Unknown security/holder fields are shown as unverified; calibration of further holder/security rules remains pending.

Only established/emerging candidates that pass all checks can become qualified; watchlist assets do not enter automatic technical analysis. The explicit admission flag defaults off while the policy is under review. Qualified frames pass into `analyze_dataframe` using unchanged risk/strategy rules, then the existing decision gate. Only Long + READY + TRADE outputs can leave the adapter. No short-selling output is exposed for Solana spot. No strategy performance claim is made.

The source scanner requests 260 working bars and 220 higher-timeframe bars. Sentinel initially preserves those conservative coverage targets, including 1D context, rather than treating the scanner's 80-bar early-return floor as proof that every indicator is warmed up. Requests include an extra bar for the forming candle; daily history pages beyond the provider's single-request range. This target needs empirical compatibility review, not a strategy rewrite.

## API and UI

- `GET /api/sentinel/universe`: reads stored data only, adds freshness/qualification state and summary, omits bulk candles.
- `GET /api/sentinel/assets/{mint}`: exact mint lookup, stored candles, analysis and qualification history.
- `POST /api/sentinel/scan`: verifies the Supabase bearer token using `/auth/v1/user`; absent/unavailable configuration denies the scan. Schedules the shared cooldown/budget-controlled discovery task and returns 202. It cannot bypass budget or admission flags.

The worker starts only when `SENTINEL_ENABLED=true`; shutdown cancels its tasks. Both API and manual scan are disabled when the feature is off. The five equal navigation slots are Home, Scan, Sentinel, History, Account. The center shield uses the same 21px icon and label styling as the other tabs. Routes, browser history, reload, notifications and active-pill width recognize Sentinel.

The screen uses the existing terminal fonts, theme tokens, shared warning card and candlestick renderer. Its heading is Sentinel with a small Solana/Onchain label, an icon-only snapshot refresh and token search. The only primary filters are Qualified, Setups and Watchlist. Market rows show logo/monogram, name, ticker, precise price, 24-hour change and an available setup label. Established/Emerging remain internal classifications; rejected assets, discovery counters and policy diagnostics are not rendered in the market list. Liquidity, volume, pool age and qualification details stay inside the asset page. Missing metrics remain dashes with an incomplete-data notice; stale/unavailable warnings remain visible and qualified opportunities remain suppressed on a failed refresh. CoinGecko attribution remains subtle on list and detail views. The five-item navigation is unchanged.

## Configuration

Backend secrets come from environment variables or private `.env`/`backend/.env`, never `VITE_` variables. For the current isolated checkout, the owner's key is in the original checkout's private `backend/.env`; the investigation script loads that explicit path without copying the key into this branch.

Defaults: feature off, admission off, one-hour catalog/cycle refresh, two-hour stale boundary, ten candle candidates per cycle (`SENTINEL_MAX_CANDLE_ASSETS=10`), six-hour preserved candle assessment freshness window (`SENTINEL_CANDLE_FRESHNESS_SECONDS=21600`), 250 requests/cycle, 5,000/day, 150,000/month, 1.2 seconds between requests, one-hour separation for liquidity/volume observations. Valid candle and security assessments are preserved across rotation cycles until their freshness expiry (or immediately invalidated if the pool changes, liquidity collapses, volume falls below $200,000, or price consistency fails), preventing unnecessary qualification resets. While `SENTINEL_ADMISSION_ENABLED=false`, shadow-qualified assets run unchanged SwiftChart strategy evaluation into an internal `shadow_evaluations` table only; public API responses strip all shadow data and never publish unvalidated signals. The expanded local scan was sized after verifying the owner's current provider quota privately. Budgets are local controls and do not enable paid overages or change a subscription. Verify the intended deployment's quota before enabling the worker. Cached provider timestamps do not establish independent onchain verification. Candle slots rotate to least-recently-checked eligible candidates, avoiding a permanent top-volume prefix; catalog coverage and full technical-analysis coverage are recorded separately.

Enabling discovery is separate from enabling automatic admission. `SENTINEL_ENABLED=false` disables Sentinel independently. No existing authentication, Forex, crypto strategy or commerce flag is changed by this feature.
