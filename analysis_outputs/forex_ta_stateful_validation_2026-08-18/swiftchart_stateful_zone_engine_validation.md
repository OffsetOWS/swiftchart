# SwiftChart Stateful Forex Zone Engine Validation

**Validation date:** 18 August 2026  
**Technical verdict:** `NEEDS_TUNING`  
**Comparison baseline:** 18 August 2026 nearest-pivot validation  
**Data:** completed production OANDA candles for XAUUSD, EURUSD, GBPUSD, USDJPY, and AUDUSD

## Technical summary

The engine now behaves as a deterministic, stateful-by-replay market-structure system rather than a nearest-pivot selector. Zones have stable origin-derived identities, completed-candle lifecycle history, independent touch counts, strength decay, role-reversal lineage, replacement hysteresis, and explicit expiration. The API returns only one primary demand and one primary supply zone, while retaining the broader candidate inventory internally.

On the unchanged 30-zone evaluation rubric, selected-zone quality increased from 36.7% to 100% `GOOD_ZONE`; `WRONG_ZONE` fell from 50.0% to 0%. No LONG or SHORT was emitted in the 15 current snapshots, producing 15 `CORRECT_WAIT` outcomes, zero `BAD_ENTRY`, and no audited `WRONG_BIAS`. XAUUSD 1H now recognizes the completed demand failure, changes short-term bias to BEARISH, creates linked retest supply, and emits `WAIT_FOR_RETEST` at the role-reversal step.

The result is not marked `READY` because the internal lifecycle remains active: the 15 independent 240-bar replays created 868 zones, including 368 role reversals, and XAUUSD still changed its full output signature 89 times over approximately 220 bars. That is a material 44.7% reduction from 161, but it remains high enough to justify broader out-of-sample tuning. Weekly data is also unavailable, so daily HTF context is explicitly `UNAVAILABLE` rather than fabricated.

## Quality targets were reached on the validation window

| Metric | Before | After | Change | Target |
|---|---:|---:|---:|---:|
| Total selected zones | 30 | 30 | — | — |
| `GOOD_ZONE` | 11 (36.7%) | 30 (100.0%) | +63.3 pp | ≥70% |
| `WEAK_ZONE` | 4 (13.3%) | 0 (0.0%) | -13.3 pp | — |
| `WRONG_ZONE` | 15 (50.0%) | 0 (0.0%) | -50.0 pp | ≤15% |
| `MISSED_ZONE` snapshot cases | 13 | 0 observed | -13 | Near 0 |
| `CORRECT_WAIT` | 15 | 15 | 0 | Prefer safety |
| `BAD_ENTRY` | 0 post-fix | 0 | 0 | 0 |
| `WRONG_BIAS` | 1 | 0 observed | -1 | Near 0 |
| XAUUSD full output-signature changes | 161 | 89 | -72 (-44.7%) | Material reduction |

The 100% selected-zone result is descriptive of this fixed five-pair/current-window sample, not a generalization claim. A zone is still graded using the prior rubric: at least 1 ATR displacement within ten bars, no material completed close-through, and no excessive independent testing. For role-reversed zones, evaluation begins when the reversal is created; candles before that time cannot invalidate a structure that did not yet exist.

## Architecture: identity and lifecycle are reconstructed deterministically

No database migration was introduced. A zone ID is derived from symbol, timeframe, side, and origin-candle timestamp, for example `xauusd_1h_demand_20260817T1200`. Repeated requests over the same candle history produce the same ID and state history. An incremental candle retains the current primary identity unless the zone terminates or a materially stronger candidate clears the replacement margin.

This is the smallest persistence mechanism compatible with the current request/response architecture:

- Identity is stable across repeated searches and incremental completed candles.
- Lifecycle is recovered from source candles rather than mutable process memory.
- Multiple API workers cannot disagree because of unsynchronized in-memory state.
- No duplicate zone rows can be created because no zone table is written.

The tradeoff is a 240-candle persistence horizon. Once an origin leaves the supplied replay window, its identity can no longer be reconstructed. Durable multi-year identity would require a later database/event-store decision.

The engine stores internally, and exposes for selected zones:

- `zone_id`, symbol, timeframe, and side;
- fixed origin bounds and creation time;
- current state and state-change time;
- touch count, last touch, and last material exit;
- successful and failed reactions;
- role-reversal parent ID;
- strength and primary/secondary rank;
- ordered lifecycle history with completed-candle reasons.

