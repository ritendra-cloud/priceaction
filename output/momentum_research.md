# Relative strength and market breadth: validation

Run on 2026-12-23. Design, written before any result was looked at: the docstring of `pa_scanner/momentum_research.py`.

## Answer

**Part A, holding the 25 strongest stocks: M2 passed TEST, but HOLDOUT did not confirm it.**

- M2 (momentum / risk): +12.2 points a year against holding every stock, t = 1.5 on monthly differences. Passed.
- M1 (12-1 momentum): +10.9 points a year against holding every stock, t = 1.2 on monthly differences. Failed: Sharpe above ALL.
- M2 on HOLDOUT (2025 on): NOT CONFIRMED, -3.1 points a year against holding every stock.
- M2 is followed forward on paper: `pa strength`.

Correction: the first run counted the session after each month end twice, which made every portfolio look better (M2 on TEST 45.3% a year instead of 37.5%, ALL 32.4% instead of 25.3%) and M2 narrowly fail TEST. Only that error was fixed; the rules, variants and periods are the ones fixed beforehand.

**Part B, market breadth as a switch for the long setups: G2 with exit E3 passed TEST, but HOLDOUT did not confirm it.**

- TRAIN: +0.241R with the switch on (2,391 trades), +0.080R with it off (4,901)
- TEST: +0.346R with the switch on (2,481 trades), +0.179R with it off (4,431)
- HOLDOUT: -0.145R with the switch on (1,274 trades), -0.112R with it off (3,916)

## Limits

- Only stocks listed today have files: failed and delisted companies are missing. That flatters every line, the pool included, so the yearly returns are too high. The comparison between lines is fairer, but momentum probably gains a little more from it.
- The 50-rupee floor uses split-adjusted prices, so some cheap-looking past prices were left out.
- 87 stocks lack the history before their latest price break (demerger or unadjusted split), known only later. With that history put back M2 makes 37.9% a year on TEST and -0.8% on HOLDOUT: the same verdicts.
- Not in the design, written down afterwards: z-scores are clipped at +/-3 and the 60-bar median turnover accepts 40 bars; breadth counts every stock that passes the pool rules, not only the top 500 (with the top 500: the same choice and the same verdicts). Other studies of this project had already used the HOLDOUT years, on other rules.
- 0.25% costs each way, no tax. Turnover near 9 times a year means short-term capital gains tax on most of it.

## Portfolios, TRAIN

|  | portfolio | a year | volatility | Sharpe | worst fall | traded a year | by year |
|---|---|---|---|---|---|---|---|
| ALL | every stock in the pool | +13.1% | 20% | 0.70 | -45% | 2x | 2018 -14%, 2019 +1%, 2020 +27%, 2021 +48% |
| M1 | 12-1 momentum | +28.6% | 23% | 1.20 | -46% | 8x | 2018 -20%, 2019 +12%, 2020 +41%, 2021 +117% |
| M2 | momentum / risk | +27.3% | 22% | 1.22 | -38% | 10x | 2018 -8%, 2019 +8%, 2020 +52%, 2021 +72% |
| M3 | near the 52-week high | +20.2% | 19% | 1.06 | -38% | 16x | 2018 -12%, 2019 +2%, 2020 +54%, 2021 +50% |
| M4 | M2, cash when Nifty is below its 200-day average | +18.8% | 18% | 1.07 | -22% | 9x | 2018 -15%, 2019 -3%, 2020 +40%, 2021 +72% |
| M5 | M2, cash when breadth is under 50% | +9.9% | 20% | 0.58 | -50% | 8x | 2018 -18%, 2019 -5%, 2020 +9%, 2021 +72% |
| M6 | M2, low-volatility half | +21.5% | 19% | 1.11 | -37% | 8x | 2018 -2%, 2019 +14%, 2020 +27%, 2021 +53% |
| NIFTY | Nifty 50 (no dividends) | +13.4% | 20% | 0.74 | -38% | 0x | 2018 +3%, 2019 +12%, 2020 +15%, 2021 +24% |

## Portfolios, TEST

