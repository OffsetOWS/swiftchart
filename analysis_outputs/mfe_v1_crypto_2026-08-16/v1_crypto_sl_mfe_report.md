# SwiftChart V1 Crypto SL MFE Reconstruction

## Executive Summary

- **Significant favorable movement is visible before many SL outcomes.** Using confirmed 15-minute ordering, 15 of 96 V1 SL trades (15.6%) reached at least 50% of the way to TP1 before hitting SL. Including same-candle possible ranges, that upper bound is 16 trades (16.7%).
- **Deep favorable movement was less common but still present.** Confirmed counts were 5 trades at 75%+, 0 at 90%+, and 0 at 100%+ of TP1 before SL. Possible upper bounds are 5, 0, and 0 respectively.
- **The central SL trade did not get close to TP1.** Combined median MFE was 17.48-19.50% of TP1, or 0.26-0.31R. The mean was higher at 23.23-25.62%, meaning the management problem is concentrated in a meaningful minority rather than every SL trade.
- **Ambiguity matters.** 21 of 96 trades have unresolved 15-minute intrabar ordering, so ranges are shown wherever the SL candle may also contain the favorable extreme.

## Cohort Summary

| Cohort | SL | >=25% | >=50% | >=75% | >=90% | >=100% | Median MFE % | Mean MFE % | Median MFE R | Ambig. |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Trend Continuation | 75 | 22-25 | 10-11 | 2 | 0 | 0 | 16.44-17.91% | 21.03-23.44% | 0.25-0.27R | 15 |
| Range Mean Reversion | 21 | 10-11 | 5 | 3 | 0 | 0 | 24.74-25.64% | 31.10-33.40% | 0.50-0.50R | 6 |
| Combined V1 | 96 | 32-36 | 15-16 | 5 | 0 | 0 | 17.48-19.50% | 23.23-25.62% | 0.26-0.31R | 21 |

## Trade-Management Read

The clean V1 cohort shows a real trade-management signal: **at least 15 trades, and possibly 16, moved at least halfway to TP1 before later ending as SL.** At the stricter 75% threshold, the confirmed count is 5 trades, possibly 5. At 90%, the confirmed count is 0, possibly 0.

That means the issue is not simply bad entries immediately failing. A substantial minority had enough favorable movement that break-even rules, partial profit management, time-based stop tightening, or candle-structure trailing logic could be worth testing next.

## Method And Caveats

- Source rows: production `trade_ideas`, opened read-only over SSH, filtered to `result='LOSS'`, `status='SL_HIT'`, `strategy_version='v1'`, and setup family in `trend_continuation` or `range_mean_reversion`.
- Candle source: Hyperliquid `candleSnapshot`, using historical `15m` candles. Older `1m`, `3m`, and `5m` candles were not retained for the V1 window in the API probe.
- Entry is inferred as `(entry_zone_low + entry_zone_high) / 2`, matching SwiftChart's historical simulator convention.
- For ambiguous trades, lower-bound MFE excludes the SL 15-minute candle when ordering is unknowable; upper-bound MFE includes it. Threshold counts are reported as confirmed-to-possible ranges.
- This is candle-level reconstruction, not tick-level truth. Intrabar order inside a 15-minute candle remains unknowable from OHLC alone.

## Individual Trades

