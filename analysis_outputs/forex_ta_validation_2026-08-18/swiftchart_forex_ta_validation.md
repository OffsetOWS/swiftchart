# SwiftChart Forex TA / Chart Validation

**Validation date:** 2026-08-18  
**Verdict:** `NOT_READY`  
**Primary evidence:** completed OANDA candles from the production SwiftChart candle store  
**Pairs:** XAUUSD, EURUSD, GBPUSD, USDJPY, AUDUSD  
**Timeframes:** 1H primary; 4H and 1D spot checks

## Executive verdict

SwiftChart is safer after the small fixes made during this validation, but its zone analysis is not ready to be treated as high-quality market-structure analysis. Of 30 generated zones, only 11 (36.7%) were `GOOD_ZONE`; 4 (13.3%) were `WEAK_ZONE`; and 15 (50.0%) were `WRONG_ZONE`. The dominant failure is not zone width. It is candidate selection: the engine chooses the closest five-bar pivot without first excluding historically invalidated pivots, without scoring displacement/freshness, and without modelling role reversal.

The post-fix decision layer was conservative: all 15 snapshots withheld an entry and all 15 were judged `CORRECT_WAIT` outcomes. Before the target-space fix, EURUSD 1H produced one `BAD_ENTRY` LONG with only about 0.18R left to TP1; the general 1R remaining-space gate now rejects it. Safe decisions do not make the system stateful, however: zones are reconstructed on every request, have constant IDs, and do not persist a breakout/retest/failure history.

### Overall counts

| Measure | Result |
|---|---:|
| Total zones reviewed | 30 |
| `GOOD_ZONE` | 11 (36.7%) |
| `WEAK_ZONE` | 4 (13.3%) |
| `WRONG_ZONE` | 15 (50.0%) |
| `MISSED_ZONE` cases | 13 timeframe snapshots |
| Post-fix `CORRECT_WAIT` decisions | 15 |
| Post-fix `BAD_ENTRY` decisions | 0 |
| Pre-fix `BAD_ENTRY` decisions discovered | 1 (EURUSD 1H) |
| `WRONG_BIAS` decisions | 1 (XAUUSD 1H) |

`MISSED_ZONE` is counted once per pair/timeframe snapshot containing at least one obvious unselected structure; several snapshots contained more than one omitted level.

## Method and evidence standard

The validation harness loaded the latest production candle rows, isolated `provider=oanda`, canonicalized exact duplicate timestamps, and passed the latest 240 completed candles to the same `build_pair_chart_analysis` function used by the pair chart endpoint. For 1H analysis, 4H was the higher timeframe; for 4H, 1D was used. Current 1D analysis reuses 1D as its own “higher timeframe,” which is itself a finding.

Every generated zone was traced to its pivot candle and reviewed against subsequent candles. Classification rules were deliberately fixed across all pairs:

- `GOOD_ZONE`: meaningful pivot followed by at least 1 ATR displacement within ten bars, no material close-through, and no excessive repeated testing.
- `WEAK_ZONE`: some reaction, but marginal freshness, displacement, or a shallow close-through of less than 0.5 ATR.
- `WRONG_ZONE`: materially invalidated by completed closes (at least 0.5 ATR beyond the boundary), or no meaningful departure (less than 0.45 ATR).

The machine-readable evidence includes anchor candles, ten-bar displacement in ATR, separated touch counts, adverse closes, maximum adverse excursion, rolling XAUUSD state changes, and provider-mixing sensitivity.

## Candle and cache integrity

The OANDA dataset contained 9,483 selected pair/timeframe rows. Across all 15 series there were:

- zero duplicate timestamps after exact-timestamp canonicalization;
- zero incomplete rows;
- zero invalid OHLC rows;
- zero unexplained interval errors after normal market-closure gaps;
- latest completed 1H bars at 2026-08-18 15:00 UTC;
- latest completed 4H bars at 2026-08-18 09:00 UTC;
- latest completed 1D bars at 2026-08-16 21:00 UTC.

OANDA's New York-aligned 4H and daily timestamps were internally consistent. Timeframe changes genuinely recomputed the engine: levels, bias, regime, and decisions differed between 1H, 4H, and 1D. They were not the same levels drawn on another chart.

