# CoinGecko provider investigation

## Full catalog discovery update — 3 December 2026

The initial ranked-pool experiment below was a sample, not the required production discovery universe. The owner's requested scope is now all active CoinGecko-listed Solana coins. [Coins List](https://docs.coingecko.com/reference/coins-list) returns the complete active coin index with platform contracts in one response when `include_platform=true`. [Token market batches](https://docs.coingecko.com/reference/tokens-data-contract-addresses) accept up to 50 mints and `include=top_pools`. Requested mints are checked as both base and quote tokens; missing token data is explicitly recorded. Native SOL uses its canonical wrapped mint for pool data.

The active catalog was verified live, including `pump-fun` under its Solana mint. An isolated quota read verified that the broader batch schedule fits the current key's allowance. Credentials, quota responses, provider cache, catalog evidence and database remain owner-only outside Git. Search now uses the full local catalog index, independently of public qualification filters. This change does not enable admission or alter qualification thresholds. Historical sample measurements below remain historical and must not be described as the expanded scanner's current coverage.

Documentation checked on 2 December 2026. Authenticated responses were subsequently verified; see [actual experiment results](qualification-results.md). Documentation observations below are distinct from those live measurements.

## Documented interface

- [Megafilter](https://docs.coingecko.com/reference/pools-megafilter): paid `GET /api/v3/onchain/pools/megafilter` on `https://pro-api.coingecko.com`, authenticated with the `x-cg-pro-api-key` header. Discover the actual Solana network identifier from `/onchain/networks`; do not guess it. Pagination is up to 20 pools per page. Include base/quote token, network and DEX relationships. Initially sample without admission thresholds so missing fields and rejected assets can be measured.
- Market capitalization and FDV are separate fields. Megafilter exposes FDV, reserve, volume, age and transaction filters, but these cannot replace local validation of verified market capitalization.
- [Pool OHLCV](https://docs.coingecko.com/reference/pool-ohlcv-contract-address): use the pool's canonical address and explicit token mint selector. USD data supports hourly aggregation of 1 or 4, and daily data for higher-timeframe context. Responses use `[timestamp, open, high, low, close, volume]`; maximum 1,000 results. Older history pages use `before_timestamp` equal to the oldest returned timestamp minus one. No-trade intervals are omitted by default. Do not turn on synthetic empty intervals to make an asset appear strategy-compatible.
- Metadata, security and holder coverage must be checked against real token/pool responses. Unknown checks remain unknown. Provider timestamps and local retrieval timestamps must remain distinct.

## Investigation sequence

1. Confirm key access and network identifier, then capture a bounded, explicitly partial initial pool sample. Record request/page limits and actual API consumption.
2. Inspect pool/token relationships, verified capitalization missingness, liquidity, daily volume, transactions, pool age and supported holder/security fields.
3. Obtain 1H/4H/1D candles for representative pools. Check token orientation, complete bars, gaps, freshness and the existing 260/220-bar analysis requirements.
4. Expand paginated discovery within the verified request budget. Measure each provisional tier filter and report accepted/rejected examples, denominator and sample limitations.
5. Only then implement qualification/admission policy. No thresholds have been finalized or enabled.

## Local credential handoff

The owner entered `COINGECKO_API_KEY` into the Git-ignored original checkout's `backend/.env` (permissions 0600). This private file is not copied into source or displayed in logs. The integration worktree loads that explicit path for investigation. Never use a `VITE_` variable for this credential. Bounded authenticated provider calls have been made successfully; raw evidence stays outside Git.

## Competition reference

The [official Long Tail event](https://superteam.fun/earn/hackathon/long-tail) lists a 1–15 December build window and complimentary Analyst access for registered builders. Full track/submission requirements must be verified from the selected official track and Builder Kit before preparing the final submission; this initial check is not a submission-readiness claim.
