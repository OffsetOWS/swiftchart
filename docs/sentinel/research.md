# Sentinel research interface

Sentinel discovery, asset qualification, technical direction and an approved entry remain separate decisions. The homepage retains Qualified, Setups and Watchlist. Compact controls sort the displayed market set by liquidity, primary-pool volume, token market capitalization, daily performance or setup availability. Search retains the existing minimum-volume rule and local CoinGecko mint index.

USD stablecoins and their USD stablecoin wrappers are excluded from Sentinel's scanning universe, cached lists, search and direct asset routes. Exclusion uses verified CoinGecko identities and canonical mint addresses rather than price proximity to one dollar or arbitrary ticker text. Daily cached provider categories update the identity set within the existing request budget; verified bootstrap/previous classifications remain active during provider outages. Non-stable assets may still use USDC/USDT quote pools, and their USD price display is unchanged. These universe exclusions do not alter Forex or Hyperliquid strategies.

## Research data and scope

The asset route adds intelligence to the existing detail response. Overview and Technical Analysis are separate accessible tabs. Qualification remains an internal eligibility decision and a concise asset status; its separate research tab has been removed. Public analysis links identify a mint and market only; they exclude unrelated query parameters. Browser back/forward restores the selected mint.

CoinGecko pool relationships must verify the requested mint before additional metadata is retained. Pool volume, liquidity, transaction counts, age and DEX identity stay separate from token capitalization, FDV, total reserve and aggregate volume. Quote-token price changes are not borrowed from the base token. Buy/sell counts remain provider-reported pool information, not a token-wide directional signal. Missing optional fields remain absent or unavailable. Provider holder/restriction data is not a security guarantee.

Older saved snapshots can acquire metadata from a cached response only when mint, selected pool, price, liquidity, daily volume, capitalization and FDV exactly match. This does not make a network request, renew the timestamp or modify qualification. Raw responses and production data remain outside source control.

Personal saved assets use bounded, validated, account-scoped browser storage. The interface explicitly states that saves are on this device; this is not cross-device synchronization. No authentication, subscription or execution database schema changes were introduced.

## Decision evidence and deterministic explanations

The spot adapter still calls the existing strategy and decision gate. Its actionable output remains exclusively fresh, qualified spot-long ideas with strategy decision TRADE and entry status READY. Research generation runs after that decision; interpretation failure cannot change the engine result.

Research preserves the asset, timeframe, zones/sweeps, market regime, higher-timeframe bias, structure, rejected decisions, candidates, timestamps and strategy version. A content hash identifies the analysis version. The deterministic Trade Thesis is generated once and stored in Sentinel's separate asset payload; recurring reads do not call an LLM or regenerate a signal.

The stored thesis retains structured context, trigger, direction, entry, stop, targets, supporting evidence, conflicts, invalidation and conclusion. The Technical Analysis interface presents a compact signal ladder in place of the chart, followed by three substantive “Why this trade” paragraphs and explicit invalidation. The summary uses recorded context, the full trigger and entry explanation, stop/target calculation basis, every recorded risk and the conclusion without its duplicate risk sentence. Trigger/confirmation statements come from strategy output. Entry/target formulas are described only when their calculations match recorded levels; otherwise the missing calculation basis is stated. Target R values use the entry-zone midpoint and existing prices before costs. No qualification scores or new confidence percentages are invented. Validity dates are displayed only if supplied by the strategy; no trading action or execution integration is added.

On every read, qualification and freshness override stored research. Mismatched asset/timeframe/timestamp evidence is unavailable. A confirmed thesis must still match an approved opportunity's exact levels. Developing, disabled and rejected candidates cannot become approved chart entries; bearish observations never become spot shorts. Unqualified assets receive an explicit “not evaluated” explanation, not an invented technical rejection.

## Validation

The development preview uses synthetic regression candles evaluated by the unchanged bounce detector, with simulated qualification explicitly labeled. Confirmed/developing scenarios retain actual detector levels and opposing higher-timeframe risks. Their save/copy/share actions are disabled. Fixtures are imported only inside the Vite development guard and are absent from the production bundle.

Regression cases cover confirmed/developing/no-trade, disabled edges, bearish-only candidates, stale/unqualified/excluded assets, mismatched evidence, unknown calculations, missing optional values and exact-match snapshot hydration. Existing Forex, Crypto, execution-bot and agent tests remain part of the complete stage-one suite.

Browser checks cover search/sorting, saved-state persistence, mint/link copying, deep-link reloads, keyboard tabs, confirmed and developing signal cards, unavailable assessments, responsive layouts, both themes and navigation clearance. Private screenshots and raw replay evidence remain outside Git.

The captured CoinGecko sample contains no approved live spot-long opportunity, and live admission remains disabled. A replay with no opportunities is not proof of a successful live qualified trade. Controlled strategy scenarios are identified separately. No production deployment, subscription change, wallet integration, paper-trading addition or automated execution was performed.

## Coordinated release and rollback

Deploy compatible backend detail fields with the frontend as a coordinated candidate. Older/incomplete research responses fail closed to “assessment unavailable.” Review live qualification/admission configuration and a protected staging assessment before final production approval. Existing authentication/subscription behavior must be smoke-tested in its intended environment; offline regressions are not a live sign-in or payment test.

Sentinel can be independently disabled with SENTINEL_ENABLED=false and a normal backend restart. Preserve its separate database for diagnosis. If application rollback is required, restore prior reviewed backend/frontend artifacts through the normal process without overwriting subsequent trading database writes. No release approval or deployment is implied by this implementation.
