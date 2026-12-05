# Walk-forward validation of the Al Brooks setups

Run on 2026-12-05 with `python -m pa_scanner.validate` (data to session 2026-12-04).

**Result: no setup is usable. All 12 are now in `Settings.disabled_setups`,
so `python -m pa_scanner scan` returns no candidates until that changes.**

## Setup

- Universe: Nifty 500 as of today (497 stocks with enough history), daily bars from Yahoo, split/dividend adjusted.
- Signals from 2017-02-14 to 2026-12-03. Each trade belongs to the period of its **signal date**:
  in-sample (IS) 2017-02-14 to 2021-12-31, out-of-sample (OOS) 2022-01-01 to 2026-12-03.
- Backtest: the conservative daily-bar rules in `pa_scanner/engine/backtest.py`
  (gap fills at the open, stop wins when a bar touches both, 0.1% round-trip cost),
  max hold 20 bars, every signal traded on its own. Trades still open at the end are excluded.
- USABLE rule, fixed before looking at the results and applied at the configured
  `target_r = 2.0`: OOS trades >= 50, OOS avg_r > 0.05, OOS profit factor > 1.1,
  and IS avg_r > 0.
- No rule number was changed, so nothing was re-run. Targets 1.0 and 1.5 are shown for
  information only: choosing the target from these OOS numbers would be tuning on the OOS period.
  Setups passing the three OOS conditions at each target: 1.0R: none;
  1.5R: none; 2.0R: none.

## Decision (target 2.0R)

| setup | IS avg_r | OOS trades | OOS avg_r | OOS PF | verdict | why |
|---|---|---|---|---|---|---|
| h2_bull | 0.036 | 2424 | 0.035 | 1.053 | DISABLED | OOS avg_r +0.035 <= 0.05; OOS PF 1.05 <= 1.1 |
| l2_bear | -0.172 | 2746 | -0.081 | 0.887 | DISABLED | OOS avg_r -0.081 <= 0.05; OOS PF 0.89 <= 1.1; IS avg_r -0.172 <= 0 |
| h1_strong | -0.037 | 711 | -0.110 | 0.848 | DISABLED | OOS avg_r -0.110 <= 0.05; OOS PF 0.85 <= 1.1; IS avg_r -0.037 <= 0 |
| l1_strong | -0.058 | 2071 | -0.162 | 0.781 | DISABLED | OOS avg_r -0.162 <= 0.05; OOS PF 0.78 <= 1.1; IS avg_r -0.058 <= 0 |
| wedge_bottom | 0.047 | 3684 | 0.000 | 1.000 | DISABLED | OOS avg_r +0.000 <= 0.05; OOS PF 1.00 <= 1.1 |
| wedge_top | -0.163 | 4979 | -0.146 | 0.793 | DISABLED | OOS avg_r -0.146 <= 0.05; OOS PF 0.79 <= 1.1; IS avg_r -0.163 <= 0 |
| db_bull_flag | 0.021 | 2495 | 0.019 | 1.028 | DISABLED | OOS avg_r +0.019 <= 0.05; OOS PF 1.03 <= 1.1 |
| dt_bear_flag | -0.164 | 2498 | -0.116 | 0.837 | DISABLED | OOS avg_r -0.116 <= 0.05; OOS PF 0.84 <= 1.1; IS avg_r -0.164 <= 0 |
| failed_bo_long | 0.077 | 1400 | 0.016 | 1.025 | DISABLED | OOS avg_r +0.016 <= 0.05; OOS PF 1.03 <= 1.1 |
| failed_bo_short | -0.151 | 2579 | -0.082 | 0.881 | DISABLED | OOS avg_r -0.082 <= 0.05; OOS PF 0.88 <= 1.1; IS avg_r -0.151 <= 0 |
| ma_gap_bull | -0.053 | 1357 | -0.036 | 0.945 | DISABLED | OOS avg_r -0.036 <= 0.05; OOS PF 0.94 <= 1.1; IS avg_r -0.053 <= 0 |
| ma_gap_bear | -0.275 | 846 | -0.300 | 0.599 | DISABLED | OOS avg_r -0.300 <= 0.05; OOS PF 0.60 <= 1.1; IS avg_r -0.275 <= 0 |

## Per-setup results, target_r 2.0 (the configured target)

