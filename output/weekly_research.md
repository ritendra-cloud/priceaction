# Can long-only daily patterns make 5% a week?

Run on 2026-12-23. Two researchers with opposite briefs (one to build a method, one to break it) worked apart, then attacked
each other's case. TRAIN 2018-2021, TEST 2022-2024. The period from 2025 on was opened once, at the end, for rules that were
locked and pass marks that were written down before.

## Answer

- **No.** Nothing tested makes 5% a week on an account. With five equal positions, a +5% target and costs, a week in which
  all five win makes about 4.5%. 5% a week would be about 11 times the money in a year.
- **Today's Focus has no measurable edge.** Rebuilt on 2018-2024 (6,826 picks): T1 reached by 37.6% of filled trades, by 36.9% for
  similar random stocks on the same day; both lose about 0.6% a trade after costs. T1 is about 3% away, never above 5%.
- **One family picks better stocks than chance:** sharp dips. The rule below is the best of three versions, so its figures probably
  flatter it. It held up from 2025 on, but there an account of five positions only broke even.
- **The at most 5 orders a day that `pa dips` shows made far less than all signals: +0.2% a trade from 2025 on** (table below).

## The dip rule

Pool: 252+ bars, close >= 50 rupees, 60-bar median turnover >= 5 crore. 6-month return in the top 20%, close above the 200-day
average, RSI(2) below 5. Buy limit at close - 0.5 ATR(14), next session only. Sell at +5%, stop 3 ATR below, else the 5th close.
Costs 0.5% a round trip. "Similar stocks": same order, same day, same volatility tenth.

| | filled trades | net a trade | similar stocks | edge | t | reached +5% |
|---|---|---|---|---|---|---|
| TRAIN 2018-21 | 1,125 | +1.26% | +0.21% | +1.05 | 4.5 | 59% |
| TEST 2022-24 | 1,699 | +1.40% | +0.80% | +0.60 | 6.2 | 57% |
| 2025-26 (opened once) | 1,331 | +0.99% | +0.27% | +0.72 | 3.8 | 51% |

Account of five positions from 2025 on, candidates in random order (average of 20 runs): **+0.01% a week** (2025 -17%, 2026
+18%), worst fall about 29%. Strongest first: +0.04% a week. At 1% costs: -0.31% a week. Random stocks: -0.42% a week.

Why a good average trade makes a flat account: dips come in clusters when the market sells off. Five slots catch only a few of
them, and the rest of the time there is little to buy. One vote per day the average trade is +0.62%, not +0.99%.

By the marks set beforehand the stock selection passes. The account (the wider "any dip" mix: -0.15% a week) fails.

## What the program shows

After a review the list leaves out stocks in free fall (locked at the lower limit, or a one-day fall of 10%+ in the last 3 days) and stocks
already held, and counts an order on a locked day as filled (no way out while it is locked). Measured with the program's own code:

| | all signals: net a trade | the 5 shown: filled | net a trade | similar stocks | edge, t | reached +5% |
|---|---|---|---|---|---|---|
| 2018-21 | +1.09% | 576 | +0.62% | -0.52% | +1.13, 3.3 | 51% |
| 2022-24 | +1.28% | 679 | +0.83% | +0.22% | +0.63, 3.9 | 51% |
| 2025-26 | +0.96% | 547 | **+0.18%** | -0.32% | +0.49, 1.7 | 44% |

The gap: much of the average comes from crowded sell-off days, on which only 5 orders are shown. Strongest first was as good as any of 13
other orders in 2018-2024.

## Should the trend or the volume be right first?

The user's objection: every stock on the list is falling through its averages. True: about 9 in 10 signals closed below the 20-day EMA, almost
half below the whole 20-60 band. Tested, chosen on 2018-21, checked on 2022-24:

- **19 trend filters: none passed.** The best, close above the 60-day EMA: edge +0.65 above the rejected signals on TRAIN (t 2.4), +0.12 on TEST
  (t 0.4). Its smaller falls came mostly from the crash of 2020 and from trading less.
- **4 ways to wait for a bounce: all lost money** after costs in both periods.
- **11 volume filters: none passed.** Quiet falls (3 days at or below the average volume, about 85% of the signals): kept minus dropped +0.96
  (t 0.9) on TRAIN, -0.26 (t -2.0) on TEST. Heavy-volume falls: -1.34 (t -1.2), then -0.03 (t 0.6), on 71 trades each. More volume on up days than on
  down days: +0.20 (t 0.2), -0.04 (t 0.3). A recent strong up day on 2x volume: +0.19 (t 0.6), +0.31 (t 0.8).

## What did not work (TEST, against similar stocks, after costs)

Base breakouts with volume, 52-week highs, gap and hold, strong closes, hammers, bullish engulfing, pocket pivots, high tight flags,
three tight closes, NR7 and inside bars: all lose money after costs. NR7, inside bars and pullbacks to the 10 / 20-day average with a buy
stop beat similar stocks a little, by less than the costs. Tight stops made the average worse. No market filter (Nifty averages,
breadth) helped clearly at one week in both periods.

Other nominees from 2025 on: volatile-stock dips +0.64% a trade (edge +0.49, t 4.8), sector dips +0.09%, moving-average gap -0.35%, the
20 strongest stocks held 20 days -0.02%.

## Limits

- Delisted companies are missing, which flatters every line and dip-buying most.
- Limit orders are assumed to fill when the low is 0.1% below them. Real costs decide whether anything is left.
- About 390 rule and exit combinations were looked at on 2018-2021 and about 45 stress tests after. 2025-26 has now been used and cannot
  serve as an unseen test again: only new paper trades can (`pa dips`).
