# Rating research: does PA + SMC + OB go with better results?

Run on 2026-12-06. Research only: no default was changed. Design (pre-registered, 16 combinations): `pa_scanner/rating_research.py` docstring; rules: `pa_scanner/ratings.py`.

## Answer

**Does a higher TOTAL go with better results on TEST (2022-2024)? NO.**

- (a) no bucket falls by more than 0.02R: no
- (b) top bucket (21-30) beats 0-10 by >= 0.10R: no (-0.042R)
- (c) top bucket beats random entries with the same rating by >= 0.05R: no

Each score alone, high group minus low group on TEST (helps if >= +0.05R): PA +0.151R (helps), SMC -0.078R (does not help), OB -0.108R (does not help)

smc_ob on TEST (Prompt 15 PASS rule incl. beating the same-condition control): smc_ob_long E2: FAIL, smc_ob_short E2: FAIL, smc_ob_long T3: FAIL, smc_ob_short T3: FAIL

E4 (OB stop) vs E2 on the same Brooks signals, TEST: long +0.052R (helps), short -0.055R (does not help)

2025-now was already seen in the edge research; it is shown below but decides nothing. The forward paper journal (TOTAL is recorded on every row) is the real test.

## TRAIN

### Brooks signals by TOTAL bucket (exit E2)

| bucket | trades | win | avg_r | pf | t_day | random_same | random_same_n | random_plain |
|---|---|---|---|---|---|---|---|---|
| 0-10 | 3877 | 36% | -0.026 | 0.96 | -1.54 | -0.116 | 15097 | -0.128 |
| 11-15 | 11225 | 34% | -0.082 | 0.88 | -3.81 | -0.174 | 3165 | -0.128 |
| 16-20 | 3123 | 33% | -0.092 | 0.87 | -3.34 | -0.189 | 801 | -0.128 |
| 21-30 | 1102 | 32% | -0.099 | 0.86 | -1.66 | +0.110 | 17 | -0.128 |

### Brooks signals by each score alone (exit E2)

| group | trades | win | avg_r | pf | t_day | random_same | random_same_n |
|---|---|---|---|---|---|---|---|
| PA >= 7 | 11048 | 34% | -0.062 | 0.91 | -2.45 |  | 0 |
| PA <= 6 | 8279 | 34% | -0.089 | 0.87 | -4.21 | -0.128 | 19080 |
| SMC >= 6 | 3455 | 33% | -0.111 | 0.84 | -4.43 | -0.127 | 4240 |
| SMC <= 5 | 15872 | 34% | -0.065 | 0.90 | -4.17 | -0.128 | 14840 |
| OB >= 6 | 2714 | 34% | -0.075 | 0.89 | -2.11 | -0.240 | 1999 |
| OB <= 5 | 16613 | 34% | -0.073 | 0.89 | -5.17 | -0.115 | 17081 |

### smc_ob signals

| signal | exit | trades | win | avg_r | pf | t_day | random_plain | control | control_n | years_positive |
|---|---|---|---|---|---|---|---|---|---|---|
| smc_ob_long | E2 | 3014 | 43% | +0.074 | 1.15 | 1.35 | -0.036 | +0.034 | 5705 | 4/5 |
| smc_ob_short | E2 | 5376 | 36% | -0.167 | 0.73 | -5.70 | -0.220 | -0.195 | 7902 | 2/5 |
| smc_ob_long | T3 | 3014 | 40% | +0.120 | 1.21 | 2.87 | +0.039 | +0.072 | 5705 | 4/5 |
| smc_ob_short | T3 | 5376 | 30% | -0.207 | 0.70 | -5.79 | -0.253 | -0.227 | 7902 | 1/5 |

### E4: OB stop vs E2 on the same Brooks signals

| E4 | trades | win | avg_r | pf | t_day | e2_same | e2_same_n | diff |
|---|---|---|---|---|---|---|---|---|
| long | 1561 | 44% | +0.121 | 1.25 | 1.71 | +0.040 | 1561 | +0.081 |
| short | 2497 | 37% | -0.131 | 0.78 | -3.13 | -0.130 | 2497 | -0.001 |

## TEST

### Brooks signals by TOTAL bucket (exit E2)

| bucket | trades | win | avg_r | pf | t_day | random_same | random_same_n | random_plain |
|---|---|---|---|---|---|---|---|---|
| 0-10 | 2189 | 34% | -0.086 | 0.87 | -3.03 | -0.125 | 11379 | -0.136 |
| 11-15 | 10043 | 35% | -0.050 | 0.93 | -3.93 | -0.176 | 2728 | -0.136 |
| 16-20 | 2816 | 33% | -0.088 | 0.87 | -3.39 | -0.185 | 635 | -0.136 |
| 21-30 | 985 | 32% | -0.128 | 0.82 | -1.89 | +0.291 | 21 | -0.136 |

### Brooks signals by each score alone (exit E2)