A production cache defect was found: stored TwelveData bars could be interleaved with OANDA bars because cache reads were not provider-scoped and the providers use different 4H/daily anchors. This altered bias or decision in 6 of 15 snapshots (40%) while leaving the displayed latest price unchanged. Cache reads are now isolated to one provider sequence.

Repeated searches do not create duplicate candle rows because the database has a provider/instrument/timeframe/open-time uniqueness constraint and exact timestamps are canonicalized. Pair-chart requests create no zone/state records at all, so they cannot duplicate them—but this also means there is no persisted zone lifecycle.

## Engine outputs

| Pair | TF | Bias | Regime | Decision | Confirmation / retest | Invalidation | TP1 / TP2 |
|---|---|---|---|---|---|---|---|
| XAUUSD | 1H | BULLISH | BULLISH_PULLBACK | NO_TRADE | 4372.869 / 4367.121 | 4361.374 | 4390.942 / 4396.690 |
| XAUUSD | 4H | BULLISH | BULLISH_CONTINUATION | WAIT_FOR_RETEST | 4394.012 / 4383.006 | 4372.001 | 4416.023 / 4433.632 |
| XAUUSD | 1D | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 4420.045 / 4384.489 | 4348.932 | 4491.157 / 4548.046 |
| EURUSD | 1H | BULLISH | BULLISH_PULLBACK | NO_TRADE | 1.157531 / 1.157253 | 1.156975 | 1.158088 / 1.158533 |
| EURUSD | 4H | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 1.154065 / 1.153454 | 1.152843 | 1.157452 / 1.158063 |
| EURUSD | 1D | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 1.160646 / 1.158653 | 1.156661 | 1.164630 / 1.167818 |
| GBPUSD | 1H | NEUTRAL | RANGE | WAIT | — | — | — |
| GBPUSD | 4H | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 1.350379 / 1.349613 | 1.348848 | 1.353814 / 1.354579 |
| GBPUSD | 1D | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 1.351060 / 1.348661 | 1.346263 | 1.355858 / 1.359696 |
| USDJPY | 1H | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 159.652 / 159.608 | 159.565 | 159.740 / 159.810 |
| USDJPY | 4H | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 159.218 / 159.112 | 159.005 | 160.775 / 160.881 |
| USDJPY | 1D | BEARISH | BEARISH_PULLBACK | NO_TRADE | 158.862 / 159.454 | 160.046 | 157.679 / 156.732 |
| AUDUSD | 1H | BULLISH | BULLISH_PULLBACK | WAIT | 0.709963 / 0.709683 | 0.709404 | 0.710573 / 0.710970 |
| AUDUSD | 4H | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 0.706204 / 0.705686 | 0.705168 | 0.712428 / 0.712946 |
| AUDUSD | 1D | BULLISH | BULLISH_CONTINUATION | NO_TRADE | 0.712757 / 0.711054 | 0.709352 | 0.716162 / 0.718886 |

## Zone validation table

“Recomputed” means the displayed state matches the present candle sequence, but the state is not persisted between requests.

