# Edge research: do Brooks' context filters make any setup positive?

Run date 2026-12-05. Research only: the scanner's defaults and its `disabled` list were not changed.
Code: `pa_scanner/research.py` (`python -m pa_scanner.research [--holdout]`). The design below is the one in
that module's docstring. It was written down before any result was looked at.

## Conclusion

**No setup passes, so nothing is enabled.** Four of the six TRAIN candidates passed TEST (2022-2024). All four
lost money on HOLDOUT (2025-2026), so the rule "enable only if HOLDOUT avg R > 0" rejects every one of them.
`output/validation.json` records `"configs": []`. All 12 setups stay disabled, as before.

In plain English:

- **Unfiltered, the setups are no better than random entries.** On TRAIN, 205 of the 312 cells beat the
  random baseline, and 112 of the 312 have a positive average R. But most edges are a few hundredths of an R:
  smaller than costs and noise.
- **The context filters do find pockets that look good on 2017-2021.** For example, H2 bull with a good signal
  bar (F4), swing stop and measured-move target made +0.40R per trade. Some of these held up on 2022-2024,
  which mostly means they held up in 2023.
- **None of them survived 2025-2026.** H2 bull E3 F4 was the strongest TEST result (+0.30R, the only one with a
  day-clustered t-stat above 2). On HOLDOUT it lost 0.18R per trade (t = -3.3).
- **Short setups never qualified.** In every split, random short entries lose 0.1-0.25R per trade. The best
  short cell on TRAIN, L1 strong E3 with F1, made +0.08R with PF 1.11. That is below the PF bar of 1.15.
- **The "edge" of the long candidates is mostly market direction.** Random long entries with the E3 exit made
  +0.17R in TRAIN and TEST (a rising market and a wide target) and -0.11R in HOLDOUT. Measured against random
  entries, two candidates still did better on HOLDOUT: failed breakout long E2 F3 (+0.11R) and wedge bottom
  E2 F6 (+0.10R). But they still lost money in absolute terms, so they do not pass.

Caveats that apply to everything above:

1. **Multiple comparisons.** The brief said "max ~40 combinations". I read that as per setup: 3 exits x 9
   filter sets = 27. That gave 312 TRAIN cells in all. With that many cells, a few will qualify by chance.
   TEST and HOLDOUT are there to catch exactly that, and they did.
2. **Survivorship.** The universe is today's Nifty 500 members, backtested over 2017-2026. Stocks that left
   the index are missing, which biases long results upward. The real edge is therefore no better than shown.
3. **2023 dominates TEST.** Every TEST passer has its best year in 2023, a broad mid- and small-cap rally:
   +0.36 to +0.65R per trade. Three of the four lost money in 2022 or 2024. Only h2_bull E3 F4 was
   positive in both of those years, and only barely in 2022 (+0.02R).
4. **Trades cluster on the same days.** Candidates average about 2 trades per signal day, with up to 34 on
   one day. Trades on the same day are not independent, so I report a t-stat computed on per-day means.
   Only h2_bull E3 F4 was above 2 on TEST.
5. Costs are 0.1% round trip. Slippage on stop entries in thin stocks is not modelled.

## BSE backfill change (same request)

`--bse-backfill` now refuses a splice when the **median** absolute close difference over the first 5
overlapping days is above 1%. Before, it refused when the **worst** day was above 1%. Over the `all_nse`
stocks that are short of history:

| check | spliced | refused | no BSE bars before the NSE listing |
|---|---|---|---|
| worst day <= 1% (old) | 83 | 158 | 131 |
| median <= 1% (new) | 172 | 69 | 131 |

## Pre-registered design

- **Data**
  - Today's Nifty 500 members: 497 with data.
  - Cleaned daily bars, 0.1% round-trip costs.
  - 275,478 simulated trades in all: random baseline plus setups, x 3 exits.
- **Splits**, by signal date:
  - TRAIN 2017-2021
  - TEST 2022-2024
  - HOLDOUT 2025-now (to 2026-12-03)
- **Baseline.** Random signal bars: 5% of each stock's bars after bar 60, with a fixed seed. Each one is traded
  long (buy stop above the bar) and short (sell stop below it), with the same exits. The unfiltered random
  result for the same direction, exit and split is the baseline.
- **Filters.** Each is computed from bars up to and including the signal bar.
  - F1, market always-in: Nifty's always-in direction matches the trade, and Nifty closed on that side of its
    20 EMA.
  - F2, strong stock trend: at least 15 of the last 20 closes on that side of the EMA, the EMA sloping the
    trade's way, and the 20-bar extreme made within the last 10 bars.
  - F3, not barbwire: the mean overlap with the previous bar over the last 10 bars is below 60% of the range.
  - F4, signal-bar quality: a trend bar in the trade direction, closing in the outer 25% of its range, with a
    body of at least 40% of the range and a range no more than 1.5 x ATR.
  - F5, location (pullback setups only): the signal bar's low (high for shorts) within 0.5 ATR of the EMA.
  - F6, relative strength: the 60-bar return beats Nifty's (longs), or trails it (shorts).
  - Filter sets per setup: none, each filter alone, F1+F2+F4, and all of them. That is 9 sets, or 8 where F5
    does not apply.
- **Exits.**
  - E1: stop beyond the signal bar, 1R target, max hold 20 bars.
  - E2: as E1 with a 2R target.
  - E3: stop beyond the pullback's swing extreme, T3 target (measured move; 3R if T3 is not beyond the fill),
    max hold 30 bars.
- **TRAIN qualifying cell:** at least 250 trades, avg R >= +0.08, PF >= 1.15, and avg R at least 0.05 above the
  baseline.
  - Per setup and exit, keep the qualifying cell with the fewest filters whose excess is within 0.02R of the
    best.
  - The top 6 of those by excess become the candidates.
- **TEST PASS:** at least 150 trades, avg R >= +0.08, PF >= 1.15, avg R > 0 in at least 2 of 2022/2023/2024,
  and avg R at least the TEST baseline + 0.05.
- **HOLDOUT:** run once, for TEST passers only. A candidate is enabled only if its avg R > 0.

## 1. Random-entry baseline

| split | exit | side | trades | win | avg_r | pf |
|---|---|---|---|---|---|---|
| TRAIN | E1 | long | 9530 | 0.449 | -0.127 | 0.780 |
| TRAIN | E2 | long | 9530 | 0.341 | -0.036 | 0.947 |
| TRAIN | E3 | long | 9530 | 0.380 | 0.171 | 1.285 |
| TRAIN | E1 | short | 9550 | 0.410 | -0.219 | 0.647 |
| TRAIN | E2 | short | 9550 | 0.289 | -0.220 | 0.705 |
| TRAIN | E3 | short | 9550 | 0.294 | -0.198 | 0.715 |
| TEST | E1 | long | 7545 | 0.458 | -0.117 | 0.795 |
| TEST | E2 | long | 7545 | 0.345 | -0.034 | 0.950 |
| TEST | E3 | long | 7545 | 0.381 | 0.175 | 1.287 |
| TEST | E1 | short | 7218 | 0.405 | -0.226 | 0.639 |
| TEST | E2 | short | 7218 | 0.277 | -0.243 | 0.680 |
| TEST | E3 | short | 7218 | 0.282 | -0.230 | 0.676 |
| HOLDOUT | E1 | long | 5274 | 0.425 | -0.189 | 0.689 |
| HOLDOUT | E2 | long | 5274 | 0.307 | -0.161 | 0.781 |
| HOLDOUT | E3 | long | 5274 | 0.312 | -0.108 | 0.844 |
| HOLDOUT | E1 | short | 5517 | 0.459 | -0.115 | 0.800 |
| HOLDOUT | E2 | short | 5517 | 0.326 | -0.089 | 0.875 |
| HOLDOUT | E3 | short | 5517 | 0.328 | -0.098 | 0.854 |

