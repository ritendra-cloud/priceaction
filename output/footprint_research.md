# Early accumulation footprints: validation

Run on 2026-12-09. Design (pre-registered, 9 variants): `pa_scanner/footprint_research.py` docstring; rules: `pa_scanner/engine/footprints.py`. Liquid NSE stocks (nifty500 + all_nse, today's lists), costs 0.1%.

## Answer

**4 of 9 variants pass the pre-registered Prompt 15 rule on TEST (2022-2024): V2, V5, V6, V9. That is the rule's bar for an edge, but read the caveats below before trading it.**

Caveats (all from the same data, nothing re-fitted):
- 2025-now (not part of the decision, reported separately): every passing variant LOSES money, avg -0.27R to -0.18R per trade, PF 0.67-0.73. Random entries lost more (-0.38R to -0.32R): the footprints were better than chance, but not profitable on their own in a falling market for small and mid caps.
- V2: by year 2022 +0.17R, 2023 +0.65R, 2024 -0.02R; the best 1% of trades make 45% of the total R (avg without them +0.160R).
- V5: by year 2022 +0.04R, 2023 +0.23R, 2024 -0.04R; the best 1% of trades make 32% of the total R (avg without them +0.058R).
- V6: by year 2022 +0.12R, 2023 +0.62R, 2024 -0.02R; the best 1% of trades make 47% of the total R (avg without them +0.140R).
- V9: by year 2022 +0.10R, 2023 +0.44R, 2024 +0.01R; the best 1% of trades make 11% of the total R (avg without them +0.190R).
- 2023 carries the result; 2024 is about flat. Trades of one stock overlap (a TRIGGER can fire on several days of one base), so the 3,000+ trades are fewer independent bets than they look.

- Best on TEST: V2 (TRIGGER A/A+B, exit T3): 3,311 trades, 32% winners, avg +0.290R, PF 1.42; random same day +0.043R, base with < 2 footprints +0.058R. Failed: -.
- Over the 9 variants on TEST, footprint entries average +0.120R against random entries on the same days and +0.194R against entries in bases with fewer than 2 footprints.
- WATCH flags on TEST (14,923): 20-day return +1.87% vs +1.88% for random stocks of the same day and turnover; best move +10.9% vs +10.7%, worst -7.9% vs -7.7%.
- TRIGGER flags on TEST (13,056): 20-day return +2.10% vs +1.87% for random stocks of the same day and turnover; best move +11.1% vs +10.6%, worst -7.8% vs -7.6%.
- Early capture on TEST: 37% of the 4,389 moves of +25% in 40 days had a WATCH or TRIGGER 5-30 days before they started (random flags of the same density: 65%). Precision: 15.5% of flags were followed by such a move start 5-30 days later (random 15.0%); 20.6% reached +25% within 40 days at all (random 18.9%).
- Capture against random is unfair to the flags: a stock's real flags come in runs (a WATCH lasts days), while the random flags are spread over all stocks and days and so cover far more 26-day windows. Precision has no such problem, and it is only slightly better than random.
- In plain words: about 5 flags for every one that rises 25% within 40 days (x1.09 the rate of random liquid stocks on the same days). The flags are a slightly better than random place to look, not a forecast of big moves.

## a) Trades, TEST 2022-2024 (decides), all liquid stocks

| variant | rule | exit | trades | win | avg_r | pf | random | base_only | years_pos | result | failed |
|---|---|---|---|---|---|---|---|---|---|---|---|
| V1 | TRIGGER A/A+B | T2 | 3,311 | 41.0% | +0.084 | 1.15 | -0.025 | -0.125 | 2/3 | FAIL | PF>=1.15 |
| V2 | TRIGGER A/A+B | T3 | 3,311 | 31.8% | +0.290 | 1.42 | +0.043 | +0.058 | 2/3 | PASS |  |
| V3 | TRIGGER B | T2 | 578 | 43.6% | +0.091 | 1.17 | -0.001 | -0.125 | 1/3 | FAIL | 2of3 years>0 |
| V4 | TRIGGER B | T3 | 578 | 34.3% | +0.097 | 1.15 | +0.062 | +0.058 | 1/3 | FAIL | PF>=1.15, 2of3 years>0, random+0.05, base+0.05 |
| V5 | TRIGGER A/A+B/B | T2 | 3,889 | 41.4% | +0.085 | 1.15 | -0.021 | -0.125 | 2/3 | PASS |  |
| V6 | TRIGGER A/A+B/B | T3 | 3,889 | 32.1% | +0.261 | 1.38 | +0.046 | +0.058 | 2/3 | PASS |  |
| V7 | WATCH A/A+B | T2 | 1,156 | 44.5% | +0.072 | 1.15 | +0.060 | -0.125 | 1/3 | FAIL | avgR>=0.08, PF>=1.15, 2of3 years>0, random+0.05 |
| V8 | WATCH A/A+B | T3 | 1,156 | 39.0% | +0.161 | 1.27 | +0.174 | +0.058 | 1/3 | FAIL | 2of3 years>0, random+0.05 |
| V9 | TRIGGER A/A+B/B ACCUM>=6 | T2 | 459 | 47.5% | +0.213 | 1.45 | -0.063 | -0.125 | 3/3 | PASS |  |

### TRAIN, all liquid stocks

| variant | rule | exit | trades | win | avg_r | pf | random | base_only |
|---|---|---|---|---|---|---|---|---|
| V1 | TRIGGER A/A+B | T2 | 2,466 | 42.7% | +0.106 | 1.19 | +0.058 | -0.063 |
| V2 | TRIGGER A/A+B | T3 | 2,466 | 31.4% | +0.239 | 1.34 | +0.123 | +0.160 |
| V3 | TRIGGER B | T2 | 440 | 50.0% | +0.268 | 1.57 | +0.024 | -0.063 |
| V4 | TRIGGER B | T3 | 440 | 39.3% | +0.299 | 1.50 | +0.036 | +0.160 |
| V5 | TRIGGER A/A+B/B | T2 | 2,906 | 43.8% | +0.130 | 1.24 | +0.053 | -0.063 |
| V6 | TRIGGER A/A+B/B | T3 | 2,906 | 32.6% | +0.248 | 1.36 | +0.110 | +0.160 |
| V7 | WATCH A/A+B | T2 | 835 | 45.3% | +0.102 | 1.20 | +0.055 | -0.063 |
| V8 | WATCH A/A+B | T3 | 835 | 37.7% | +0.173 | 1.28 | +0.097 | +0.160 |
| V9 | TRIGGER A/A+B/B ACCUM>=6 | T2 | 302 | 49.7% | +0.201 | 1.42 | +0.148 | -0.063 |

### 2025-now, all liquid stocks

| variant | rule | exit | trades | win | avg_r | pf | random | base_only |
|---|---|---|---|---|---|---|---|---|
| V1 | TRIGGER A/A+B | T2 | 2,881 | 31.9% | -0.187 | 0.72 | -0.326 | -0.264 |
| V2 | TRIGGER A/A+B | T3 | 2,839 | 21.7% | -0.266 | 0.67 | -0.368 | -0.263 |
| V3 | TRIGGER B | T2 | 376 | 36.2% | -0.122 | 0.81 | -0.315 | -0.264 |
| V4 | TRIGGER B | T3 | 361 | 24.9% | -0.235 | 0.69 | -0.343 | -0.263 |
| V5 | TRIGGER A/A+B/B | T2 | 3,257 | 32.4% | -0.180 | 0.73 | -0.324 | -0.264 |
| V6 | TRIGGER A/A+B/B | T3 | 3,200 | 22.0% | -0.263 | 0.67 | -0.365 | -0.263 |
| V7 | WATCH A/A+B | T2 | 796 | 34.9% | -0.208 | 0.65 | -0.343 | -0.264 |
| V8 | WATCH A/A+B | T3 | 792 | 28.4% | -0.256 | 0.65 | -0.366 | -0.263 |
| V9 | TRIGGER A/A+B/B ACCUM>=6 | T2 | 450 | 32.7% | -0.189 | 0.72 | -0.379 | -0.264 |

### Avg R by signal year (every variant and the random entries with its exit)

| variant | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|
| V1 | +0.151 | -0.159 | -0.170 | +0.404 | +0.157 | +0.066 | +0.213 | -0.045 | -0.174 | -0.204 |
| V1 random | +0.034 | -0.271 | -0.111 | +0.135 | +0.046 | -0.165 | +0.197 | -0.189 | -0.292 | -0.403 |
| V2 | +0.240 | -0.395 | -0.123 | +0.750 | +0.400 | +0.166 | +0.655 | -0.016 | -0.280 | -0.248 |
| V2 random | +0.104 | -0.350 | -0.097 | +0.314 | +0.129 | -0.187 | +0.448 | -0.193 | -0.323 | -0.430 |
| V3 | +0.340 | +0.158 | +0.168 | +0.263 | +0.356 | -0.105 | +0.328 | -0.016 | -0.226 | -0.014 |
| V3 random | +0.034 | -0.271 | -0.111 | +0.135 | +0.046 | -0.165 | +0.197 | -0.189 | -0.292 | -0.403 |
| V4 | +0.640 | -0.104 | +0.173 | +0.624 | +0.299 | -0.167 | +0.444 | -0.071 | -0.269 | -0.196 |
| V4 random | +0.104 | -0.350 | -0.097 | +0.314 | +0.129 | -0.187 | +0.448 | -0.193 | -0.323 | -0.430 |
| V5 | +0.174 | -0.112 | -0.110 | +0.387 | +0.191 | +0.044 | +0.230 | -0.040 | -0.179 | -0.180 |
| V5 random | +0.034 | -0.271 | -0.111 | +0.135 | +0.046 | -0.165 | +0.197 | -0.189 | -0.292 | -0.403 |
| V6 | +0.288 | -0.352 | -0.071 | +0.735 | +0.383 | +0.123 | +0.625 | -0.025 | -0.279 | -0.242 |
| V6 random | +0.104 | -0.350 | -0.097 | +0.314 | +0.129 | -0.187 | +0.448 | -0.193 | -0.323 | -0.430 |
| V7 | +0.216 | -0.175 | -0.105 | +0.464 | -0.012 | -0.193 | +0.280 | -0.114 | -0.233 | -0.172 |
| V7 random | +0.034 | -0.271 | -0.111 | +0.135 | +0.046 | -0.165 | +0.197 | -0.189 | -0.292 | -0.403 |
| V8 | +0.261 | -0.071 | -0.210 | +0.581 | +0.148 | -0.368 | +0.527 | -0.118 | -0.248 | -0.267 |
| V8 random | +0.104 | -0.350 | -0.097 | +0.314 | +0.129 | -0.187 | +0.448 | -0.193 | -0.323 | -0.430 |
| V9 | +0.045 | +0.007 | +0.151 | +0.540 | +0.161 | +0.096 | +0.440 | +0.010 | -0.101 | -0.312 |
| V9 random | +0.034 | -0.271 | -0.111 | +0.135 | +0.046 | -0.165 | +0.197 | -0.189 | -0.292 | -0.403 |

### TEST, Nifty 500 members only

| variant | rule | exit | trades | win | avg_r | pf | random | base_only |
|---|---|---|---|---|---|---|---|---|
| V1 | TRIGGER A/A+B | T2 | 2,134 | 44.9% | +0.162 | 1.31 | +0.050 | -0.059 |
| V2 | TRIGGER A/A+B | T3 | 2,134 | 36.0% | +0.448 | 1.69 | +0.125 | +0.176 |
| V3 | TRIGGER B | T2 | 361 | 47.6% | +0.164 | 1.33 | +0.064 | -0.059 |
| V4 | TRIGGER B | T3 | 361 | 37.7% | +0.205 | 1.33 | +0.112 | +0.176 |
| V5 | TRIGGER A/A+B/B | T2 | 2,495 | 45.3% | +0.163 | 1.32 | +0.052 | -0.059 |
| V6 | TRIGGER A/A+B/B | T3 | 2,495 | 36.2% | +0.412 | 1.64 | +0.123 | +0.176 |
| V7 | WATCH A/A+B | T2 | 851 | 45.0% | +0.072 | 1.15 | +0.115 | -0.059 |
| V8 | WATCH A/A+B | T3 | 851 | 39.2% | +0.146 | 1.25 | +0.216 | +0.176 |
| V9 | TRIGGER A/A+B/B ACCUM>=6 | T2 | 311 | 52.7% | +0.299 | 1.71 | +0.030 | -0.059 |

## b) Event study (new flags vs random stocks, same day and turnover bucket)

`retK` close-to-close return after K sessions, `mfeK` best high, `maeK` worst low; `_rnd` the matched random average.

### TRAIN

| stage | flags | ret10 | ret10_rnd | mfe10 | mfe10_rnd | mae10 | mae10_rnd | ret20 | ret20_rnd | mfe20 | mfe20_rnd | mae20 | mae20_rnd | ret40 | ret40_rnd | mfe40 | mfe40_rnd | mae40 | mae40_rnd |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| WATCH | 10,711 | +1.3% | +1.1% | +7.7% | +7.5% | -5.5% | -5.5% | +2.1% | +1.9% | +11.3% | +11.0% | -7.7% | -7.8% | +3.7% | +3.6% | +17.0% | +16.6% | -10.9% | -10.8% |
| TRIGGER | 9,749 | +1.1% | +1.2% | +7.9% | +7.5% | -5.7% | -5.3% | +2.1% | +2.1% | +11.5% | +11.1% | -7.9% | -7.5% | +3.5% | +3.7% | +16.9% | +16.6% | -11.1% | -10.7% |

### TEST

| stage | flags | ret10 | ret10_rnd | mfe10 | mfe10_rnd | mae10 | mae10_rnd | ret20 | ret20_rnd | mfe20 | mfe20_rnd | mae20 | mae20_rnd | ret40 | ret40_rnd | mfe40 | mfe40_rnd | mae40 | mae40_rnd |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| WATCH | 14,923 | +0.8% | +0.9% | +7.4% | +7.3% | -5.7% | -5.5% | +1.9% | +1.9% | +10.9% | +10.7% | -7.9% | -7.7% | +3.5% | +3.7% | +16.2% | +16.0% | -10.7% | -10.5% |
| TRIGGER | 13,056 | +1.0% | +0.8% | +7.7% | +7.2% | -5.7% | -5.4% | +2.1% | +1.9% | +11.1% | +10.6% | -7.8% | -7.6% | +3.3% | +3.1% | +16.5% | +15.8% | -10.9% | -10.6% |

### 2025-now

| stage | flags | ret10 | ret10_rnd | mfe10 | mfe10_rnd | mae10 | mae10_rnd | ret20 | ret20_rnd | mfe20 | mfe20_rnd | mae20 | mae20_rnd | ret40 | ret40_rnd | mfe40 | mfe40_rnd | mae40 | mae40_rnd |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| WATCH | 14,365 | -0.3% | -0.1% | +6.5% | +6.4% | -6.1% | -5.8% | -0.3% | -0.0% | +9.3% | +9.2% | -8.7% | -8.3% | +0.0% | +0.5% | +13.3% | +13.2% | -11.9% | -11.4% |
| TRIGGER | 12,561 | -0.3% | +0.0% | +6.9% | +6.6% | -6.4% | -5.8% | -0.1% | +0.2% | +9.8% | +9.4% | -8.9% | -8.3% | +0.1% | +0.7% | +13.7% | +13.4% | -12.2% | -11.4% |

## c) Early capture: moves of +25% within 40 sessions

| split | moves | capture | capture_rnd | flag_bars | flags | prec_lead | prec_lead_rnd | prec_rose | prec_rose_rnd |
|---|---|---|---|---|---|---|---|---|---|
| TRAIN | 3,646 | 31.2% | 58.1% | 30,730 | 20,460 | 14.0% | 14.6% | 21.2% | 20.1% |
| TEST | 4,389 | 36.7% | 65.2% | 43,269 | 27,979 | 15.5% | 15.0% | 20.6% | 18.9% |
| 2025-now | 3,044 | 39.0% | 72.9% | 43,511 | 26,926 | 12.2% | 12.2% | 13.8% | 13.2% |

`capture`: moves with a WATCH/TRIGGER bar 5-30 sessions before the start (`capture_rnd`: random bars, same count per day). `prec_lead`: new flags followed by a move start 5-30 sessions later; `prec_rose`: new flags whose next 40 sessions reach +25%. `_rnd`: all liquid bars of the flag dates, weighted by flags per date.

## Footprint base rates (share of liquid bars where each is true)

| footprint | true on |
|---|---|
| base | 64.0% |
| range_contraction | 0.8% |
| volume_dryup | 20.1% |
| higher_lows | 26.2% |
| updown_volume | 14.2% |
| obv_divergence | 5.2% |
| cmf_positive | 21.7% |
| absorption | 14.6% |
| spring | 23.0% |
| pocket_pivot | 10.3% |
| rs_leading | 1.9% |
| band_turn | 14.0% |
| choch_up | 12.6% |
| in_discount_ob | 4.4% |
| tight_near_high | 2.7% |
| pattern_a | 6.1% |
| pattern_b | 1.2% |

(165 Nifty 500 stocks, every bar from bar 60.)

Trades simulated: 115,048 over 1,446 stocks. Survivorship bias: today's index lists only.