| Pair | Timeframe | Bias | Decision | Zone | Zone classification | State-transition quality | Entry quality | Invalidation quality | Missed structures | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| XAUUSD | 1H | BULLISH | NO_TRADE | Buy 4364.170–4370.073, INVALIDATED | `WRONG_ZONE` | Correctly invalidated post-fix; stale selection | `CORRECT_WAIT` | `BAD_INVALIDATION`—level belongs to dead demand | `MISSED_ZONE`: 4400–4407 failed role-reversal area and fresh lower demand | 17 adverse closes; 3.11 ATR maximum breach |
| XAUUSD | 1H | BULLISH | NO_TRADE | Sell 4390.942–4396.845, INVALIDATED | `WRONG_ZONE` | Correctly invalidated; no remembered breakout/failure sequence | `CORRECT_WAIT` | N/A (opposite-side zone) | Same snapshot-level miss | 18 adverse closes; 2.42 ATR breach; short-term `WRONG_BIAS` |
| XAUUSD | 4H | BULLISH | WAIT_FOR_RETEST | Buy 4377.355–4388.658, RETESTING | `GOOD_ZONE` | Plausible retest, recomputed only | `CORRECT_WAIT` | `GOOD_INVALIDATION` | `MISSED_ZONE`: fresher supply near 4435–4436 | 1.98 ATR departure, two separated touches, no close-through |
| XAUUSD | 4H | BULLISH | WAIT_FOR_RETEST | Sell 4405.247–4416.550, INVALIDATED | `WRONG_ZONE` | Invalidation is correct; selector should exclude it | `CORRECT_WAIT` | N/A | Same snapshot-level miss | Two adverse closes, 0.60 ATR breach |
| XAUUSD | 1D | BULLISH | NO_TRADE | Buy 4366.230–4402.747, INVALIDATED | `WRONG_ZONE` | Correct state; obsolete May pivot still selected | `CORRECT_WAIT` | `BAD_INVALIDATION` | None counted as an obvious daily replacement | 47 adverse closes, 4.05 ATR breach |
| XAUUSD | 1D | BULLISH | NO_TRADE | Sell 4413.313–4449.830, RETESTING | `GOOD_ZONE` | Plausible retest, recomputed only | `CORRECT_WAIT` | N/A | — | Recent supply, 1.44 ATR rejection, no adverse close |
| EURUSD | 1H | BULLISH | NO_TRADE | Buy 1.157110–1.157396, CONFIRMED | `GOOD_ZONE` | Confirmation is candle-close gated post-fix | `CORRECT_WAIT`; pre-fix `BAD_ENTRY` | `GOOD_INVALIDATION` | `MISSED_ZONE`: fresher supply/reclaim near 1.15858 | 1.95 ATR departure; remaining reward to TP1 was only ~0.18R |
| EURUSD | 1H | BULLISH | NO_TRADE | Sell 1.157704–1.157990, INVALIDATED | `WEAK_ZONE` | Correct shallow invalidation | `CORRECT_WAIT` | N/A | Same snapshot-level miss | 0.39 ATR maximum breach; four separated touches |
| EURUSD | 4H | BULLISH | NO_TRADE | Buy 1.153140–1.153768, INVALIDATED | `WEAK_ZONE` | Correct state; weak pivot remains selected | `CORRECT_WAIT` | `BAD_INVALIDATION` | `MISSED_ZONE`: active demand near 1.15118 and supply near 1.16142 | Six shallow adverse closes, 0.44 ATR breach |
| EURUSD | 4H | BULLISH | NO_TRADE | Sell 1.157452–1.158080, INVALIDATED | `WRONG_ZONE` | Correct invalidation; stale candidate not filtered | `CORRECT_WAIT` | N/A | Same snapshot-level miss | Four adverse closes, 1.10 ATR breach |
| EURUSD | 1D | BULLISH | NO_TRADE | Buy 1.157630–1.159676, INVALIDATED | `WRONG_ZONE` | Correct state; old May pivot selected | `CORRECT_WAIT` | `BAD_INVALIDATION` | `MISSED_ZONE`: confirmed daily demand near 1.15118 | 47 adverse closes, 4.04 ATR breach |
| EURUSD | 1D | BULLISH | NO_TRADE | Sell 1.156034–1.158080, SWEPT | `GOOD_ZONE` | Sweep label is plausible, but not persisted | `CORRECT_WAIT` | N/A | Same snapshot-level miss | 1.28 ATR rejection, no close-through |
| GBPUSD | 1H | NEUTRAL | WAIT | Buy 1.353580–1.353989, INVALIDATED | `WRONG_ZONE` | Correct state; selector ignores stronger demand | `CORRECT_WAIT` | N/A under neutral bias | `MISSED_ZONE`: confirmed demand near 1.35197–1.35198 | Seven adverse closes, 0.91 ATR breach |
| GBPUSD | 1H | NEUTRAL | WAIT | Sell 1.353891–1.354300, SWEPT | `GOOD_ZONE` | Plausible sweep, recomputed only | `CORRECT_WAIT` | N/A | Same snapshot-level miss | 2.17 ATR reaction, no close-through |
| GBPUSD | 4H | BULLISH | NO_TRADE | Buy 1.349220–1.350006, INVALIDATED | `WRONG_ZONE` | Correct invalidation; dead pivot selected | `CORRECT_WAIT` | `BAD_INVALIDATION` | `MISSED_ZONE`: active 1.34743 demand and confirmed 1.35620–1.35712 supply | Three adverse closes, 0.64 ATR breach |
| GBPUSD | 4H | BULLISH | NO_TRADE | Sell 1.353814–1.354600, INVALIDATED | `WRONG_ZONE` | Correct invalidation; no candidate quality filter | `CORRECT_WAIT` | N/A | Same snapshot-level miss | Six adverse closes, 0.72 ATR breach |
| GBPUSD | 1D | BULLISH | NO_TRADE | Buy 1.347430–1.349893, CONFIRMED | `GOOD_ZONE` | Plausible completed-candle confirmation | `CORRECT_WAIT`—overextension gate | `GOOD_INVALIDATION` | None | 1.49 ATR displacement, one touch, no breach |
| GBPUSD | 1D | BULLISH | NO_TRADE | Sell 1.353357–1.355820, SWEPT | `GOOD_ZONE` | Plausible sweep, recomputed only | `CORRECT_WAIT` | N/A | — | 4.39 ATR rejection and no adverse close |
| USDJPY | 1H | BULLISH | NO_TRADE | Buy 159.586–159.631, INVALIDATED | `WEAK_ZONE` | Correct shallow invalidation | `CORRECT_WAIT` | `BAD_INVALIDATION` | `MISSED_ZONE`: active demand near 159.298–159.312 | One adverse close, 0.25 ATR breach |
| USDJPY | 1H | BULLISH | NO_TRADE | Sell 159.700–159.745, CONFIRMED | `GOOD_ZONE` | Plausible close-confirmed rejection | `CORRECT_WAIT` | N/A | Same snapshot-level miss | 2.68 ATR reaction, no close-through |
| USDJPY | 4H | BULLISH | NO_TRADE | Buy 159.057–159.166, INVALIDATED | `WRONG_ZONE` | Correct state; stale closest pivot wins | `CORRECT_WAIT`—overextension gate | `BAD_INVALIDATION` | `MISSED_ZONE`: active demand near 158.603–158.846 | Three adverse closes, 0.87 ATR breach |
| USDJPY | 4H | BULLISH | NO_TRADE | Sell 160.775–160.884, ACTIVE | `GOOD_ZONE` | Static active label is reasonable | `CORRECT_WAIT` | N/A | Same snapshot-level miss | Strong untouched 4H supply; 19.71 ATR historical departure |
| USDJPY | 1D | BEARISH | NO_TRADE | Buy 159.099–159.707, INVALIDATED | `WRONG_ZONE` | Correct state; obsolete zone displayed | `CORRECT_WAIT` | N/A | `MISSED_ZONE`: active daily demand near 155.03–156.67 and supply near 163.95 | Six adverse closes, 1.19 ATR breach |
| USDJPY | 1D | BEARISH | NO_TRADE | Sell 159.150–159.758, INVALIDATED | `WRONG_ZONE` | Correct state; obsolete supply drives bearish levels | `CORRECT_WAIT` | `BAD_INVALIDATION` | Same snapshot-level miss | 43 adverse closes, 2.57 ATR breach |
| AUDUSD | 1H | BULLISH | WAIT | Buy 0.709540–0.709827, SWEPT | `GOOD_ZONE` | Plausible sweep; confirmation correctly required | `CORRECT_WAIT` | `GOOD_INVALIDATION` | `MISSED_ZONE`: fresh supply near 0.71198–0.71296 | 3.23 ATR response, two touches, no close-through |
| AUDUSD | 1H | BULLISH | WAIT | Sell 0.710573–0.710860, INVALIDATED | `WRONG_ZONE` | Correct state; invalidated supply remains selected | `CORRECT_WAIT` | N/A | Same snapshot-level miss | Four adverse closes, 0.81 ATR breach |
| AUDUSD | 4H | BULLISH | NO_TRADE | Buy 0.705420–0.705952, INVALIDATED | `WEAK_ZONE` | Correct shallow invalidation | `CORRECT_WAIT` | `BAD_INVALIDATION` | `MISSED_ZONE`: active demand near 0.70394–0.70438 | Two adverse closes, 0.43 ATR breach |
| AUDUSD | 4H | BULLISH | NO_TRADE | Sell 0.712428–0.712960, CONFIRMED | `GOOD_ZONE` | Plausible close-confirmed rejection | `CORRECT_WAIT` | N/A | Same snapshot-level miss | 2.44 ATR reaction, no close-through |
| AUDUSD | 1D | BULLISH | NO_TRADE | Buy 0.710180–0.711929, INVALIDATED | `WRONG_ZONE` | Correct state; April pivot still selected | `CORRECT_WAIT` | `BAD_INVALIDATION` | `MISSED_ZONE`: confirmed daily demand near 0.70227 | 51 adverse closes, 4.67 ATR breach |
| AUDUSD | 1D | BULLISH | NO_TRADE | Sell 0.710591–0.712340, INVALIDATED | `WRONG_ZONE` | Correct state; March pivot still selected | `CORRECT_WAIT` | N/A | Active daily supply near 0.71822 is also omitted | 32 adverse closes, 2.93 ATR breach |