## 2. TRAIN: cells that qualify (13 of 312)

| setup | exit | filters | trades | win | avg_r | pf | excess |
|---|---|---|---|---|---|---|---|
| h2_bull | E2 | F3 | 498 | 0.402 | 0.107 | 1.172 | 0.143 |
| h2_bull | E3 | none | 1751 | 0.332 | 0.233 | 1.343 | 0.062 |
| h2_bull | E3 | F3 | 498 | 0.388 | 0.373 | 1.594 | 0.201 |
| h2_bull | E3 | F4 | 459 | 0.368 | 0.396 | 1.622 | 0.225 |
| h2_bull | E3 | F6 | 1254 | 0.343 | 0.257 | 1.382 | 0.086 |
| h1_strong | E3 | none | 437 | 0.297 | 0.224 | 1.308 | 0.053 |
| h1_strong | E3 | F3 | 274 | 0.314 | 0.295 | 1.419 | 0.124 |
| wedge_bottom | E2 | F6 | 678 | 0.400 | 0.097 | 1.167 | 0.133 |
| wedge_bottom | E3 | F1 | 612 | 0.342 | 0.242 | 1.358 | 0.071 |
| db_bull_flag | E2 | F4 | 525 | 0.385 | 0.107 | 1.172 | 0.143 |
| failed_bo_long | E1 | F3 | 374 | 0.543 | 0.084 | 1.191 | 0.210 |
| failed_bo_long | E2 | F3 | 374 | 0.417 | 0.119 | 1.216 | 0.155 |
| failed_bo_long | E2 | F6 | 510 | 0.402 | 0.103 | 1.179 | 0.139 |

## 3. TRAIN: candidates (selected mechanically)

| setup | exit | filters | trades | win | avg_r | pf | excess |
|---|---|---|---|---|---|---|---|
| h2_bull | E3 | F4 | 459 | 0.368 | 0.396 | 1.622 | 0.225 |
| failed_bo_long | E1 | F3 | 374 | 0.543 | 0.084 | 1.191 | 0.210 |
| failed_bo_long | E2 | F3 | 374 | 0.417 | 0.119 | 1.216 | 0.155 |
| db_bull_flag | E2 | F4 | 525 | 0.385 | 0.107 | 1.172 | 0.143 |
| h2_bull | E2 | F3 | 498 | 0.402 | 0.107 | 1.172 | 0.143 |
| wedge_bottom | E2 | F6 | 678 | 0.400 | 0.097 | 1.167 | 0.133 |

## 4. TEST (2022-2024, each candidate looked at once)

| setup | exit | filters | trades | win | avg_r | pf | baseline | excess | positive_years | failed | result |
|---|---|---|---|---|---|---|---|---|---|---|---|
| h2_bull | E3 | F4 | 483 | 0.337 | 0.297 | 1.436 | 0.175 | 0.122 | 3 |  | PASS |
| failed_bo_long | E1 | F3 | 326 | 0.543 | 0.063 | 1.134 | -0.117 | 0.180 | 2 | avgR>=0.08, PF>=1.15 | FAIL |
| failed_bo_long | E2 | F3 | 326 | 0.426 | 0.131 | 1.225 | -0.034 | 0.165 | 2 |  | PASS |
| db_bull_flag | E2 | F4 | 516 | 0.399 | 0.146 | 1.234 | -0.034 | 0.180 | 2 |  | PASS |
| h2_bull | E2 | F3 | 515 | 0.384 | 0.071 | 1.111 | -0.034 | 0.106 | 2 | avgR>=0.08, PF>=1.15 | FAIL |
| wedge_bottom | E2 | F6 | 556 | 0.424 | 0.164 | 1.277 | -0.034 | 0.198 | 2 |  | PASS |

### TEST by year

| setup | exit | filters | year | trades | win | avg_r | pf |
|---|---|---|---|---|---|---|---|
| h2_bull | E3 | F4 | 2022 | 150 | 0.293 | 0.016 | 1.022 |
| h2_bull | E3 | F4 | 2023 | 154 | 0.403 | 0.648 | 2.063 |
| h2_bull | E3 | F4 | 2024 | 179 | 0.318 | 0.231 | 1.334 |
| failed_bo_long | E1 | F3 | 2022 | 119 | 0.513 | -0.003 | 0.995 |
| failed_bo_long | E1 | F3 | 2023 | 86 | 0.593 | 0.143 | 1.349 |
| failed_bo_long | E1 | F3 | 2024 | 121 | 0.537 | 0.070 | 1.153 |
| failed_bo_long | E2 | F3 | 2022 | 119 | 0.361 | -0.017 | 0.975 |
| failed_bo_long | E2 | F3 | 2023 | 86 | 0.523 | 0.390 | 1.829 |
| failed_bo_long | E2 | F3 | 2024 | 121 | 0.421 | 0.093 | 1.160 |
| db_bull_flag | E2 | F4 | 2022 | 145 | 0.421 | 0.217 | 1.360 |
| db_bull_flag | E2 | F4 | 2023 | 196 | 0.474 | 0.390 | 1.721 |
| db_bull_flag | E2 | F4 | 2024 | 175 | 0.297 | -0.187 | 0.746 |
| h2_bull | E2 | F3 | 2022 | 170 | 0.329 | -0.053 | 0.926 |
| h2_bull | E2 | F3 | 2023 | 147 | 0.456 | 0.258 | 1.461 |
| h2_bull | E2 | F3 | 2024 | 198 | 0.379 | 0.039 | 1.060 |
| wedge_bottom | E2 | F6 | 2022 | 163 | 0.362 | -0.014 | 0.979 |
| wedge_bottom | E2 | F6 | 2023 | 204 | 0.500 | 0.361 | 1.707 |
| wedge_bottom | E2 | F6 | 2024 | 189 | 0.397 | 0.104 | 1.167 |

### TEST: clustering by date

`share_on_busy_days` is the share of a candidate's trades taken on days with 5 or more of its signals.
`day_clustered_t` is the t-stat of the per-day mean R.

| setup | exit | filters | signal_days | trades_per_day | max_per_day | share_on_busy_days | day_clustered_t |
|---|---|---|---|---|---|---|---|
| h2_bull | E3 | F4 | 235 | 2.055 | 21 | 0.308 | 2.960 |
| failed_bo_long | E1 | F3 | 155 | 2.103 | 15 | 0.301 | 0.777 |
| failed_bo_long | E2 | F3 | 155 | 2.103 | 15 | 0.301 | 0.651 |
| db_bull_flag | E2 | F4 | 265 | 1.947 | 22 | 0.281 | 0.587 |
| h2_bull | E2 | F3 | 239 | 2.155 | 34 | 0.373 | 1.306 |
| wedge_bottom | E2 | F6 | 234 | 2.376 | 23 | 0.374 | 1.902 |