| trade_id | symbol | direction | strategy | timeframe | entry | SL | TP1 | MFE price | MFE % | MFE R | time_to_MFE | time_to_SL | ambiguity_status |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
| 35189 | STXUSDT | LONG | Range Mean Reversion | 4h | 0.16360100 | 0.16093000 | 0.16649500 | 0.16584000 | 77.37% | 0.838R | 1.75h | 8h | UNAMBIGUOUS_15M |
| 35201 | SUIUSDT | SHORT | Range Mean Reversion | 4h | 0.76891950 | 0.77851800 | 0.75254600 | 0.76891950 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35205 | CELOUSDT | SHORT | Range Mean Reversion | 4h | 0.07242450 | 0.07349800 | 0.07023400 | 0.07197100 | 20.70% | 0.422R | 0.00h | 4h | UNAMBIGUOUS_15M |
| 35263 | ETCUSDT | LONG | Range Mean Reversion | 4h | 6.82159900 | 6.74874900 | 6.93225000 | 6.87280000 | 46.27% | 0.703R | 1.50h | 4h | UNAMBIGUOUS_15M |
| 35283 | TAOUSDT | LONG | Range Mean Reversion | 4h | 193.23050000 | 189.73112900 | 197.55625000 | 194.98000000 | 40.44% | 0.500R | 7.00h | 12h | UNAMBIGUOUS_15M |
| 35289 | EIGENUSDT | LONG | Range Mean Reversion | 4h | 0.22140650 | 0.21615800 | 0.22879200 | 0.22140650 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35315 | ARBUSDT | LONG | Range Mean Reversion | 4h | 0.08561050 | 0.08361800 | 0.08853400 | 0.08636000 | 25.64% | 0.376R | 0.00h | 4h | UNAMBIGUOUS_15M |
| 35317 | SKYUSDT | LONG | Range Mean Reversion | 4h | 0.05843800 | 0.05704000 | 0.06049300 | 0.05885700 | 20.39% | 0.300R | 0.75h | 4h | UNAMBIGUOUS_15M |
| 35321 | SYRUPUSDT | LONG | Range Mean Reversion | 4h | 0.17621750 | 0.17398000 | 0.18011500 | 0.17621750 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35330 | EIGENUSDT | LONG | Range Mean Reversion | 4h | 0.21095900 | 0.20420900 | 0.22278300 | 0.21230000 | 11.34% | 0.199R | 0.00h | 8h | UNAMBIGUOUS_15M |
| 35394 | PYTHUSDT | LONG | Range Mean Reversion | 4h | 0.04357100 | 0.04260800 | 0.04552700 | 0.04405500 | 24.74% | 0.503R | 0.00h | 12h | UNAMBIGUOUS_15M |
| 35417 | VVVUSDT | SHORT | Range Mean Reversion | 2h | 13.38188200 | 13.49190700 | 12.79950000 | 13.38188200-13.28200000 | 0.00-17.15% | 0.000-0.908R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35428 | ORDIUSDT | SHORT | Range Mean Reversion | 4h | 3.75299600 | 3.83304100 | 3.63188300 | 3.75299600 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35447 | CELOUSDT | LONG | Range Mean Reversion | 4h | 0.06571450 | 0.06458900 | 0.06695400 | 0.06630900 | 47.96% | 0.528R | 0.00h | 4h | UNAMBIGUOUS_15M |
| 35456 | LINKUSDT | SHORT | Range Mean Reversion | 4h | 8.62718600 | 8.71795100 | 8.45991700 | 8.62718600-8.57500000 | 0.00-31.20% | 0.000-0.575R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35466 | ENAUSDT | LONG | Range Mean Reversion | 4h | 0.08722650 | 0.08564300 | 0.08996100 | 0.08838900 | 42.51% | 0.734R | 2.50h | 4h | UNAMBIGUOUS_15M |
| 35469 | OPUSDT | LONG | Range Mean Reversion | 4h | 0.09455650 | 0.09356200 | 0.09610300 | 0.09590000 | 86.87% | 1.351R | 3.00h | 12h | UNAMBIGUOUS_15M |
| 35497 | PYTHUSDT | LONG | Range Mean Reversion | 4h | 0.04264350 | 0.04181500 | 0.04507500 | 0.04388500 | 51.06% | 1.498R | 1.00h | 12h | UNAMBIGUOUS_15M |
| 35526 | PYTHUSDT | LONG | Range Mean Reversion | 4h | 0.04266500 | 0.04170000 | 0.04507500 | 0.04388500 | 50.62% | 1.264R | 1.00h | 12h | UNAMBIGUOUS_15M |
| 35530 | FETUSDT | LONG | Range Mean Reversion | 4h | 0.14929350 | 0.14758600 | 0.15333100 | 0.15014000 | 20.97% | 0.496R | 3.50h | 4h | UNAMBIGUOUS_15M |
| 35631 | APTUSDT | LONG | Range Mean Reversion | 4h | 0.57912450 | 0.56732700 | 0.59278300 | 0.59090000 | 86.21% | 0.998R | 7.25h | 20h | UNAMBIGUOUS_15M |
| 35176 | SPXUSDT | SHORT | Trend Continuation | 4h | 0.35375100 | 0.36807200 | 0.33078300 | 0.35375100-0.35352000 | 0.00-1.01% | 0.000-0.016R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35178 | ZKUSDT | SHORT | Trend Continuation | 4h | 0.00961300 | 0.00983900 | 0.00922500 | 0.00947500 | 35.57% | 0.611R | 4.75h | 8h | UNAMBIGUOUS_15M |
| 35181 | NXPCUSDT | SHORT | Trend Continuation | 4h | 0.24224400 | 0.24853700 | 0.23215000 | 0.24125000 | 9.85% | 0.158R | 0.00h | 8h | UNAMBIGUOUS_15M |
| 35187 | ZETAUSDT | SHORT | Trend Continuation | 4h | 0.03380350 | 0.03431300 | 0.03287900 | 0.03380350-0.03351000 | 0.00-31.75% | 0.000-0.576R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35191 | ZETAUSDT | SHORT | Trend Continuation | 4h | 0.03392450 | 0.03451600 | 0.03305000 | 0.03367000 | 29.10% | 0.430R | 0.75h | 4h | UNAMBIGUOUS_15M |
| 35198 | SKRUSDT | SHORT | Trend Continuation | 4h | 0.00830650 | 0.00854300 | 0.00787600 | 0.00814700 | 37.05% | 0.674R | 4.25h | 12h | UNAMBIGUOUS_15M |
| 35215 | LITUSDT | LONG | Trend Continuation | 4h | 2.28511150 | 2.14413800 | 2.47572900 | 2.32000000 | 18.30% | 0.247R | 4.50h | 24h | UNAMBIGUOUS_15M |
| 35249 | RESOLVUSDT | SHORT | Trend Continuation | 4h | 0.01896700 | 0.01969000 | 0.01796100 | 0.01896700 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35262 | PUMPUSDT | LONG | Trend Continuation | 4h | 0.00192250 | 0.00188000 | 0.00204600 | 0.00192250 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35267 | PEOPLEUSDT | SHORT | Trend Continuation | 4h | 0.00521250 | 0.00529400 | 0.00508200 | 0.00521250-0.00518700 | 0.00-19.54% | 0.000-0.313R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35306 | LTCUSDT | LONG | Trend Continuation | 4h | 46.66271150 | 45.78666300 | 47.85128600 | 47.39400000 | 61.53% | 0.835R | 3.25h | 28h | UNAMBIGUOUS_15M |
| 35308 | PEOPLEUSDT | SHORT | Trend Continuation | 4h | 0.00515350 | 0.00525400 | 0.00501100 | 0.00514600 | 5.26% | 0.075R | 2.75h | 8h | UNAMBIGUOUS_15M |
| 35310 | XPLUSDT | SHORT | Trend Continuation | 4h | 0.08343050 | 0.08618900 | 0.07960100 | 0.08343050 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35323 | TAOUSDT | SHORT | Trend Continuation | 4h | 191.50825000 | 195.85872500 | 184.01000000 | 186.89000000 | 61.59% | 1.062R | 1.00h | 40h | UNAMBIGUOUS_15M |
| 35324 | BANANAUSDT | LONG | Trend Continuation | 4h | 3.81216950 | 3.57574700 | 4.11804300 | 3.86510000 | 17.30% | 0.224R | 17.00h | 40h | UNAMBIGUOUS_15M |
| 35335 | LDOUSDT | LONG | Trend Continuation | 4h | 0.38825450 | 0.37564800 | 0.40943000 | 0.38929000 | 4.89% | 0.082R | 0.00h | 4h | UNAMBIGUOUS_15M |
| 35360 | ZORAUSDT | SHORT | Trend Continuation | 4h | 0.00631500 | 0.00646200 | 0.00609300 | 0.00616200 | 68.92% | 1.041R | 13.00h | 32h | UNAMBIGUOUS_15M |
| 35367 | DOTUSDT | SHORT | Trend Continuation | 4h | 0.80753900 | 0.82331100 | 0.78276600 | 0.80154000 | 24.22% | 0.380R | 1.00h | 16h | UNAMBIGUOUS_15M |
| 35372 | TAOUSDT | SHORT | Trend Continuation | 4h | 191.14266050 | 195.79342300 | 183.79857100 | 188.04000000 | 42.25% | 0.667R | 12.00h | 32h | UNAMBIGUOUS_15M |
| 35374 | DOTUSDT | SHORT | Trend Continuation | 4h | 0.80863600 | 0.82520700 | 0.78555100 | 0.80579000 | 12.33% | 0.172R | 0.50h | 28h | UNAMBIGUOUS_15M |
| 35383 | TAOUSDT | SHORT | Trend Continuation | 4h | 191.91239300 | 195.97513500 | 185.16428600 | 188.04000000 | 57.38% | 0.953R | 8.00h | 28h | UNAMBIGUOUS_15M |
| 35384 | HYPEUSDT | SHORT | Trend Continuation | 4h | 57.50421750 | 59.33283900 | 54.68642900 | 56.91200000 | 21.02% | 0.324R | 8.75h | 40h | UNAMBIGUOUS_15M |
| 35385 | HYPEUSDT | SHORT | Trend Continuation | 4h | 57.49269150 | 59.15129300 | 54.97728600 | 56.91200000 | 23.09% | 0.350R | 4.75h | 36h | UNAMBIGUOUS_15M |
| 35386 | MEMEUSDT | SHORT | Trend Continuation | 4h | 0.00052150 | 0.00053200 | 0.00050600 | 0.00050800 | 87.10% | 1.286R | 6.75h | 20h | UNAMBIGUOUS_15M |
| 35396 | MEMEUSDT | SHORT | Trend Continuation | 4h | 0.00052050 | 0.00053000 | 0.00050400 | 0.00051800 | 15.15% | 0.263R | 3.25h | 4h | UNAMBIGUOUS_15M |
| 35397 | HYPEUSDT | SHORT | Trend Continuation | 4h | 57.32830050 | 58.74818200 | 54.79571400 | 56.91200000 | 16.44% | 0.293R | 0.75h | 24h | UNAMBIGUOUS_15M |
| 35400 | MEMEUSDT | SHORT | Trend Continuation | 4h | 0.00051550 | 0.00052600 | 0.00050000 | 0.00051500 | 3.23% | 0.048R | 0.50h | 4h | UNAMBIGUOUS_15M |
| 35409 | RESOLVUSDT | SHORT | Trend Continuation | 4h | 0.01849800 | 0.01923300 | 0.01742000 | 0.01838800 | 10.20% | 0.150R | 0.25h | 12h | UNAMBIGUOUS_15M |
| 35412 | ICPUSDT | SHORT | Trend Continuation | 4h | 2.13671200 | 2.17229300 | 2.08237100 | 2.13340000 | 6.09% | 0.093R | 0.00h | 8h | UNAMBIGUOUS_15M |
| 35413 | ARUSDT | SHORT | Trend Continuation | 2h | 1.83583550 | 1.85526400 | 1.80252900 | 1.83000000 | 17.52% | 0.300R | 0.25h | 2h | UNAMBIGUOUS_15M |
| 35420 | ICPUSDT | SHORT | Trend Continuation | 4h | 2.13859300 | 2.17551000 | 2.08721400 | 2.13859300 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35423 | HYPERUSDT | SHORT | Trend Continuation | 4h | 0.06389000 | 0.06544600 | 0.06139400 | 0.06317400 | 28.69% | 0.460R | 4.50h | 12h | UNAMBIGUOUS_15M |
| 35430 | SNXUSDT | SHORT | Trend Continuation | 4h | 0.21755550 | 0.22248500 | 0.20860100 | 0.21572000 | 20.50% | 0.372R | 0.50h | 8h | UNAMBIGUOUS_15M |
| 35438 | BLURUSDT | SHORT | Trend Continuation | 4h | 0.01492850 | 0.01540300 | 0.01422600 | 0.01490000 | 4.06% | 0.060R | 0.25h | 4h | UNAMBIGUOUS_15M |
| 35439 | 0GUSDT | SHORT | Trend Continuation | 4h | 0.17412450 | 0.17935100 | 0.16685700 | 0.17325000 | 12.03% | 0.167R | 1.00h | 12h | UNAMBIGUOUS_15M |
| 35444 | ZORAUSDT | SHORT | Trend Continuation | 4h | 0.00646200 | 0.00663000 | 0.00619200 | 0.00630400 | 58.52% | 0.940R | 2.50h | 16h | UNAMBIGUOUS_15M |
| 35445 | AEROUSDT | SHORT | Trend Continuation | 4h | 0.41222000 | 0.42482900 | 0.39368600 | 0.41000000 | 11.98% | 0.176R | 2.75h | 8h | UNAMBIGUOUS_15M |
| 35448 | ZORAUSDT | SHORT | Trend Continuation | 4h | 0.00640700 | 0.00660300 | 0.00611100 | 0.00635400 | 17.91% | 0.270R | 5.50h | 8h | UNAMBIGUOUS_15M |
| 35449 | BLURUSDT | SHORT | Trend Continuation | 4h | 0.01492550 | 0.01531400 | 0.01430300 | 0.01487000 | 8.92% | 0.143R | 0.00h | 4h | UNAMBIGUOUS_15M |
| 35450 | 0GUSDT | SHORT | Trend Continuation | 4h | 0.17380400 | 0.17819000 | 0.16724600 | 0.16950000 | 65.63% | 0.981R | 6.50h | 8h | UNAMBIGUOUS_15M |
| 35451 | SPXUSDT | SHORT | Trend Continuation | 4h | 0.33353850 | 0.34383800 | 0.31824100 | 0.33325000 | 1.89% | 0.028R | 3.00h | 4h | UNAMBIGUOUS_15M |
| 35453 | VIRTUALUSDT | SHORT | Trend Continuation | 4h | 0.58618300 | 0.59724000 | 0.56845000 | 0.58414000 | 11.52% | 0.185R | 3.00h | 4h | UNAMBIGUOUS_15M |
| 35467 | ZORAUSDT | SHORT | Trend Continuation | 4h | 0.00646950 | 0.00664200 | 0.00619300 | 0.00642400 | 16.46% | 0.264R | 2.75h | 4h | UNAMBIGUOUS_15M |
| 35474 | ZORAUSDT | SHORT | Trend Continuation | 4h | 0.00646300 | 0.00660100 | 0.00617600 | 0.00646300 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35475 | ENAUSDT | LONG | Trend Continuation | 4h | 0.08883250 | 0.08546100 | 0.09311700 | 0.08970400 | 20.34% | 0.258R | 0.50h | 4h | UNAMBIGUOUS_15M |
| 35480 | AEROUSDT | SHORT | Trend Continuation | 4h | 0.43708150 | 0.44981800 | 0.41665600 | 0.42980000 | 35.65% | 0.572R | 3.75h | 8h | UNAMBIGUOUS_15M |
| 35486 | 0GUSDT | SHORT | Trend Continuation | 4h | 0.17883150 | 0.18436700 | 0.17075400 | 0.17311000 | 70.83% | 1.034R | 9.00h | 12h | UNAMBIGUOUS_15M |
| 35492 | LDOUSDT | LONG | Trend Continuation | 4h | 0.39642600 | 0.37696000 | 0.42073600 | 0.39642600-0.40271000 | 0.00-25.85% | 0.000-0.323R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35495 | LDOUSDT | LONG | Trend Continuation | 4h | 0.39696900 | 0.37656600 | 0.42245100 | 0.39696900-0.40271000 | 0.00-22.53% | 0.000-0.281R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35502 | 0GUSDT | SHORT | Trend Continuation | 4h | 0.17283050 | 0.17713300 | 0.16520600 | 0.17283050 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35519 | ADAUSDT | SHORT | Trend Continuation | 4h | 0.16416900 | 0.16668200 | 0.16039600 | 0.16416900-0.16187000 | 0.00-60.93% | 0.000-0.915R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35522 | SNXUSDT | SHORT | Trend Continuation | 4h | 0.21349950 | 0.21905900 | 0.20509400 | 0.21349950 | 0.00% | 0.000R |  | 4h | UNAMBIGUOUS_15M |
| 35559 | SPXUSDT | SHORT | Trend Continuation | 4h | 0.32689800 | 0.33668800 | 0.30911700 | 0.31984000 | 39.69% | 0.721R | 5.75h | 8h | UNAMBIGUOUS_15M |
| 35580 | WLFIUSDT | SHORT | Trend Continuation | 4h | 0.05473200 | 0.05561300 | 0.05331900 | 0.05364100 | 77.21% | 1.238R | 28.00h | 36h | UNAMBIGUOUS_15M |
| 35585 | SNXUSDT | SHORT | Trend Continuation | 4h | 0.21388600 | 0.22039800 | 0.20474700 | 0.21153000 | 25.78% | 0.362R | 3.25h | 4h | UNAMBIGUOUS_15M |
| 35599 | UMAUSDT | SHORT | Trend Continuation | 4h | 0.35726050 | 0.36740700 | 0.34309700 | 0.35726050 | 0.00% | 0.000R |  | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35606 | SKYUSDT | SHORT | Trend Continuation | 4h | 0.05636000 | 0.05828300 | 0.05360300 | 0.05508100 | 46.39% | 0.665R | 8.00h | 20h | UNAMBIGUOUS_15M |
| 35607 | JUPUSDT | SHORT | Trend Continuation | 4h | 0.18272750 | 0.18708400 | 0.17534400 | 0.18129000 | 19.47% | 0.330R | 7.50h | 8h | UNAMBIGUOUS_15M |
| 35608 | JUPUSDT | SHORT | Trend Continuation | 4h | 0.18316350 | 0.18804100 | 0.17604700 | 0.18129000 | 26.33% | 0.384R | 3.50h | 4h | UNAMBIGUOUS_15M |
| 35618 | SKYUSDT | SHORT | Trend Continuation | 4h | 0.05625250 | 0.05812700 | 0.05327100 | 0.05571700 | 17.96% | 0.286R | 5.50h | 12h | UNAMBIGUOUS_15M |
| 35636 | SNXUSDT | SHORT | Trend Continuation | 4h | 0.21376000 | 0.22065200 | 0.20349300 | 0.21376000-0.21296000 | 0.00-7.79% | 0.000-0.116R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
| 35655 | GOATUSDT | SHORT | Trend Continuation | 12h | 0.01272650 | 0.01332300 | 0.01185800 | 0.01257500 | 17.44% | 0.254R | 11.50h | 12h | UNAMBIGUOUS_15M |
| 35730 | BCHUSDT | SHORT | Trend Continuation | 4h | 209.32804350 | 214.69621400 | 201.57142900 | 208.23000000 | 14.16% | 0.205R | 4.75h | 16h | UNAMBIGUOUS_15M |
| 35736 | BCHUSDT | SHORT | Trend Continuation | 4h | 208.77389350 | 213.63421400 | 200.37142900 | 208.23000000 | 6.47% | 0.112R | 0.75h | 12h | UNAMBIGUOUS_15M |
| 35738 | MEMEUSDT | SHORT | Trend Continuation | 4h | 0.00049250 | 0.00050800 | 0.00047100 | 0.00049100 | 6.98% | 0.097R | 0.00h | 8h | UNAMBIGUOUS_15M |
| 35742 | HYPEUSDT | SHORT | Trend Continuation | 4h | 54.12460300 | 55.80918600 | 51.15957100 | 52.76100000 | 45.99% | 0.809R | 13.25h | 20h | UNAMBIGUOUS_15M |
| 35744 | FILUSDT | SHORT | Trend Continuation | 4h | 0.68201250 | 0.70102600 | 0.64747700 | 0.67554000 | 18.74% | 0.340R | 5.00h | 12h | UNAMBIGUOUS_15M |
| 35745 | FILUSDT | SHORT | Trend Continuation | 4h | 0.68654800 | 0.70731800 | 0.65488300 | 0.67554000 | 34.76% | 0.530R | 1.00h | 8h | UNAMBIGUOUS_15M |
| 35746 | HYPEUSDT | SHORT | Trend Continuation | 4h | 54.20038350 | 55.87195000 | 51.48700000 | 52.76100000 | 53.05% | 0.861R | 9.25h | 16h | UNAMBIGUOUS_15M |
| 35749 | SEIUSDT | SHORT | Trend Continuation | 4h | 0.04171700 | 0.04302000 | 0.03957500 | 0.04165500 | 2.89% | 0.048R | 4.00h | 16h | UNAMBIGUOUS_15M |
| 35753 | FILUSDT | SHORT | Trend Continuation | 4h | 0.68609300 | 0.70391700 | 0.65890700 | 0.68177000 | 15.90% | 0.243R | 0.25h | 4h | UNAMBIGUOUS_15M |
| 35755 | BCHUSDT | SHORT | Trend Continuation | 4h | 209.47149100 | 215.01039300 | 201.80428600 | 209.42000000 | 0.67% | 0.009R | 0.00h | 4h | UNAMBIGUOUS_15M |
| 35763 | GOATUSDT | SHORT | Trend Continuation | 4h | 0.01243650 | 0.01283100 | 0.01172000 | 0.01234500 | 12.77% | 0.232R | 1.50h | 12h | UNAMBIGUOUS_15M |
| 35782 | VINEUSDT | SHORT | Trend Continuation | 4h | 0.00841100 | 0.00861400 | 0.00809000 | 0.00833400 | 23.99% | 0.379R | 2.00h | 4h | UNAMBIGUOUS_15M |
| 35796 | VINEUSDT | SHORT | Trend Continuation | 4h | 0.00841200 | 0.00859900 | 0.00812600 | 0.00841200-0.00837800 | 0.00-11.89% | 0.000-0.182R | 0.00h | 0h | AMBIGUOUS_SAME_15M_ENTRY_SL |