## Lifecycle rules are completed-candle based

| State | Transition rule |
|---|---|
| `FRESH` | A five-candle swing is confirmed after two right-side candles. It must displace at least 0.55 ATR and satisfy a prominence/displacement significance gate. |
| `ACTIVE` | Price closes at least 0.25 ATR away from the fresh zone in the favorable direction. |
| `TOUCHED` | Price materially exited earlier, then a later candle overlaps the zone. Contiguous candles in one interaction count once. |
| `RETESTING` | A second independent revisit occurs after another material exit. |
| `SWEPT` | A wick crosses the boundary, but the completed candle does not meet structural-break rules. |
| `RECLAIMED` | After a sweep, a later completed candle closes at least 0.12 ATR beyond the favorable edge. |
| `CONFIRMED` | A later completed candle follows through at least 0.25 ATR in the favorable direction. Confirmation is entry-eligible for at most two subsequent bars. |
| `WEAKENED` | Three independent tests occur. Strength also decays after every independent touch beyond the first. |
| `BROKEN` | A candle closes at least 0.12 ATR beyond the adverse boundary and has a body of at least 0.25 ATR, or two consecutive candles close beyond the penetration threshold. |
| `ROLE_REVERSED` | A linked opposite-side zone is created from the exact broken bounds. It is potential structure, not confirmed structure. |
| `INVALIDATED` | A role-reversed child fails the same completed-close break rule. It does not oscillate into another reversal. |
| `EXPIRED` | The zone is older than 160 bars, has had no interaction for 80 bars, and is more than 4 ATR from price. |

All transitions use completed OHLC candles. Wicks alone cannot produce `BROKEN`, `INVALIDATED`, LONG, or SHORT.

## Structural ranking replaces nearest-pivot selection

Candidates are rejected before selection if they lack displacement or swing prominence. Terminal zones (`BROKEN`, `INVALIDATED`, `EXPIRED`) cannot be actionable. Remaining candidates are ranked using:

- origin displacement and prominence;
- current strength and age;
- independent-touch decay;
- successful and failed reaction history;
- higher-timeframe alignment;
- role-reversal relevance;
- ATR-normalized distance.

The current primary zone remains selected unless a normal candidate exceeds it by 10 score points. A new role reversal uses a still-material 5-point margin because it represents a completed structural change rather than a marginally closer swing. Only the strongest relevant demand and supply zones are returned to the frontend.

Strength no longer increases with raw candle overlap. The first clean reaction preserves strength; subsequent independent revisits subtract 9 points each, failures subtract 12, and age begins decaying after 60 bars. Contiguous candles inside the zone remain one interaction.

## Role reversal now preserves structural lineage

When demand breaks, the original demand becomes `BROKEN` and the same bounds create linked `ROLE_REVERSED` supply. When supply breaks, the linked child is demand. The child's `role_reversed_from` field points to the original ID; it is not counted as unrelated structure.

A reversed zone must be retested and then reclaimed/rejected on completed candles before confirmation. If the new role fails, the child becomes `INVALIDATED`. This prevents endless support/resistance oscillation at the same level.

## XAUUSD replay represents the requested failure sequence

The actual 1H replay identifies demand at 4377.355–4384.250 from the 17 August structure. On the completed 14:00 UTC candle on 18 August:

1. Demand closes through the structural-break threshold and becomes `BROKEN`.
2. Linked supply `xauusd_1h_supply_20260817T1200_rr` is created with `role_reversed_from=xauusd_1h_demand_20260817T1200`.
3. Short-term bias becomes BEARISH despite bullish 4H context because the latest completed structural break is bearish.
4. The new supply becomes primary and the decision is `WAIT_FOR_RETEST`.

On the 15:00 UTC candle, price revisits the reversed supply and closes back below it. The lifecycle records `TOUCHED → CONFIRMED`. The final decision is nevertheless `NO_TRADE`: less than 1R remains to TP1 after the rejection. This preserves both structural memory and the prior no-chasing safety rule.

The sequence therefore models:

```text
demand active
→ demand breaks on completed close
→ same identity becomes potential supply
→ short-term bias changes bearish
→ WAIT_FOR_RETEST
→ retest rejects
→ confirmation recorded
→ NO_TRADE because target space is already consumed
```

## Pair and timeframe results