## Pair-by-pair findings

### XAUUSD

Only 2 of 6 zones were good. The 4H demand at 4377.355–4388.658 and daily supply at 4413.313–4449.830 were meaningful. Both 1H zones were materially invalidated, yet the bias remained BULLISH after the failed breakout and sharp loss of 4400.

The real 1H sequence supplied an equivalent to the requested scenario. On 2026-08-17, price swept approximately 4387–4393, reclaimed 4403, reached 4428–4436, then failed on 2026-08-18. The final completed candles closed 4366.685 and 4364.925 after losing 4400. SwiftChart did not preserve the sequence “resistance → breakout → potential support → failed retest → bias change.” It regenerated ordinary swing zones and kept a bullish vote majority. This is `WRONG_BIAS` for the short-term 1H state, even though `NO_TRADE` was the safe outcome.

### EURUSD

2 zones were good, 2 weak, and 2 wrong. The 1H demand was structurally valid and confirmed, but the pre-fix LONG was late: current price was 1.157920, invalidation 1.156975, and TP1 1.158088, leaving only ~0.18R. The new remaining-target-space gate turns this into `NO_TRADE`. The engine still misses fresher 1.15858 supply/reclaim information and selects invalidated levels on 4H and 1D.

### GBPUSD

3 zones were good and 3 wrong. The 1H neutral `WAIT` was appropriate; the selected demand was not. Both 4H zones were already invalidated even though stronger active demand near 1.34743 and confirmed supply near 1.35620–1.35712 existed. The 1D pair was the strongest snapshot: both zones corresponded to meaningful structure and the overextension gate correctly withheld a chase.