## 5. HOLDOUT (2025-now, TEST passers only, run once)

| setup | exit | filters | trades | win | avg_r | pf | baseline | excess | signal_days | max_per_day | day_clustered_t | result |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| h2_bull | E3 | F4 | 284 | 0.250 | -0.183 | 0.772 | -0.108 | -0.075 | 144 | 18 | -3.305 | REJECT |
| failed_bo_long | E2 | F3 | 336 | 0.345 | -0.054 | 0.919 | -0.161 | 0.107 | 123 | 17 | -0.835 | REJECT |
| db_bull_flag | E2 | F4 | 326 | 0.288 | -0.230 | 0.696 | -0.161 | -0.070 | 175 | 18 | -2.789 | REJECT |
| wedge_bottom | E2 | F6 | 620 | 0.340 | -0.064 | 0.907 | -0.161 | 0.097 | 200 | 25 | -0.535 | REJECT |

### HOLDOUT by year

| setup | exit | filters | year | trades | win | avg_r | pf |
|---|---|---|---|---|---|---|---|
| h2_bull | E3 | F4 | 2025 | 178 | 0.281 | -0.047 | 0.940 |
| h2_bull | E3 | F4 | 2026 | 106 | 0.198 | -0.411 | 0.510 |
| failed_bo_long | E2 | F3 | 2025 | 114 | 0.351 | -0.078 | 0.881 |
| failed_bo_long | E2 | F3 | 2026 | 222 | 0.342 | -0.042 | 0.938 |
| db_bull_flag | E2 | F4 | 2025 | 205 | 0.273 | -0.295 | 0.627 |
| db_bull_flag | E2 | F4 | 2026 | 121 | 0.314 | -0.121 | 0.828 |
| wedge_bottom | E2 | F6 | 2025 | 249 | 0.265 | -0.290 | 0.619 |
| wedge_bottom | E2 | F6 | 2026 | 371 | 0.391 | 0.088 | 1.138 |

## Appendix: full TRAIN ablation (312 cells)

`avgR-baseline` is the cell's avg R minus the random baseline for the same direction and exit.
`random same filters (info)` is random entries that pass the same filters. It is shown for information only
and was not used for selection.