| setup | IS trades | IS win | IS avg_r | IS PF | OOS trades | OOS win | OOS avg_r | OOS PF |
|---|---|---|---|---|---|---|---|---|
| h2_bull | 1830 | 0.372 | 0.036 | 1.055 | 2424 | 0.372 | 0.035 | 1.053 |
| l2_bear | 2074 | 0.300 | -0.172 | 0.765 | 2746 | 0.330 | -0.081 | 0.887 |
| h1_strong | 449 | 0.336 | -0.037 | 0.946 | 711 | 0.331 | -0.110 | 0.848 |
| l1_strong | 1476 | 0.340 | -0.058 | 0.917 | 2071 | 0.307 | -0.162 | 0.781 |
| wedge_bottom | 2424 | 0.385 | 0.047 | 1.077 | 3684 | 0.362 | 0.000 | 1.000 |
| wedge_top | 3456 | 0.315 | -0.163 | 0.767 | 4979 | 0.318 | -0.146 | 0.793 |
| db_bull_flag | 2007 | 0.369 | 0.021 | 1.033 | 2495 | 0.368 | 0.019 | 1.028 |
| dt_bear_flag | 1804 | 0.308 | -0.164 | 0.771 | 2498 | 0.323 | -0.116 | 0.837 |
| failed_bo_long | 1036 | 0.397 | 0.077 | 1.131 | 1400 | 0.374 | 0.016 | 1.025 |
| failed_bo_short | 1762 | 0.323 | -0.151 | 0.780 | 2579 | 0.338 | -0.082 | 0.881 |
| ma_gap_bull | 1066 | 0.356 | -0.053 | 0.920 | 1357 | 0.350 | -0.036 | 0.945 |
| ma_gap_bear | 519 | 0.283 | -0.275 | 0.622 | 846 | 0.271 | -0.300 | 0.599 |
| ALL | 19903 | 0.341 | -0.074 | 0.890 | 27790 | 0.339 | -0.072 | 0.895 |

## Per-setup results, target_r 1.5

| setup | IS trades | IS win | IS avg_r | IS PF | OOS trades | OOS win | OOS avg_r | OOS PF |
|---|---|---|---|---|---|---|---|---|
| h2_bull | 1830 | 0.427 | 0.027 | 1.045 | 2428 | 0.419 | -0.007 | 0.989 |
| l2_bear | 2074 | 0.344 | -0.192 | 0.721 | 2747 | 0.381 | -0.102 | 0.846 |
| h1_strong | 449 | 0.379 | -0.072 | 0.887 | 713 | 0.381 | -0.112 | 0.830 |
| l1_strong | 1476 | 0.390 | -0.076 | 0.882 | 2071 | 0.367 | -0.137 | 0.797 |
| wedge_bottom | 2424 | 0.428 | 0.023 | 1.041 | 3685 | 0.412 | -0.017 | 0.973 |
| wedge_top | 3456 | 0.371 | -0.132 | 0.796 | 4983 | 0.371 | -0.126 | 0.807 |
| db_bull_flag | 2007 | 0.415 | -0.005 | 0.992 | 2496 | 0.409 | -0.026 | 0.957 |
| dt_bear_flag | 1804 | 0.365 | -0.141 | 0.786 | 2501 | 0.383 | -0.098 | 0.849 |
| failed_bo_long | 1036 | 0.432 | 0.034 | 1.061 | 1400 | 0.423 | -0.006 | 0.990 |
| failed_bo_short | 1762 | 0.366 | -0.151 | 0.765 | 2583 | 0.395 | -0.056 | 0.911 |
| ma_gap_bull | 1066 | 0.410 | -0.040 | 0.935 | 1357 | 0.392 | -0.059 | 0.905 |
| ma_gap_bear | 519 | 0.328 | -0.251 | 0.634 | 846 | 0.319 | -0.270 | 0.617 |
| ALL | 19903 | 0.389 | -0.078 | 0.875 | 27810 | 0.390 | -0.076 | 0.880 |

## Per-setup results, target_r 1.0