| group | trades | win | avg_r | pf | t_day | random_same | random_same_n |
|---|---|---|---|---|---|---|---|
| PA >= 7 | 9504 | 36% | -0.005 | 0.99 | -1.64 |  | 0 |
| PA <= 6 | 6529 | 31% | -0.156 | 0.78 | -6.92 | -0.136 | 14763 |
| SMC >= 6 | 3039 | 32% | -0.129 | 0.82 | -4.24 | -0.158 | 3495 |
| SMC <= 5 | 12994 | 34% | -0.051 | 0.92 | -3.77 | -0.130 | 11268 |
| OB >= 6 | 2370 | 31% | -0.159 | 0.78 | -4.17 | -0.224 | 1525 |
| OB <= 5 | 13663 | 35% | -0.050 | 0.93 | -3.75 | -0.126 | 13238 |

### smc_ob signals

| signal | exit | trades | win | avg_r | pf | t_day | random_plain | control | control_n | years_positive |
|---|---|---|---|---|---|---|---|---|---|---|
| smc_ob_long | E2 | 2435 | 42% | +0.054 | 1.10 | 0.39 | -0.034 | +0.068 | 4610 | 3/3 |
| smc_ob_short | E2 | 3573 | 32% | -0.242 | 0.64 | -7.25 | -0.243 | -0.240 | 5251 | 0/3 |
| smc_ob_long | T3 | 2435 | 39% | +0.154 | 1.26 | 1.42 | +0.051 | +0.190 | 4610 | 3/3 |
| smc_ob_short | T3 | 3573 | 26% | -0.288 | 0.61 | -6.93 | -0.283 | -0.292 | 5251 | 0/3 |

### E4: OB stop vs E2 on the same Brooks signals

| E4 | trades | win | avg_r | pf | t_day | e2_same | e2_same_n | diff |
|---|---|---|---|---|---|---|---|---|
| long | 1370 | 43% | +0.098 | 1.18 | 2.01 | +0.047 | 1370 | +0.052 |
| short | 2058 | 33% | -0.199 | 0.69 | -4.95 | -0.145 | 2058 | -0.055 |

## 2025-now (seen)

### Brooks signals by TOTAL bucket (exit E2)

| bucket | trades | win | avg_r | pf | t_day | random_same | random_same_n | random_plain |
|---|---|---|---|---|---|---|---|---|
| 0-10 | 1718 | 36% | -0.026 | 0.96 | -1.00 | -0.114 | 7900 | -0.127 |
| 11-15 | 6934 | 34% | -0.085 | 0.88 | -3.15 | -0.159 | 2203 | -0.127 |
| 16-20 | 2199 | 34% | -0.055 | 0.92 | -2.27 | -0.184 | 583 | -0.127 |
| 21-30 | 878 | 29% | -0.202 | 0.73 | -3.05 | -0.210 | 14 | -0.127 |

### Brooks signals by each score alone (exit E2)

| group | trades | win | avg_r | pf | t_day | random_same | random_same_n |
|---|---|---|---|---|---|---|---|
| PA >= 7 | 7061 | 33% | -0.095 | 0.87 | -3.76 |  | 0 |
| PA <= 6 | 4668 | 34% | -0.056 | 0.92 | -3.00 | -0.127 | 10700 |
| SMC >= 6 | 2514 | 33% | -0.101 | 0.86 | -3.81 | -0.175 | 2945 |
| SMC <= 5 | 9215 | 34% | -0.073 | 0.89 | -3.26 | -0.109 | 7755 |
| OB >= 6 | 1919 | 33% | -0.068 | 0.90 | -2.43 | -0.156 | 1231 |
| OB <= 5 | 9810 | 34% | -0.081 | 0.88 | -3.94 | -0.124 | 9469 |

### smc_ob signals

| signal | exit | trades | win | avg_r | pf | t_day | random_plain | control | control_n | years_positive |
|---|---|---|---|---|---|---|---|---|---|---|
| smc_ob_long | E2 | 2485 | 36% | -0.076 | 0.87 | -4.24 | -0.163 | -0.072 | 4467 | 0/2 |
| smc_ob_short | E2 | 2676 | 39% | -0.060 | 0.90 | -1.74 | -0.094 | -0.070 | 4077 | 1/2 |
| smc_ob_long | T3 | 2448 | 31% | -0.070 | 0.90 | -3.02 | -0.192 | -0.097 | 4414 | 0/2 |
| smc_ob_short | T3 | 2673 | 33% | -0.067 | 0.90 | -1.01 | -0.118 | -0.075 | 4072 | 0/2 |

### E4: OB stop vs E2 on the same Brooks signals

| E4 | trades | win | avg_r | pf | t_day | e2_same | e2_same_n | diff |
|---|---|---|---|---|---|---|---|---|
| long | 1222 | 41% | +0.059 | 1.10 | 0.35 | -0.058 | 1224 | +0.117 |
| short | 1521 | 41% | -0.016 | 0.97 | -1.74 | -0.046 | 1550 | +0.030 |

## Columns

`avg_r` after 0.1% costs; `t_day` t-stat of per-day averages; `random_same` random entries with the same rating (PA = filters only, so random entries rarely reach the top buckets); `random_plain` all random entries, same direction/exit; `control` bars meeting the smc_ob condition without the close trigger; `e2_same` E2 on the signals E4 applies to.

Trades simulated: 259,660 over 497 stocks.