| setup | exit | filters | trades | win% | avgR | pf | avgR-baseline | random same filters (info) |
|---|---|---|---|---|---|---|---|---|
| h2_bull | E1 | none | 1751 | 48.544 | -0.052 | 0.904 | 0.075 | -0.127 |
| h2_bull | E1 | F1 | 796 | 48.367 | -0.041 | 0.923 | 0.085 | -0.102 |
| h2_bull | E1 | F2 | 1480 | 48.446 | -0.055 | 0.899 | 0.072 | -0.159 |
| h2_bull | E1 | F3 | 498 | 52.410 | 0.033 | 1.067 | 0.159 | -0.086 |
| h2_bull | E1 | F4 | 459 | 48.366 | -0.046 | 0.914 | 0.081 | -0.034 |
| h2_bull | E1 | F5 | 1331 | 47.183 | -0.078 | 0.860 | 0.048 | -0.113 |
| h2_bull | E1 | F6 | 1254 | 49.681 | -0.028 | 0.947 | 0.099 | -0.126 |
| h2_bull | E1 | F1+F2+F4 | 166 | 47.590 | -0.061 | 0.889 | 0.066 | 0.039 |
| h2_bull | E1 | F1+F2+F3+F4+F5+F6 | 24 | 70.833 | 0.372 | 2.237 | 0.499 | 0.482 |
| h2_bull | E2 | none | 1751 | 37.179 | 0.036 | 1.055 | 0.072 | -0.036 |
| h2_bull | E2 | F1 | 796 | 37.814 | 0.062 | 1.096 | 0.098 | -0.008 |
| h2_bull | E2 | F2 | 1480 | 36.486 | 0.018 | 1.028 | 0.054 | -0.106 |
| h2_bull | E2 | F3 | 498 | 40.161 | 0.107 | 1.172 | 0.143 | 0.008 |
| h2_bull | E2 | F4 | 459 | 37.908 | 0.073 | 1.114 | 0.109 | 0.024 |
| h2_bull | E2 | F5 | 1331 | 35.687 | 0.010 | 1.015 | 0.046 | -0.011 |
| h2_bull | E2 | F6 | 1254 | 37.241 | 0.031 | 1.047 | 0.067 | -0.040 |
| h2_bull | E2 | F1+F2+F4 | 166 | 36.145 | 0.031 | 1.047 | 0.067 | -0.011 |
| h2_bull | E2 | F1+F2+F3+F4+F5+F6 | 24 | 45.833 | 0.238 | 1.427 | 0.274 | 0.578 |
| h2_bull | E3 | none | 1751 | 33.181 | 0.233 | 1.343 | 0.062 | 0.171 |
| h2_bull | E3 | F1 | 796 | 32.538 | 0.187 | 1.272 | 0.016 | 0.180 |
| h2_bull | E3 | F2 | 1480 | 32.162 | 0.219 | 1.316 | 0.048 | 0.062 |
| h2_bull | E3 | F3 | 498 | 38.755 | 0.373 | 1.594 | 0.201 | 0.165 |
| h2_bull | E3 | F4 | 459 | 36.819 | 0.396 | 1.622 | 0.225 | 0.171 |
| h2_bull | E3 | F5 | 1331 | 31.330 | 0.177 | 1.252 | 0.006 | 0.190 |
| h2_bull | E3 | F6 | 1254 | 34.290 | 0.257 | 1.382 | 0.086 | 0.190 |
| h2_bull | E3 | F1+F2+F4 | 166 | 34.337 | 0.181 | 1.270 | 0.010 | 0.158 |
| h2_bull | E3 | F1+F2+F3+F4+F5+F6 | 24 | 54.167 | 0.716 | 2.477 | 0.545 | 0.368 |
| l2_bear | E1 | none | 2042 | 41.920 | -0.197 | 0.677 | 0.022 | -0.219 |
| l2_bear | E1 | F1 | 532 | 40.414 | -0.225 | 0.639 | -0.006 | -0.224 |
| l2_bear | E1 | F2 | 1694 | 42.857 | -0.175 | 0.707 | 0.044 | -0.243 |
| l2_bear | E1 | F3 | 604 | 41.722 | -0.183 | 0.700 | 0.036 | -0.203 |
| l2_bear | E1 | F4 | 702 | 45.157 | -0.111 | 0.806 | 0.108 | -0.109 |
| l2_bear | E1 | F5 | 1554 | 41.055 | -0.215 | 0.655 | 0.004 | -0.260 |
| l2_bear | E1 | F6 | 1630 | 43.190 | -0.169 | 0.715 | 0.050 | -0.199 |
| l2_bear | E1 | F1+F2+F4 | 149 | 42.953 | -0.143 | 0.749 | 0.076 | -0.125 |
| l2_bear | E1 | F1+F2+F3+F4+F5+F6 | 32 | 43.750 | -0.132 | 0.771 | 0.087 | -0.277 |
| l2_bear | E2 | none | 2042 | 30.362 | -0.155 | 0.787 | 0.065 | -0.220 |
| l2_bear | E2 | F1 | 532 | 27.444 | -0.249 | 0.669 | -0.029 | -0.220 |
| l2_bear | E2 | F2 | 1694 | 30.992 | -0.133 | 0.814 | 0.087 | -0.267 |
| l2_bear | E2 | F3 | 604 | 28.808 | -0.194 | 0.741 | 0.026 | -0.218 |
| l2_bear | E2 | F4 | 702 | 33.333 | -0.057 | 0.918 | 0.163 | -0.127 |
| l2_bear | E2 | F5 | 1554 | 29.537 | -0.166 | 0.777 | 0.055 | -0.241 |
| l2_bear | E2 | F6 | 1630 | 31.227 | -0.129 | 0.820 | 0.091 | -0.180 |
| l2_bear | E2 | F1+F2+F4 | 149 | 28.188 | -0.199 | 0.725 | 0.022 | -0.264 |
| l2_bear | E2 | F1+F2+F3+F4+F5+F6 | 32 | 31.250 | -0.068 | 0.904 | 0.152 | -0.669 |
| l2_bear | E3 | none | 2042 | 22.723 | -0.219 | 0.722 | -0.021 | -0.198 |
| l2_bear | E3 | F1 | 532 | 22.180 | -0.284 | 0.642 | -0.085 | -0.133 |
| l2_bear | E3 | F2 | 1694 | 22.727 | -0.213 | 0.731 | -0.015 | -0.255 |
| l2_bear | E3 | F3 | 604 | 24.172 | -0.130 | 0.833 | 0.068 | -0.197 |
| l2_bear | E3 | F4 | 702 | 25.641 | -0.114 | 0.849 | 0.084 | -0.201 |
| l2_bear | E3 | F5 | 1554 | 22.394 | -0.214 | 0.730 | -0.015 | -0.164 |
| l2_bear | E3 | F6 | 1630 | 22.945 | -0.204 | 0.741 | -0.005 | -0.152 |
| l2_bear | E3 | F1+F2+F4 | 149 | 27.517 | -0.177 | 0.760 | 0.021 | -0.322 |
| l2_bear | E3 | F1+F2+F3+F4+F5+F6 | 32 | 25.000 | -0.138 | 0.821 | 0.060 | -0.680 |
| h1_strong | E1 | none | 437 | 46.682 | -0.098 | 0.825 | 0.029 | -0.127 |
| h1_strong | E1 | F1 | 222 | 51.802 | 0.009 | 1.018 | 0.136 | -0.102 |
| h1_strong | E1 | F2 | 239 | 46.444 | -0.106 | 0.810 | 0.020 | -0.159 |
| h1_strong | E1 | F3 | 274 | 48.540 | -0.055 | 0.897 | 0.071 | -0.086 |
| h1_strong | E1 | F4 | 98 | 47.959 | -0.072 | 0.866 | 0.054 | -0.034 |
| h1_strong | E1 | F5 | 68 | 50.000 | -0.017 | 0.966 | 0.109 | -0.113 |
| h1_strong | E1 | F6 | 341 | 44.282 | -0.147 | 0.748 | -0.020 | -0.126 |
| h1_strong | E1 | F1+F2+F4 | 28 | 32.143 | -0.386 | 0.456 | -0.259 | 0.039 |
| h1_strong | E1 | F1+F2+F3+F4+F5+F6 | 3 | 33.333 | -0.363 | 0.470 | -0.236 | 0.482 |
| h1_strong | E2 | none | 437 | 33.867 | -0.029 | 0.957 | 0.007 | -0.036 |
| h1_strong | E2 | F1 | 222 | 37.838 | 0.106 | 1.167 | 0.142 | -0.008 |
| h1_strong | E2 | F2 | 239 | 31.799 | -0.109 | 0.846 | -0.074 | -0.106 |
| h1_strong | E2 | F3 | 274 | 37.591 | 0.077 | 1.121 | 0.113 | 0.008 |
| h1_strong | E2 | F4 | 98 | 35.714 | -0.007 | 0.990 | 0.029 | 0.024 |
| h1_strong | E2 | F5 | 68 | 33.824 | 0.001 | 1.002 | 0.037 | -0.011 |
| h1_strong | E2 | F6 | 341 | 32.845 | -0.068 | 0.901 | -0.033 | -0.040 |
| h1_strong | E2 | F1+F2+F4 | 28 | 28.571 | -0.183 | 0.754 | -0.147 | -0.011 |
| h1_strong | E2 | F1+F2+F3+F4+F5+F6 | 3 | 33.333 | -0.030 | 0.957 | 0.006 | 0.578 |
| h1_strong | E3 | none | 437 | 29.748 | 0.224 | 1.308 | 0.053 | 0.171 |
| h1_strong | E3 | F1 | 222 | 34.685 | 0.477 | 1.700 | 0.306 | 0.180 |
| h1_strong | E3 | F2 | 239 | 26.778 | 0.122 | 1.161 | -0.049 | 0.062 |
| h1_strong | E3 | F3 | 274 | 31.387 | 0.295 | 1.419 | 0.124 | 0.165 |
| h1_strong | E3 | F4 | 98 | 27.551 | 0.047 | 1.063 | -0.124 | 0.171 |
| h1_strong | E3 | F5 | 68 | 33.824 | 0.283 | 1.424 | 0.112 | 0.190 |
| h1_strong | E3 | F6 | 341 | 28.739 | 0.149 | 1.203 | -0.022 | 0.190 |
| h1_strong | E3 | F1+F2+F4 | 28 | 25.000 | -0.072 | 0.908 | -0.243 | 0.158 |
| h1_strong | E3 | F1+F2+F3+F4+F5+F6 | 3 | 33.333 | 0.610 | 1.890 | 0.439 | 0.368 |
| l1_strong | E1 | none | 1450 | 47.862 | -0.081 | 0.853 | 0.137 | -0.219 |
| l1_strong | E1 | F1 | 424 | 49.292 | -0.048 | 0.910 | 0.171 | -0.224 |
| l1_strong | E1 | F2 | 811 | 48.089 | -0.072 | 0.869 | 0.147 | -0.243 |
| l1_strong | E1 | F3 | 624 | 49.840 | -0.031 | 0.941 | 0.188 | -0.203 |
| l1_strong | E1 | F4 | 482 | 50.000 | -0.033 | 0.938 | 0.186 | -0.109 |
| l1_strong | E1 | F5 | 411 | 45.742 | -0.129 | 0.777 | 0.090 | -0.260 |
| l1_strong | E1 | F6 | 1218 | 49.015 | -0.058 | 0.893 | 0.161 | -0.199 |
| l1_strong | E1 | F1+F2+F4 | 110 | 47.273 | -0.096 | 0.829 | 0.123 | -0.125 |
| l1_strong | E1 | F1+F2+F3+F4+F5+F6 | 2 | 50.000 | -0.034 | 0.935 | 0.185 | -0.277 |
| l1_strong | E2 | none | 1450 | 33.655 | -0.068 | 0.903 | 0.152 | -0.220 |
| l1_strong | E2 | F1 | 424 | 37.736 | 0.052 | 1.079 | 0.272 | -0.220 |
| l1_strong | E2 | F2 | 811 | 34.649 | -0.036 | 0.948 | 0.184 | -0.267 |
| l1_strong | E2 | F3 | 624 | 36.538 | 0.016 | 1.024 | 0.236 | -0.218 |
| l1_strong | E2 | F4 | 482 | 34.855 | -0.025 | 0.963 | 0.195 | -0.127 |
| l1_strong | E2 | F5 | 411 | 29.197 | -0.213 | 0.722 | 0.007 | -0.241 |
| l1_strong | E2 | F6 | 1218 | 34.483 | -0.049 | 0.929 | 0.171 | -0.180 |
| l1_strong | E2 | F1+F2+F4 | 110 | 36.364 | 0.038 | 1.057 | 0.259 | -0.264 |
| l1_strong | E2 | F1+F2+F3+F4+F5+F6 | 2 | 50.000 | 0.466 | 1.904 | 0.687 | -0.669 |
| l1_strong | E3 | none | 1450 | 23.103 | -0.165 | 0.792 | 0.033 | -0.198 |
| l1_strong | E3 | F1 | 424 | 28.774 | 0.079 | 1.109 | 0.277 | -0.133 |
| l1_strong | E3 | F2 | 811 | 22.565 | -0.167 | 0.790 | 0.032 | -0.255 |
| l1_strong | E3 | F3 | 624 | 22.756 | -0.176 | 0.777 | 0.022 | -0.197 |
| l1_strong | E3 | F4 | 482 | 21.577 | -0.244 | 0.693 | -0.046 | -0.201 |
| l1_strong | E3 | F5 | 411 | 19.951 | -0.260 | 0.689 | -0.062 | -0.164 |
| l1_strong | E3 | F6 | 1218 | 23.481 | -0.150 | 0.809 | 0.048 | -0.152 |
| l1_strong | E3 | F1+F2+F4 | 110 | 22.727 | -0.248 | 0.678 | -0.049 | -0.322 |
| l1_strong | E3 | F1+F2+F3+F4+F5+F6 | 2 | 0.000 | -1.046 | 0.000 | -0.848 | -0.680 |
| wedge_bottom | E1 | none | 2396 | 49.958 | -0.021 | 0.958 | 0.105 | -0.127 |
| wedge_bottom | E1 | F1 | 612 | 50.163 | -0.021 | 0.959 | 0.106 | -0.102 |
| wedge_bottom | E1 | F2 | 70 | 60.000 | 0.226 | 1.579 | 0.353 | -0.159 |
| wedge_bottom | E1 | F3 | 1038 | 52.408 | 0.030 | 1.063 | 0.157 | -0.086 |
| wedge_bottom | E1 | F4 | 360 | 48.333 | -0.072 | 0.868 | 0.054 | -0.034 |
| wedge_bottom | E1 | F6 | 678 | 52.212 | 0.033 | 1.069 | 0.159 | -0.126 |
| wedge_bottom | E1 | F1+F2+F4 | 2 | 100.000 | 0.973 |  | 1.099 | 0.039 |
| wedge_bottom | E1 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | 0.013 |
| wedge_bottom | E2 | none | 2396 | 38.397 | 0.040 | 1.065 | 0.076 | -0.036 |
| wedge_bottom | E2 | F1 | 612 | 39.706 | 0.067 | 1.109 | 0.103 | -0.008 |
| wedge_bottom | E2 | F2 | 70 | 50.000 | 0.383 | 1.801 | 0.419 | -0.106 |
| wedge_bottom | E2 | F3 | 1038 | 39.981 | 0.081 | 1.137 | 0.117 | 0.008 |
| wedge_bottom | E2 | F4 | 360 | 38.611 | 0.046 | 1.072 | 0.081 | 0.024 |
| wedge_bottom | E2 | F6 | 678 | 39.971 | 0.097 | 1.167 | 0.133 | -0.040 |
| wedge_bottom | E2 | F1+F2+F4 | 2 | 100.000 | 1.973 |  | 2.009 | -0.011 |
| wedge_bottom | E2 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | 0.062 |
| wedge_bottom | E3 | none | 2396 | 32.429 | 0.138 | 1.201 | -0.033 | 0.171 |
| wedge_bottom | E3 | F1 | 612 | 34.150 | 0.242 | 1.358 | 0.071 | 0.180 |
| wedge_bottom | E3 | F2 | 70 | 48.571 | 0.572 | 2.090 | 0.401 | 0.062 |
| wedge_bottom | E3 | F3 | 1038 | 33.815 | 0.176 | 1.265 | 0.005 | 0.165 |
| wedge_bottom | E3 | F4 | 360 | 34.722 | 0.175 | 1.253 | 0.004 | 0.171 |
| wedge_bottom | E3 | F6 | 678 | 34.956 | 0.209 | 1.318 | 0.038 | 0.190 |
| wedge_bottom | E3 | F1+F2+F4 | 2 | 100.000 | 2.974 |  | 2.803 | 0.158 |
| wedge_bottom | E3 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | 0.258 |
| wedge_top | E1 | none | 3353 | 45.810 | -0.117 | 0.789 | 0.102 | -0.219 |
| wedge_top | E1 | F1 | 331 | 41.692 | -0.190 | 0.683 | 0.029 | -0.224 |
| wedge_top | E1 | F2 | 52 | 48.077 | -0.065 | 0.875 | 0.154 | -0.243 |
| wedge_top | E1 | F3 | 1508 | 47.480 | -0.082 | 0.848 | 0.137 | -0.203 |
| wedge_top | E1 | F4 | 547 | 45.521 | -0.120 | 0.788 | 0.098 | -0.109 |
| wedge_top | E1 | F6 | 1050 | 45.714 | -0.129 | 0.770 | 0.090 | -0.199 |
| wedge_top | E1 | F1+F2+F4 | 1 | 100.000 | 0.969 |  | 1.188 | -0.125 |
| wedge_top | E1 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | -0.081 |
| wedge_top | E2 | none | 3353 | 31.613 | -0.157 | 0.775 | 0.063 | -0.220 |
| wedge_top | E2 | F1 | 331 | 29.909 | -0.148 | 0.793 | 0.072 | -0.220 |
| wedge_top | E2 | F2 | 52 | 42.308 | 0.083 | 1.144 | 0.303 | -0.267 |
| wedge_top | E2 | F3 | 1508 | 32.427 | -0.141 | 0.795 | 0.079 | -0.218 |
| wedge_top | E2 | F4 | 547 | 31.079 | -0.173 | 0.759 | 0.047 | -0.127 |
| wedge_top | E2 | F6 | 1050 | 32.190 | -0.160 | 0.770 | 0.060 | -0.180 |
| wedge_top | E2 | F1+F2+F4 | 1 | 0.000 | -1.031 | 0.000 | -0.811 | -0.264 |
| wedge_top | E2 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | -0.245 |
| wedge_top | E3 | none | 3353 | 22.547 | -0.225 | 0.719 | -0.027 | -0.198 |
| wedge_top | E3 | F1 | 331 | 25.378 | -0.069 | 0.910 | 0.130 | -0.133 |
| wedge_top | E3 | F2 | 52 | 38.462 | 0.140 | 1.224 | 0.338 | -0.255 |
| wedge_top | E3 | F3 | 1508 | 23.475 | -0.198 | 0.750 | 0.000 | -0.197 |
| wedge_top | E3 | F4 | 547 | 23.218 | -0.224 | 0.725 | -0.025 | -0.201 |
| wedge_top | E3 | F6 | 1050 | 24.476 | -0.152 | 0.806 | 0.046 | -0.152 |
| wedge_top | E3 | F1+F2+F4 | 1 | 0.000 | -1.031 | 0.000 | -0.832 | -0.322 |
| wedge_top | E3 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | -0.324 |
| db_bull_flag | E1 | none | 1914 | 48.798 | -0.048 | 0.909 | 0.079 | -0.127 |
| db_bull_flag | E1 | F1 | 816 | 47.304 | -0.080 | 0.854 | 0.047 | -0.102 |
| db_bull_flag | E1 | F2 | 1255 | 48.207 | -0.058 | 0.890 | 0.068 | -0.159 |
| db_bull_flag | E1 | F3 | 403 | 50.124 | 0.001 | 1.001 | 0.127 | -0.086 |
| db_bull_flag | E1 | F4 | 525 | 53.333 | 0.044 | 1.091 | 0.170 | -0.034 |
| db_bull_flag | E1 | F5 | 1343 | 47.729 | -0.074 | 0.863 | 0.052 | -0.113 |
| db_bull_flag | E1 | F6 | 1431 | 49.336 | -0.038 | 0.926 | 0.088 | -0.126 |
| db_bull_flag | E1 | F1+F2+F4 | 165 | 55.152 | 0.075 | 1.161 | 0.201 | 0.039 |
| db_bull_flag | E1 | F1+F2+F3+F4+F5+F6 | 19 | 57.895 | 0.131 | 1.305 | 0.258 | 0.482 |
| db_bull_flag | E2 | none | 1914 | 36.520 | 0.010 | 1.015 | 0.046 | -0.036 |
| db_bull_flag | E2 | F1 | 816 | 33.824 | -0.070 | 0.897 | -0.034 | -0.008 |
| db_bull_flag | E2 | F2 | 1255 | 35.060 | -0.042 | 0.936 | -0.006 | -0.106 |
| db_bull_flag | E2 | F3 | 403 | 38.213 | 0.069 | 1.112 | 0.105 | 0.008 |
| db_bull_flag | E2 | F4 | 525 | 38.476 | 0.107 | 1.172 | 0.143 | 0.024 |
| db_bull_flag | E2 | F5 | 1343 | 35.890 | -0.007 | 0.989 | 0.028 | -0.011 |
| db_bull_flag | E2 | F6 | 1431 | 37.247 | 0.023 | 1.036 | 0.059 | -0.040 |
| db_bull_flag | E2 | F1+F2+F4 | 165 | 40.606 | 0.151 | 1.246 | 0.187 | -0.011 |
| db_bull_flag | E2 | F1+F2+F3+F4+F5+F6 | 19 | 42.105 | 0.237 | 1.397 | 0.272 | 0.578 |
| db_bull_flag | E3 | none | 1914 | 29.833 | 0.127 | 1.179 | -0.044 | 0.171 |
| db_bull_flag | E3 | F1 | 816 | 27.574 | 0.062 | 1.084 | -0.109 | 0.180 |
| db_bull_flag | E3 | F2 | 1255 | 27.968 | 0.072 | 1.098 | -0.099 | 0.062 |
| db_bull_flag | E3 | F3 | 403 | 33.251 | 0.204 | 1.306 | 0.033 | 0.165 |
| db_bull_flag | E3 | F4 | 525 | 31.429 | 0.181 | 1.264 | 0.010 | 0.171 |
| db_bull_flag | E3 | F5 | 1343 | 29.710 | 0.138 | 1.193 | -0.033 | 0.190 |
| db_bull_flag | E3 | F6 | 1431 | 31.097 | 0.158 | 1.228 | -0.013 | 0.190 |
| db_bull_flag | E3 | F1+F2+F4 | 165 | 28.485 | 0.147 | 1.205 | -0.024 | 0.158 |
| db_bull_flag | E3 | F1+F2+F3+F4+F5+F6 | 19 | 26.316 | 0.298 | 1.415 | 0.127 | 0.368 |
| dt_bear_flag | E1 | none | 1775 | 43.437 | -0.163 | 0.723 | 0.056 | -0.219 |
| dt_bear_flag | E1 | F1 | 451 | 43.016 | -0.169 | 0.715 | 0.050 | -0.224 |
| dt_bear_flag | E1 | F2 | 1078 | 42.486 | -0.178 | 0.702 | 0.041 | -0.243 |
| dt_bear_flag | E1 | F3 | 447 | 39.374 | -0.235 | 0.629 | -0.016 | -0.203 |
| dt_bear_flag | E1 | F4 | 692 | 48.410 | -0.052 | 0.903 | 0.167 | -0.109 |
| dt_bear_flag | E1 | F5 | 1160 | 42.931 | -0.178 | 0.703 | 0.041 | -0.260 |
| dt_bear_flag | E1 | F6 | 1444 | 43.837 | -0.155 | 0.736 | 0.064 | -0.199 |
| dt_bear_flag | E1 | F1+F2+F4 | 114 | 43.860 | -0.153 | 0.740 | 0.066 | -0.125 |
| dt_bear_flag | E1 | F1+F2+F3+F4+F5+F6 | 13 | 53.846 | 0.049 | 1.103 | 0.268 | -0.277 |
| dt_bear_flag | E2 | none | 1775 | 30.817 | -0.149 | 0.792 | 0.071 | -0.220 |
| dt_bear_flag | E2 | F1 | 451 | 29.047 | -0.208 | 0.715 | 0.012 | -0.220 |
| dt_bear_flag | E2 | F2 | 1078 | 30.056 | -0.179 | 0.751 | 0.041 | -0.267 |
| dt_bear_flag | E2 | F3 | 447 | 27.740 | -0.213 | 0.715 | 0.008 | -0.218 |
| dt_bear_flag | E2 | F4 | 692 | 33.671 | -0.035 | 0.948 | 0.185 | -0.127 |
| dt_bear_flag | E2 | F5 | 1160 | 30.948 | -0.129 | 0.821 | 0.091 | -0.241 |
| dt_bear_flag | E2 | F6 | 1444 | 31.094 | -0.136 | 0.811 | 0.084 | -0.180 |
| dt_bear_flag | E2 | F1+F2+F4 | 114 | 26.316 | -0.291 | 0.616 | -0.070 | -0.264 |
| dt_bear_flag | E2 | F1+F2+F3+F4+F5+F6 | 13 | 23.077 | -0.428 | 0.459 | -0.208 | -0.669 |
| dt_bear_flag | E3 | none | 1775 | 21.465 | -0.282 | 0.648 | -0.083 | -0.198 |
| dt_bear_flag | E3 | F1 | 451 | 20.621 | -0.346 | 0.568 | -0.148 | -0.133 |
| dt_bear_flag | E3 | F2 | 1078 | 20.223 | -0.279 | 0.659 | -0.081 | -0.255 |
| dt_bear_flag | E3 | F3 | 447 | 19.911 | -0.291 | 0.645 | -0.093 | -0.197 |
| dt_bear_flag | E3 | F4 | 692 | 23.410 | -0.211 | 0.728 | -0.012 | -0.201 |
| dt_bear_flag | E3 | F5 | 1160 | 21.207 | -0.278 | 0.655 | -0.080 | -0.164 |
| dt_bear_flag | E3 | F6 | 1444 | 21.676 | -0.261 | 0.673 | -0.063 | -0.152 |
| dt_bear_flag | E3 | F1+F2+F4 | 114 | 20.175 | -0.329 | 0.593 | -0.130 | -0.322 |
| dt_bear_flag | E3 | F1+F2+F3+F4+F5+F6 | 13 | 15.385 | -0.346 | 0.566 | -0.148 | -0.680 |
| failed_bo_long | E1 | none | 1021 | 51.616 | 0.021 | 1.044 | 0.148 | -0.127 |
| failed_bo_long | E1 | F1 | 286 | 47.552 | -0.047 | 0.911 | 0.079 | -0.102 |
| failed_bo_long | E1 | F2 | 45 | 53.333 | 0.043 | 1.099 | 0.169 | -0.159 |
| failed_bo_long | E1 | F3 | 374 | 54.278 | 0.084 | 1.191 | 0.210 | -0.086 |
| failed_bo_long | E1 | F4 | 135 | 53.333 | 0.052 | 1.108 | 0.179 | -0.034 |
| failed_bo_long | E1 | F6 | 510 | 51.765 | 0.021 | 1.044 | 0.148 | -0.126 |
| failed_bo_long | E1 | F1+F2+F4 | 0 |  |  |  |  | 0.039 |
| failed_bo_long | E1 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | 0.013 |
| failed_bo_long | E2 | none | 1021 | 39.373 | 0.068 | 1.115 | 0.104 | -0.036 |
| failed_bo_long | E2 | F1 | 286 | 39.161 | 0.080 | 1.133 | 0.116 | -0.008 |
| failed_bo_long | E2 | F2 | 45 | 44.444 | 0.107 | 1.206 | 0.142 | -0.106 |
| failed_bo_long | E2 | F3 | 374 | 41.711 | 0.119 | 1.216 | 0.155 | 0.008 |
| failed_bo_long | E2 | F4 | 135 | 42.222 | 0.171 | 1.301 | 0.207 | 0.024 |
| failed_bo_long | E2 | F6 | 510 | 40.196 | 0.103 | 1.179 | 0.139 | -0.040 |
| failed_bo_long | E2 | F1+F2+F4 | 0 |  |  |  |  | -0.011 |
| failed_bo_long | E2 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | 0.062 |
| failed_bo_long | E3 | none | 1021 | 32.713 | 0.073 | 1.110 | -0.098 | 0.171 |
| failed_bo_long | E3 | F1 | 286 | 33.566 | 0.136 | 1.204 | -0.035 | 0.180 |
| failed_bo_long | E3 | F2 | 45 | 37.778 | 0.033 | 1.058 | -0.138 | 0.062 |
| failed_bo_long | E3 | F3 | 374 | 36.631 | 0.148 | 1.240 | -0.023 | 0.165 |
| failed_bo_long | E3 | F4 | 135 | 32.593 | 0.142 | 1.209 | -0.029 | 0.171 |
| failed_bo_long | E3 | F6 | 510 | 34.510 | 0.134 | 1.206 | -0.037 | 0.190 |
| failed_bo_long | E3 | F1+F2+F4 | 0 |  |  |  |  | 0.158 |
| failed_bo_long | E3 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | 0.258 |
| failed_bo_short | E1 | none | 1673 | 46.085 | -0.115 | 0.793 | 0.104 | -0.219 |
| failed_bo_short | E1 | F1 | 157 | 42.675 | -0.165 | 0.713 | 0.054 | -0.224 |
| failed_bo_short | E1 | F2 | 38 | 60.526 | 0.187 | 1.488 | 0.406 | -0.243 |
| failed_bo_short | E1 | F3 | 707 | 49.222 | -0.049 | 0.906 | 0.170 | -0.203 |
| failed_bo_short | E1 | F4 | 270 | 46.296 | -0.108 | 0.809 | 0.111 | -0.109 |
| failed_bo_short | E1 | F6 | 861 | 48.780 | -0.070 | 0.869 | 0.149 | -0.199 |
| failed_bo_short | E1 | F1+F2+F4 | 1 | 0.000 | -1.019 | 0.000 | -0.800 | -0.125 |
| failed_bo_short | E1 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | -0.081 |
| failed_bo_short | E2 | none | 1673 | 32.636 | -0.146 | 0.788 | 0.074 | -0.220 |
| failed_bo_short | E2 | F1 | 157 | 31.847 | -0.156 | 0.771 | 0.064 | -0.220 |
| failed_bo_short | E2 | F2 | 38 | 50.000 | 0.241 | 1.487 | 0.461 | -0.267 |
| failed_bo_short | E2 | F3 | 707 | 34.795 | -0.084 | 0.873 | 0.136 | -0.218 |
| failed_bo_short | E2 | F4 | 270 | 33.333 | -0.117 | 0.831 | 0.103 | -0.127 |
| failed_bo_short | E2 | F6 | 861 | 35.308 | -0.099 | 0.851 | 0.121 | -0.180 |
| failed_bo_short | E2 | F1+F2+F4 | 1 | 0.000 | -1.019 | 0.000 | -0.799 | -0.264 |
| failed_bo_short | E2 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | -0.245 |
| failed_bo_short | E3 | none | 1673 | 23.790 | -0.227 | 0.713 | -0.029 | -0.198 |
| failed_bo_short | E3 | F1 | 157 | 28.662 | -0.103 | 0.861 | 0.095 | -0.133 |
| failed_bo_short | E3 | F2 | 38 | 42.105 | 0.146 | 1.252 | 0.345 | -0.255 |
| failed_bo_short | E3 | F3 | 707 | 25.177 | -0.186 | 0.762 | 0.013 | -0.197 |
| failed_bo_short | E3 | F4 | 270 | 25.926 | -0.210 | 0.731 | -0.012 | -0.201 |
| failed_bo_short | E3 | F6 | 861 | 27.178 | -0.131 | 0.828 | 0.068 | -0.152 |
| failed_bo_short | E3 | F1+F2+F4 | 1 | 0.000 | -1.019 | 0.000 | -0.821 | -0.322 |
| failed_bo_short | E3 | F1+F2+F3+F4+F6 | 0 |  |  |  |  | -0.324 |
| ma_gap_bull | E1 | none | 1006 | 45.229 | -0.129 | 0.775 | -0.002 | -0.127 |
| ma_gap_bull | E1 | F1 | 501 | 43.114 | -0.183 | 0.697 | -0.057 | -0.102 |
| ma_gap_bull | E1 | F2 | 772 | 45.078 | -0.133 | 0.770 | -0.006 | -0.159 |
| ma_gap_bull | E1 | F3 | 324 | 46.605 | -0.073 | 0.863 | 0.054 | -0.086 |
| ma_gap_bull | E1 | F4 | 31 | 64.516 | 0.208 | 1.544 | 0.335 | -0.034 |
| ma_gap_bull | E1 | F5 | 759 | 44.401 | -0.160 | 0.733 | -0.033 | -0.113 |
| ma_gap_bull | E1 | F6 | 894 | 46.868 | -0.099 | 0.824 | 0.028 | -0.126 |
| ma_gap_bull | E1 | F1+F2+F4 | 11 | 63.636 | 0.256 | 1.690 | 0.383 | 0.039 |
| ma_gap_bull | E1 | F1+F2+F3+F4+F5+F6 | 5 | 80.000 | 0.591 | 3.883 | 0.718 | 0.482 |
| ma_gap_bull | E2 | none | 1006 | 35.089 | -0.065 | 0.903 | -0.030 | -0.036 |
| ma_gap_bull | E2 | F1 | 501 | 31.537 | -0.193 | 0.732 | -0.157 | -0.008 |
| ma_gap_bull | E2 | F2 | 772 | 34.715 | -0.082 | 0.879 | -0.046 | -0.106 |
| ma_gap_bull | E2 | F3 | 324 | 37.654 | 0.005 | 1.008 | 0.040 | 0.008 |
| ma_gap_bull | E2 | F4 | 31 | 35.484 | -0.168 | 0.744 | -0.132 | 0.024 |
| ma_gap_bull | E2 | F5 | 759 | 32.806 | -0.122 | 0.830 | -0.086 | -0.011 |
| ma_gap_bull | E2 | F6 | 894 | 36.577 | -0.026 | 0.961 | 0.010 | -0.040 |
| ma_gap_bull | E2 | F1+F2+F4 | 11 | 27.273 | -0.344 | 0.538 | -0.308 | -0.011 |
| ma_gap_bull | E2 | F1+F2+F3+F4+F5+F6 | 5 | 60.000 | 0.471 | 2.147 | 0.507 | 0.578 |
| ma_gap_bull | E3 | none | 1006 | 29.722 | 0.118 | 1.162 | -0.053 | 0.171 |
| ma_gap_bull | E3 | F1 | 501 | 27.545 | -0.081 | 0.895 | -0.252 | 0.180 |
| ma_gap_bull | E3 | F2 | 772 | 28.627 | 0.054 | 1.072 | -0.117 | 0.062 |
| ma_gap_bull | E3 | F3 | 324 | 29.630 | 0.068 | 1.096 | -0.103 | 0.165 |
| ma_gap_bull | E3 | F4 | 31 | 29.032 | -0.127 | 0.830 | -0.298 | 0.171 |
| ma_gap_bull | E3 | F5 | 759 | 26.877 | 0.046 | 1.059 | -0.125 | 0.190 |
| ma_gap_bull | E3 | F6 | 894 | 31.096 | 0.173 | 1.239 | 0.001 | 0.190 |
| ma_gap_bull | E3 | F1+F2+F4 | 11 | 18.182 | -0.286 | 0.659 | -0.458 | 0.158 |
| ma_gap_bull | E3 | F1+F2+F3+F4+F5+F6 | 5 | 40.000 | 0.598 | 1.965 | 0.427 | 0.368 |
| ma_gap_bear | E1 | none | 509 | 40.668 | -0.218 | 0.643 | 0.001 | -0.219 |
| ma_gap_bear | E1 | F1 | 164 | 37.805 | -0.280 | 0.552 | -0.061 | -0.224 |
| ma_gap_bear | E1 | F2 | 372 | 41.398 | -0.189 | 0.680 | 0.030 | -0.243 |
| ma_gap_bear | E1 | F3 | 249 | 38.153 | -0.259 | 0.588 | -0.040 | -0.203 |
| ma_gap_bear | E1 | F4 | 55 | 56.364 | 0.081 | 1.172 | 0.300 | -0.109 |
| ma_gap_bear | E1 | F5 | 407 | 39.803 | -0.242 | 0.615 | -0.023 | -0.260 |
| ma_gap_bear | E1 | F6 | 469 | 41.578 | -0.199 | 0.670 | 0.020 | -0.199 |
| ma_gap_bear | E1 | F1+F2+F4 | 12 | 66.667 | 0.287 | 1.787 | 0.506 | -0.125 |
| ma_gap_bear | E1 | F1+F2+F3+F4+F5+F6 | 3 | 100.000 | 0.986 |  | 1.205 | -0.277 |
| ma_gap_bear | E2 | none | 509 | 28.291 | -0.269 | 0.630 | -0.049 | -0.220 |
| ma_gap_bear | E2 | F1 | 164 | 27.439 | -0.322 | 0.559 | -0.102 | -0.220 |
| ma_gap_bear | E2 | F2 | 372 | 29.839 | -0.215 | 0.693 | 0.005 | -0.267 |
| ma_gap_bear | E2 | F3 | 249 | 26.908 | -0.277 | 0.620 | -0.057 | -0.218 |
| ma_gap_bear | E2 | F4 | 55 | 32.727 | -0.086 | 0.872 | 0.134 | -0.127 |
| ma_gap_bear | E2 | F5 | 407 | 27.273 | -0.278 | 0.631 | -0.057 | -0.241 |
| ma_gap_bear | E2 | F6 | 469 | 28.571 | -0.254 | 0.650 | -0.034 | -0.180 |
| ma_gap_bear | E2 | F1+F2+F4 | 12 | 25.000 | -0.253 | 0.651 | -0.033 | -0.264 |
| ma_gap_bear | E2 | F1+F2+F3+F4+F5+F6 | 3 | 33.333 | -0.157 | 0.785 | 0.063 | -0.669 |
| ma_gap_bear | E3 | none | 509 | 21.218 | -0.323 | 0.597 | -0.124 | -0.198 |
| ma_gap_bear | E3 | F1 | 164 | 21.951 | -0.319 | 0.594 | -0.121 | -0.133 |
| ma_gap_bear | E3 | F2 | 372 | 22.849 | -0.240 | 0.696 | -0.042 | -0.255 |
| ma_gap_bear | E3 | F3 | 249 | 21.687 | -0.306 | 0.616 | -0.108 | -0.197 |
| ma_gap_bear | E3 | F4 | 55 | 25.455 | -0.294 | 0.615 | -0.096 | -0.201 |
| ma_gap_bear | E3 | F5 | 407 | 19.165 | -0.357 | 0.569 | -0.159 | -0.164 |
| ma_gap_bear | E3 | F6 | 469 | 21.322 | -0.317 | 0.603 | -0.119 | -0.152 |
| ma_gap_bear | E3 | F1+F2+F4 | 12 | 25.000 | -0.423 | 0.474 | -0.224 | -0.322 |
| ma_gap_bear | E3 | F1+F2+F3+F4+F5+F6 | 3 | 33.333 | -0.538 | 0.262 | -0.340 | -0.680 |