| setup | IS trades | IS win | IS avg_r | IS PF | OOS trades | OOS win | OOS avg_r | OOS PF |
|---|---|---|---|---|---|---|---|---|
| h2_bull | 1830 | 0.487 | -0.049 | 0.909 | 2429 | 0.487 | -0.067 | 0.879 |
| l2_bear | 2074 | 0.417 | -0.208 | 0.659 | 2748 | 0.465 | -0.116 | 0.798 |
| h1_strong | 449 | 0.461 | -0.110 | 0.805 | 715 | 0.453 | -0.149 | 0.747 |
| l1_strong | 1476 | 0.482 | -0.075 | 0.864 | 2073 | 0.450 | -0.149 | 0.747 |
| wedge_bottom | 2424 | 0.500 | -0.017 | 0.966 | 3686 | 0.486 | -0.053 | 0.901 |
| wedge_top | 3456 | 0.456 | -0.122 | 0.782 | 4992 | 0.458 | -0.116 | 0.795 |
| db_bull_flag | 2007 | 0.491 | -0.042 | 0.919 | 2498 | 0.491 | -0.054 | 0.899 |
| dt_bear_flag | 1804 | 0.433 | -0.171 | 0.711 | 2504 | 0.457 | -0.127 | 0.778 |
| failed_bo_long | 1036 | 0.516 | 0.021 | 1.044 | 1401 | 0.495 | -0.041 | 0.921 |
| failed_bo_short | 1762 | 0.461 | -0.113 | 0.796 | 2584 | 0.487 | -0.045 | 0.915 |
| ma_gap_bull | 1066 | 0.461 | -0.111 | 0.803 | 1357 | 0.468 | -0.084 | 0.846 |
| ma_gap_bear | 519 | 0.405 | -0.224 | 0.633 | 850 | 0.401 | -0.235 | 0.625 |
| ALL | 19903 | 0.466 | -0.098 | 0.822 | 27837 | 0.470 | -0.094 | 0.831 |

## What the numbers say

1. **No edge after costs, and the result is stable.** All setups together lose
   -0.074R per trade in-sample and -0.072R out-of-sample at 2R. Nothing collapsed
   out of sample; the setups were never profitable enough in the first place.
2. **Shorts lose, longs are flat.** Whole history at 2R: longs 20,883 trades at
   +0.012R, shorts 26,810 trades at -0.140R.
   Every short setup is negative in both periods.
3. **The best long setups only clear zero.** h2_bull (+0.036 IS, +0.035 OOS) is the
   most consistent; failed_bo_long and wedge_bottom did better in-sample than out of
   sample. None reaches +0.05R or a profit factor of 1.1 out of sample.
4. **Smaller targets make it worse.** At 1.0R every setup is negative in both periods.
5. **Costs matter.** 0.1% of the price is 0.03-0.04R per trade because the average
   stop is 3-5% away. Before costs the four positive long setups make +0.05 to +0.08R
   (whole history, 2R):

| setup | net avg_r | cost in R | gross avg_r |
|---|---|---|---|
| failed_bo_long | 0.042 | 0.029 | 0.071 |
| h2_bull | 0.036 | 0.040 | 0.076 |
| db_bull_flag | 0.020 | 0.035 | 0.055 |
| wedge_bottom | 0.019 | 0.030 | 0.049 |
| ma_gap_bull | -0.044 | 0.040 | -0.004 |
| h1_strong | -0.082 | 0.041 | -0.041 |
| failed_bo_short | -0.110 | 0.032 | -0.078 |
| l1_strong | -0.119 | 0.040 | -0.078 |
| l2_bear | -0.120 | 0.043 | -0.078 |
| dt_bear_flag | -0.136 | 0.038 | -0.098 |
| wedge_top | -0.153 | 0.032 | -0.121 |
| ma_gap_bear | -0.291 | 0.034 | -0.256 |

## Caveats

- **Survivorship bias:** today's Nifty 500 members are tested back to 2017. Stocks that
  dropped out of the index are missing, which flatters long setups. True results are
  probably worse than shown.
- Overlapping trades on the same stock or day are not independent, so the trade counts
  overstate how certain these averages are.
- No position limits: results are per signal, not a portfolio.
- History is adjusted with Yahoo's factors at download time; dividends under 2% paid
  after a file was stored are not re-adjusted (see the DailyStore notes).

## What this means for the scanner

- `Settings.disabled_setups` (default in `pa_scanner/config.py`) lists all 12 setups.
  `scan` logs a warning and returns no candidates.
- `backtest` and `chart` still test every setup and mark disabled ones, so research can continue.
- To scan anyway, put `disabled_setups = []` (or a shorter list) in `config.toml`.
- Ideas worth testing, each judged by the same IS/OOS rule before switching anything on:
  long-only above a rising 200-day average, a market filter on the Nifty 50 trend,
  tighter wedge rules, or entering on the close instead of a stop.