### USDJPY

2 zones were good, 1 weak, and 3 wrong. The 1H and 4H supply zones were meaningful, but selected demand was weak or invalidated. The daily bearish decision used an invalidated sell zone while fresher active daily supply was much higher. The output is conservative, but the displayed actionable levels do not support the stated analysis.

### AUDUSD

2 zones were good, 1 weak, and 3 wrong. The 1H swept demand and 4H confirmed supply were useful. The opposite zones were invalidated, and both daily zones were obsolete. The 1H `WAIT` correctly required confirmation rather than manufacturing a LONG from a touch/sweep.

## Decision quality

- Post-fix entry outcomes: 15 of 15 analyses withheld entries; 15 `CORRECT_WAIT`, 0 `BAD_ENTRY`, and no `GOOD_ENTRY` because no trade was approved.
- Pre-fix defect: EURUSD 1H was a `BAD_ENTRY` despite insufficient remaining target space. Fixed with a provider-agnostic 1R minimum to TP1 from the current price relative to invalidation risk.
- Confirmation: post-fix LONG/SHORT requires both a confirmed/reclaimed state and a completed close beyond the published confirmation level.
- Touch behavior: a touch, retest, or sweep does not directly create LONG/SHORT.
- Overextension: evaluated before entry approval; it correctly withheld GBPUSD 1D and USDJPY 4H.
- Target ordering: TP2 is now guaranteed beyond TP1 in the trade direction. Pre-fix 4H examples could place TP1 beyond TP2.
- Higher timeframe: 1H/4H opposition is only one of three equal votes and can be outvoted by local trend plus structure. On 1D, the “higher” timeframe is the same 1D frame, duplicating the local trend vote. This is not robust HTF handling.

## State-machine findings

The engine is not yet a stateful analyst.

What now works:

- `TOUCHED`, `SWEPT`, `RECLAIMED`, `CONFIRMED`, and `INVALIDATED` are distinguished from completed candles.
- An intermediate completed-candle invalidation remains invalidated if price later returns.
- Broken zones are no longer approved as entries.

What still fails:

- No zone lifecycle is persisted. Every chart request reconstructs one buy and one sell zone and assigns the constant IDs `buy_zone_1` and `sell_zone_1`.
- A rolling XAUUSD 1H replay over roughly 220 bars produced 161 output-signature changes. Zone levels frequently flap with the nearest pivot instead of maintaining identity through touch, sweep, reclaim, confirmation, and failure.
- Broken resistance is not promoted into potential retest support; broken support is not promoted into potential retest resistance. Buy zones only come from swing lows and sell zones only from swing highs.
- Invalidated candidates remain display candidates. The state is accurate, but the selector does not move to the best surviving structure.
- Strength increases with raw touch count, even though repeated tests often weaken a zone. It does not measure displacement, freshness, close-through history, or role reversal.

## Bugs and systematic logic responsible

| Issue | Exact logic responsible | Status |
|---|---|---|
| Mixed OANDA/TwelveData frames | Cache reads canonicalized exact timestamps without filtering provider; off-anchor 4H/1D bars therefore interleaved | Fixed with provider-scoped reads and provider-consistent service returns |
| Stale zones remain selected | `_make_zone` chooses the closest relevant five-bar pivot before checking lifecycle state | Open; primary cause of the 50% `WRONG_ZONE` rate |
| No role reversal | Buy candidates are exclusively pivot lows; sell candidates exclusively pivot highs | Open |
| Non-persistent lifecycle | Zones are recomputed per request with constant IDs and no zone store | Open |
| Excessively sensitive pivots | Two bars on each side define a pivot; no displacement/freshness/quality threshold | Open |
| Misleading strength | Strength rises with number of overlapping candles/touches | Open |
| Late entries | Entry approval previously ignored reward remaining from current price to TP1 | Fixed with general 1R remaining-space gate |
| Premature entry state | Reclaim/confirmation could approve a trade before crossing the published confirmation | Fixed |
| Overextension ordering | Entry branch could run before the overextension check | Fixed |
| TP ordering | Target selection could make TP1 exceed TP2 | Fixed |
| Historical invalidation forgotten | State evaluation previously looked only at a short recent slice | Fixed; state now scans from the zone anchor |
| Weak HTF handling | Equal majority vote; 1D duplicates its own trend as the HTF vote | Open |

Zone width at 0.38 ATR was not the principal systematic failure in this sample. Tuning it would conceal the more important candidate-quality and lifecycle defects, so it was not changed.

## Code changes made

Only narrow, general defects were changed:

1. Provider-scoped candle retrieval so one analysis frame cannot mix OANDA and TwelveData anchors.
2. Completed-candle zone states for touch, sweep, reclaim, confirmation, and permanent invalidation from the zone anchor.
3. Confirmation-level crossing required before LONG/SHORT.
4. Overextension checked before entry approval.
5. TP2 ordering corrected so it remains beyond TP1.
6. At least 1R of reward must remain from current price to TP1 before entry approval.

No zone-width, swing-sensitivity, bias, or pair-specific thresholds were tuned. No UI changes or unrelated features were added.

## Tests and build

| Check | Result |
|---|---|
| Focused Forex market-data and pair-chart tests | 11 passed |
| Full backend suite (`PYTHONPATH=.:backend .venv/bin/pytest -q backend/tests`) | 175 passed; 351 pre-existing dependency/deprecation warnings |
| Frontend tests (`npm test` in `frontend`) | 21 passed |
| Production frontend build (`npm run build` in `frontend`) | Passed; Vite built 1,687 modules |
| Validation harness | 15 analyses / 30 zones completed |

Regression coverage now includes provider isolation, no mixed-alignment frame, target ordering, touch/sweep/reclaim/invalidation distinctions, permanent invalidation after return, and the 1R remaining-target-space rule.

## Recommendation

Do not tune the five-pair outputs or redesign the UI. The next quality milestone should be a real zone candidate/lifecycle model: persistent zone identity; explicit breakout/role-reversal candidates; completed-close transitions; invalidated-candidate exclusion; and quality scoring based on displacement, freshness, touch decay, and remaining target space. Revalidate on a larger out-of-sample period before changing the verdict.

## Artifacts

- Report: `/Users/doflam/Documents/New project/analysis_outputs/forex_ta_validation_2026-08-18/swiftchart_forex_ta_validation.md`
- Machine-readable evidence: `/Users/doflam/Documents/New project/analysis_outputs/forex_ta_validation_2026-08-18/validation_evidence.json`
- Reproduction harness: `/Users/doflam/Documents/New project/analysis_outputs/forex_ta_validation_2026-08-18/validate_forex_ta.py`