|  | portfolio | a year | volatility | Sharpe | worst fall | traded a year | by year |
|---|---|---|---|---|---|---|---|
| ALL | every stock in the pool | +25.3% | 18% | 1.36 | -22% | 2x | 2022 +3%, 2023 +53%, 2024 +25% |
| M1 | 12-1 momentum | +36.2% | 27% | 1.29 | -30% | 9x | 2022 -3%, 2023 +82%, 2024 +42% |
| M2 | momentum / risk | +37.5% | 25% | 1.40 | -29% | 11x | 2022 +1%, 2023 +96%, 2024 +31% |
| M3 | near the 52-week high | +18.4% | 20% | 0.94 | -25% | 20x | 2022 -2%, 2023 +36%, 2024 +24% |
| M4 | M2, cash when Nifty is below its 200-day average | +31.3% | 22% | 1.34 | -20% | 10x | 2022 +1%, 2023 +71%, 2024 +31% |
| M5 | M2, cash when breadth is under 50% | +26.3% | 23% | 1.12 | -31% | 11x | 2022 -10%, 2023 +71%, 2024 +31% |
| M6 | M2, low-volatility half | +29.2% | 17% | 1.56 | -15% | 9x | 2022 +12%, 2023 +53%, 2024 +25% |
| NIFTY | Nifty 50 (no dividends) | +10.9% | 14% | 0.81 | -16% | 0x | 2022 +4%, 2023 +20%, 2024 +9% |

## Portfolios, HOLDOUT

|  | portfolio | a year | volatility | Sharpe | worst fall | traded a year | by year |
|---|---|---|---|---|---|---|---|
| ALL | every stock in the pool | +2.4% | 19% | 0.22 | -20% | 2x | 2025 -0%, 2026 +5% |
| M2 | momentum / risk | -0.7% | 25% | 0.10 | -32% | 11x | 2025 -17%, 2026 +19% |
| NIFTY | Nifty 50 (no dividends) | +4.0% | 13% | 0.36 | -16% | 0x | 2025 +11%, 2026 -2% |

## Breadth switch, TRAIN

| trades | switch | exit | on: trades | on: avg R | off: trades | off: avg R | on - off | years better |
|---|---|---|---|---|---|---|---|---|
| setups | G1 | E1 | 4,559 | -0.044 | 2,733 | -0.095 | +0.051 | 1 |
| setups | G1 | E2 | 4,559 | +0.020 | 2,733 | -0.057 | +0.077 | 1 |
| setups | G1 | E3 | 4,559 | +0.192 | 2,733 | +0.035 | +0.157 | 1 |
| setups | G2 | E1 | 2,391 | -0.039 | 4,901 | -0.075 | +0.036 | 2 |
| setups | G2 | E2 | 2,391 | +0.062 | 4,901 | -0.044 | +0.106 | 3 |
| setups | G2 | E3 | 2,391 | +0.241 | 4,901 | +0.080 | +0.161 | 4 |
| setups | G3 | E1 | 1,977 | -0.050 | 5,315 | -0.068 | +0.019 | 1 |
| setups | G3 | E2 | 1,977 | +0.034 | 5,315 | -0.025 | +0.060 | 2 |
| setups | G3 | E3 | 1,977 | +0.207 | 5,315 | +0.105 | +0.102 | 3 |
| random | G1 | E1 | 5,197 | -0.110 | 2,896 | -0.165 | +0.055 | 3 |
| random | G1 | E2 | 5,197 | -0.020 | 2,896 | -0.085 | +0.065 | 2 |
| random | G1 | E3 | 5,197 | +0.207 | 2,896 | +0.086 | +0.121 | 1 |
| random | G2 | E1 | 4,042 | -0.060 | 4,051 | -0.199 | +0.139 | 4 |
| random | G2 | E2 | 4,042 | +0.036 | 4,051 | -0.123 | +0.159 | 4 |
| random | G2 | E3 | 4,042 | +0.262 | 4,051 | +0.067 | +0.195 | 4 |
| random | G3 | E1 | 3,104 | -0.052 | 4,989 | -0.178 | +0.125 | 4 |
| random | G3 | E2 | 3,104 | +0.030 | 4,989 | -0.089 | +0.119 | 3 |
| random | G3 | E3 | 3,104 | +0.258 | 4,989 | +0.106 | +0.152 | 2 |

## Breadth switch, TEST