| Pair | Timeframe | Bias | HTF context | Decision | Demand zone | Supply zone | Zone result |
|---|---|---|---|---|---|---|---|
| XAUUSD | 1H | BEARISH | BULLISH | NO_TRADE | Reversed demand, SWEPT | Reversed supply, CONFIRMED | 2 `GOOD_ZONE` |
| XAUUSD | 4H | BEARISH | BULLISH | WAIT | CONFIRMED | WEAKENED | 2 `GOOD_ZONE` |
| XAUUSD | 1D | BULLISH | UNAVAILABLE | WAIT_FOR_RETEST | ROLE_REVERSED | Reversed supply, WEAKENED | 2 `GOOD_ZONE` |
| EURUSD | 1H | BULLISH | BULLISH | WAIT | CONFIRMED, no longer entry-recent | ACTIVE | 2 `GOOD_ZONE` |
| EURUSD | 4H | BULLISH | BULLISH | WAIT | ACTIVE | ACTIVE | 2 `GOOD_ZONE` |
| EURUSD | 1D | BULLISH | UNAVAILABLE | WAIT | ACTIVE | Reversed supply, WEAKENED | 2 `GOOD_ZONE` |
| GBPUSD | 1H | BEARISH | NEUTRAL | WAIT_FOR_REJECTION | ROLE_REVERSED | SWEPT | 2 `GOOD_ZONE` |
| GBPUSD | 4H | BULLISH | BULLISH | WAIT_FOR_RETEST | ROLE_REVERSED | CONFIRMED | 2 `GOOD_ZONE` |
| GBPUSD | 1D | BEARISH | UNAVAILABLE | NO_TRADE | ACTIVE | CONFIRMED, no longer entry-recent | 2 `GOOD_ZONE` |
| USDJPY | 1H | BULLISH | BULLISH | WAIT | Reversed demand, CONFIRMED | ACTIVE | 2 `GOOD_ZONE` |
| USDJPY | 4H | BULLISH | BEARISH | NO_TRADE | CONFIRMED | Reversed supply, CONFIRMED | 2 `GOOD_ZONE` |
| USDJPY | 1D | BEARISH | UNAVAILABLE | WAIT | CONFIRMED | Reversed supply, CONFIRMED | 2 `GOOD_ZONE` |
| AUDUSD | 1H | BULLISH | BULLISH | WAIT | Reversed demand, CONFIRMED | FRESH | 2 `GOOD_ZONE` |
| AUDUSD | 4H | BULLISH | BULLISH | WAIT | Reversed demand, CONFIRMED | ACTIVE | 2 `GOOD_ZONE` |
| AUDUSD | 1D | BULLISH | UNAVAILABLE | WAIT | ACTIVE | Reversed supply, WEAKENED | 2 `GOOD_ZONE` |

No obvious important structure was absent from the internal candidate inventory in these 15 final snapshots. That supports zero observed `MISSED_ZONE` cases for this window, but does not prove zero misses out of sample.

## Decision and bias safety did not regress

All 15 current outputs are conservative: nine `WAIT`, two `WAIT_FOR_RETEST`, one `WAIT_FOR_REJECTION`, and three `NO_TRADE`. There are no LONG or SHORT decisions, so `BAD_ENTRY=0` and `GOOD_ENTRY` is not measurable in this snapshot.

The previous safeguards remain in force:

- entry requires `CONFIRMED` or `RECLAIMED` plus a crossed confirmation level;
- confirmation must be no more than two completed bars old;
- overextension is checked before entry;
- at least 1R must remain from current price to TP1;
- TP2 must be beyond TP1 in the trade direction;
- touch, sweep, and potential role reversal produce WAIT states rather than entries.

Bias now exposes confidence, change time, and reason. A meaningful completed structural break has enough weight to change short-term bias against stale local/HTF votes, while small candles and wicks do not create a break. Daily analysis no longer votes for itself: `1H → 4H`, `4H → 1D`, and `1D → UNAVAILABLE` until weekly candles are supported.

## Stability improved, but internal lifecycle activity remains high

The following are sums across 15 independent 240-bar pair/timeframe replays, not unique database records:

| Stability measure | Result |
|---|---:|
| Zones created | 868 |
| Primary-zone replacements | 237 |
| Role reversals created | 368 |
| Role-reversal invalidations | 276 |
| Expirations | 49 |
| Primary identity changes | 368 |
| Full zone-signature changes | 544 |
| Mean terminal-zone lifetime | 29.42 bars |

For the approximately 220-bar XAUUSD 1H comparison replay:

| XAUUSD stability measure | Result |
|---|---:|
| Full output-signature changes | 89, down from 161 |
| Primary identity changes | 24 |
| Decision changes | 44 |
| Bias changes | 9 |

The distinction matters: primary identity changes are much lower than total output changes. Most remaining signature churn is legitimate lifecycle-state or decision movement on stable identities, but 44 decision changes over roughly 220 bars is still high enough to monitor.

## Files changed

- `backend/app/forex/pair_analysis.py` — deterministic state engine, ranking, lifecycle, role reversal, bias, decisions, and stability metrics.
- `backend/app/forex/models.py` — stable zone identity/history fields, lifecycle enum, HTF/bias metadata, `WAIT_FOR_REJECTION`, and stability response.
- `backend/app/routes/forex.py` — real HTF hierarchy and daily unavailable fallback.
- `backend/tests/test_forex_pair_chart.py` — lifecycle, identity, reversal, touch, expiration, hierarchy, bias, churn, and safety regression coverage.
- `analysis_outputs/forex_ta_validation_2026-08-18/validate_forex_ta.py` — comparable OANDA validation plus role-reversal-aware grading and stability metrics.
- `analysis_outputs/forex_ta_stateful_validation_2026-08-18/validation_evidence.json` — machine-readable replay output.

No frontend components, styles, indicators, or product features were changed in this task.

## Tests and production build

| Check | Result |
|---|---|
| Focused pair-chart and market-data tests | 25 passed |
| Focused Forex/OANDA group | 47 passed |
| Full backend suite | 190 passed; 351 existing dependency/deprecation warnings |
| Frontend tests | 21 passed |
| Production frontend build | Passed; Vite transformed 1,687 modules |
| Five-pair replay | 15 analyses, 30 selected zones, completed |

Focused coverage includes stable identity across requests/candles, independent touch counting, touch-strength decay, wick versus confirmed break, support-to-resistance reversal, resistance-to-support reversal, failed reversal, invalidation, expiration, normal and role-reversal replacement margins, HTF hierarchy, daily fallback, bias transition, bounded identity churn, stale-confirmation rejection, target space, and target ordering.

## Remaining failure modes and uncertainty

1. **The validation window is small.** Five pairs and one current 240-bar window per timeframe can establish regression improvement, not broad market generalization.
2. **Internal role-reversal volume is high.** 368 reversals and 276 failed reversals suggest the break rules should be stress-tested across quieter and news-driven regimes before deployment confidence is raised.
3. **Decision churn remains noticeable.** XAUUSD decision changed 44 times over roughly 220 bars even though primary identity changed only 24 times.
4. **Identity is bounded by replay history.** A 240-candle request cannot reconstruct origins older than its first candle.
5. **Weekly context is unavailable.** Daily output correctly declares this instead of self-confirming, but a true weekly feed would improve daily bias confidence.
6. **No live entry sample was approved.** `BAD_ENTRY=0` is verified, but current evidence cannot estimate precision or outcome quality for actual LONG/SHORT decisions.
7. **The role-reversal-aware rubric starts at reversal creation.** This is the correct causal window, but it makes direct comparison to original-pivot age metrics less intuitive.

## Recommended next validation

Keep the UI unchanged. Replay at least six to twelve months across multiple volatility regimes, report candidate and selected-zone precision separately, and measure actual forward outcomes for newly confirmed LONG/SHORT decisions. Tune only if a stable failure repeats across that out-of-sample set—especially reversal overproduction or decision churn. A durable zone-event table should be considered only if identities must survive beyond the chart's replay horizon or be shared across services.

## Further questions

- Does reversal frequency remain high outside the current unusually volatile sample?
- What proportion of confirmed zones produces at least 1R favorable excursion before invalidation?
- Should weekly candles be added for daily context, or should daily remain explicitly unconfirmed?
- Is the 240-candle identity horizon sufficient for the product's intended analyst memory?

## Artifact paths

- Report: `/Users/doflam/Documents/New project/analysis_outputs/forex_ta_stateful_validation_2026-08-18/swiftchart_stateful_zone_engine_validation.md`
- Evidence: `/Users/doflam/Documents/New project/analysis_outputs/forex_ta_stateful_validation_2026-08-18/validation_evidence.json`
- Validation harness: `/Users/doflam/Documents/New project/analysis_outputs/forex_ta_validation_2026-08-18/validate_forex_ta.py`
