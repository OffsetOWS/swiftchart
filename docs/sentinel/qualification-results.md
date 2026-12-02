# Initial live qualification experiment

Measured 2 December 2026 at 22:35 UTC. These are actual CoinGecko Pro responses, not demo assets. The sample is bounded and is not a census of Solana.

The experiment requested three pages each of liquidity-ranked and 24-hour-volume-ranked Solana pools, without market-cap/FDV admission filters. It found **120 pools and 117 distinct base-token mints**. Repeated pools were deduplicated and the most liquid discovered pool represented each mint. The final cycle used **18 HTTP requests**, including metadata and paginated candles for two candidates. Earlier raw-response and transport probes were separate API consumption; 18 is not total session usage.

## Cumulative metric stages

Each column applies that provisional tier's thresholds cumulatively to the same 117 mints. Columns overlap and must not be added.

| Stage | Established hypothesis | Emerging hypothesis | Watchlist hypothesis |
| --- | ---: | ---: | ---: |
| Discovered unique base mints | 117 | 117 | 117 |
| Reported market cap meets threshold | 3 | 3 | 4 |
| Then liquidity meets threshold | 2 | 2 | 2 |
| Then daily volume meets threshold | 2 | 2 | 2 |
| Then pool age meets threshold | 2 | 2 | 2 |
| Then positive 24h transactions | 2 | 2 | 2 |
| Fully qualified for automatic scans | **0** | **0** | Not eligible for automatic scans |

Final exclusive states: **115 EXCLUDED, 2 WATCHLIST, 0 ESTABLISHED, 0 EMERGING**. The two watchlist assets meet Established metric hypotheses but are not admitted. Missing/zero/invalid capitalization affected 113 mints. Other reasons overlap: unavailable liquidity affected one, unavailable/zero volume affected ten, unavailable/zero transactions affected ten, and one asset fell below the watchlist metric floor.

## Representative outcomes

| Asset identity | Outcome | Evidence |
| --- | --- | --- |
| SOL, mint `So11111111111111111111111111111111111111112`, pool `Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE` | Accepted by metric stages; WATCHLIST overall | 260 complete 1H bars, 260 complete 4H bars, 215 daily bars. The conservative existing 220-bar daily context target is not met. Sustained observations are also pending; automatic admission is disabled. |
| cbBTC, mint `cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij`, pool `HxA6SKW5qA4o12fjVgTpXdq2YnZ5Zv1s7SB4FFomsyLM` | Accepted by metric stages; WATCHLIST overall | Same coverage counts: 260 / 260 / 215. No automatic strategy output is published. |
| SPCX, mint `2L2eyBFTp5gygZ4xnqBNkpBWPtyy9Sv1dhRpofYoiAWn`, pool `53LAUz28ig1r48dBMahiGDfqUcLDoFvjjpJKY3BWU5TN` | EXCLUDED | Missing reported market capitalization. FDV is not used as a replacement. |
| USDG, mint `2u1tszSeqZ3qBWF3uNGPFc8TzMk2tdiwknnRMWGWjGWH`, pool `EXMcKF76kmBUH8xZ5fi1jv3ezh3eVQCeL4rQbpjCRxvF` | EXCLUDED | Missing pool liquidity. |

Symbols are display labels, not identity claims; contracts above identify the exact observed assets. A symbol can refer to unrelated tokens.

## What the experiment changed

The first daily-candle fetch returned 182 bars despite a requested 221. CoinGecko's documented per-request date-range limit explains why the adapter must paginate. Fetching older real bars increased coverage to 215, still below the target. The implementation pages with `before_timestamp = oldest - 1`, selects the mint explicitly, checks metadata identity between pages and rejects synthetic/malformed/duplicate/gapped/stale candle input.

The separate first liquidity-only probe found 60 pools with no reported capitalization; its three diagnostic candle samples also exposed sparse/gapped histories. Neither a high liquidity ranking nor a high volume ranking establishes eligibility.

## Limits and follow-up evidence

- Thresholds remain configurable hypotheses. The 90-day Emerging age floor and 220 daily-bar context target can conflict; do not silently shorten strategy context to inflate membership.
- No fully qualified live asset or live strategy opportunity was established. Strategy adapter tests use explicitly isolated fixtures; they do not demonstrate a live trading edge.
- One cycle cannot establish universe stability, sustained liquidity, longer-term volume consistency, promotion/demotion reliability or profitability. The service records observations/history for subsequent assessment rather than inventing prior evidence.
- Holder/security fields were observed in token metadata, including `unknown` honeypot values and provider-reported holder distributions. Those are not independently validated safety guarantees. Detailed admission rules for concentration/security require additional evidence.
- Discovery is base-token-only in two bounded pool rankings; other pools/tokens and alternate historical pool coverage may be absent. Broader coverage and calibration are pending. No target asset count is imposed.
- Raw responses, provider cache, request counters and snapshots remain in owner-only local artifacts outside Git. No API credential is present in this report.

Reproduce with `scripts/sentinel_discovery.py --env-file <private-backend-env> --output <private-directory> --pages 3` using the project's backend Python environment. The script refuses evidence output inside this repository.