| trades | switch | exit | on: trades | on: avg R | off: trades | off: avg R | on - off | years better |
|---|---|---|---|---|---|---|---|---|
| setups | G1 | E1 | 4,713 | +0.003 | 2,199 | -0.024 | +0.027 | 1 |
| setups | G1 | E2 | 4,713 | +0.105 | 2,199 | +0.034 | +0.071 | 1 |
| setups | G1 | E3 | 4,713 | +0.296 | 2,199 | +0.115 | +0.181 | 2 |
| setups | G2 | E1 | 2,481 | -0.019 | 4,431 | +0.002 | -0.021 | 1 |
| setups | G2 | E2 | 2,481 | +0.085 | 4,431 | +0.081 | +0.004 | 1 |
| setups | G2 | E3 | 2,481 | +0.346 | 4,431 | +0.179 | +0.167 | 2 |
| setups | G3 | E1 | 2,214 | -0.007 | 4,698 | -0.005 | -0.002 | 1 |
| setups | G3 | E2 | 2,214 | +0.097 | 4,698 | +0.076 | +0.021 | 1 |
| setups | G3 | E3 | 2,214 | +0.377 | 4,698 | +0.174 | +0.203 | 3 |
| random | G1 | E1 | 5,051 | -0.121 | 2,494 | -0.110 | -0.011 | 1 |
| random | G1 | E2 | 5,051 | -0.034 | 2,494 | -0.035 | +0.002 | 1 |
| random | G1 | E3 | 5,051 | +0.177 | 2,494 | +0.173 | +0.004 | 1 |
| random | G2 | E1 | 3,953 | -0.086 | 3,592 | -0.152 | +0.066 | 2 |
| random | G2 | E2 | 3,953 | +0.014 | 3,592 | -0.087 | +0.102 | 3 |
| random | G2 | E3 | 3,953 | +0.211 | 3,592 | +0.136 | +0.075 | 2 |
| random | G3 | E1 | 3,236 | -0.096 | 4,309 | -0.133 | +0.037 | 2 |
| random | G3 | E2 | 3,236 | +0.009 | 4,309 | -0.066 | +0.075 | 2 |
| random | G3 | E3 | 3,236 | +0.228 | 4,309 | +0.136 | +0.092 | 1 |

## Breadth switch, HOLDOUT

| trades | switch | exit | on: trades | on: avg R | off: trades | off: avg R | on - off | years better |
|---|---|---|---|---|---|---|---|---|
| setups | G1 | E1 | 2,226 | -0.138 | 2,964 | -0.133 | -0.005 | 1 |
| setups | G1 | E2 | 2,226 | -0.086 | 2,964 | -0.117 | +0.030 | 1 |
| setups | G1 | E3 | 2,226 | -0.100 | 2,964 | -0.134 | +0.034 | 1 |
| setups | G2 | E1 | 1,274 | -0.163 | 3,916 | -0.127 | -0.036 | 1 |
| setups | G2 | E2 | 1,274 | -0.101 | 3,916 | -0.104 | +0.003 | 1 |
| setups | G2 | E3 | 1,274 | -0.145 | 3,916 | -0.112 | -0.034 | 1 |
| setups | G3 | E1 | 807 | -0.324 | 4,383 | -0.101 | -0.223 | 0 |
| setups | G3 | E2 | 807 | -0.316 | 4,383 | -0.065 | -0.251 | 0 |
| setups | G3 | E3 | 807 | -0.324 | 4,383 | -0.082 | -0.242 | 0 |
| random | G1 | E1 | 2,338 | -0.212 | 2,936 | -0.171 | -0.041 | 0 |
| random | G1 | E2 | 2,338 | -0.150 | 2,936 | -0.169 | +0.019 | 1 |
| random | G1 | E3 | 2,338 | -0.053 | 2,936 | -0.152 | +0.099 | 1 |
| random | G2 | E1 | 2,292 | -0.204 | 2,982 | -0.177 | -0.026 | 1 |
| random | G2 | E2 | 2,292 | -0.144 | 2,982 | -0.173 | +0.029 | 1 |
| random | G2 | E3 | 2,292 | -0.078 | 2,982 | -0.132 | +0.054 | 1 |
| random | G3 | E1 | 1,375 | -0.259 | 3,899 | -0.164 | -0.094 | 0 |
| random | G3 | E2 | 1,375 | -0.194 | 3,899 | -0.149 | -0.045 | 0 |
| random | G3 | E3 | 1,375 | -0.047 | 3,899 | -0.129 | +0.082 | 1 |
