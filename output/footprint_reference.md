# Early accumulation: reference check, 2026-09-01 to 2026-12-09

Each day the module is run on the bars up to that day only (no later bar is seen).

## AZAD

724 bars from 2023-12-28 to 2026-12-08 (66 sessions in the window). Day-by-day vs one run on all bars: 0 days differ (0 = causal).

| footprint | first true in window | days true |
|---|---|---|
| base | 2026-09-03 | 60 |
| range_contraction | never | 0 |
| volume_dryup | 2026-09-03 | 16 |
| higher_lows | 2026-09-01 (already on day 1) | 23 |
| updown_volume | 2026-09-10 | 12 |
| obv_divergence | 2026-10-13 | 1 |
| cmf_positive | 2026-09-01 (already on day 1) | 6 |
| absorption | 2026-11-23 | 11 |
| spring | 2026-10-26 | 27 |
| pocket_pivot | 2026-09-07 | 5 |
| rs_leading | 2026-09-07 | 3 |
| band_turn | 2026-09-18 | 11 |
| choch_up | 2026-09-29 | 11 |
| in_discount_ob | never | 0 |
| tight_near_high | never | 0 |
| pattern_a | 2026-09-03 | 7 |
| pattern_b | 2026-12-02 | 5 |

| stage | first date | pattern | ACCUM | pivot | entry | stop | T1 | T2 | T3 | note |
|---|---|---|---|---|---|---|---|---|---|---|
| WATCH | 2026-09-03 | A | 3 | 2,986.60 | 2,986.70 | 2,720.95 | 3,252.45 | 3,518.20 | 3,522.80 | stop 8.9% below the entry (max 8%) |
| TRIGGER | 2026-09-07 | A | 3 | 2,986.60 | 2,898.05 | 2,720.95 | 3,075.15 | 3,252.25 | 3,522.80 |  |
| BROKE OUT | never | | | | | | | | | |

Stages day by day: 03 Sep WATCH, 04 Sep WATCH, 07 Sep TRIGGER, 08 Sep WATCH, 09 Sep WATCH, 10 Sep WATCH, 11 Sep TRIGGER, 18 Sep TRIGGER, 26 Oct WATCH, 02 Dec TRIGGER, 03 Dec WATCH, 04 Dec TRIGGER, 07 Dec WATCH, 08 Dec WATCH

### Against the expected dates

Expected: absorption around 19 Nov, TRIGGER in early December.
- Absorption: the heavy bar is 18 Nov (8.4x the 50-day volume, low 2,286), but it closed in the lower half of its range. A lower-half close only counts once the next 3 closes hold above its low (19, 20 and 23 Nov), so absorption is known on 23 Nov and points back to 18 Nov. 19 Nov itself (1.7x volume) is below the 2.5x needed. The two-day difference is the rule waiting for proof, which is by design: on 19 Nov nobody could know the low would hold.
- TRIGGER: 2 Dec (pattern B, pullback reclaim, on the day the EMA band turned from purple to green), again 4 Dec (pocket pivot). The date matches the expected early December, but neither gets a card: on 2 Dec the stop, 2,285.95 under the spring low of 18 Nov (the 8.4x-volume shakeout below the base low 2,353.30), is 11.6% below the entry of 2,586.05 (max 8%), and on 4 Dec there is no stop at all (no higher swing low in the last 60 bars after the fall from 3,128, and the spring was more than 10 bars old). On 8 Dec AZAD is a WATCH (alert above 2,664.05) with the same problem. `pa` lists it under "No card for".
- The 26 Oct WATCH is pattern A on the old September base (high 3,127.90); its stop would be 22.8% away, so no card either.
- Pattern A was off in November: the base was there, but only 1 of pattern A's 8 footprints (spring). Absorption is not one of the 8, so the November story runs through pattern B.
- Not expected: the module also flagged AZAD in early September (pattern A after the summer rise; WATCH 3 Sep, TRIGGER 7 Sep at 2,898.05). The 3 Sep WATCH got no card (stop 8.9% away), and the 7 Sep TRIGGER never filled (the next high was 2,885.80). The stock then fell from 3,128 (30 Sep) to 2,254 (25 Nov). A false start like this is the normal case, not the exception (see the validation).

## NSE.BO

49 bars from 2026-09-24 to 2026-12-07 (49 sessions in the window). Day-by-day vs one run on all bars: 0 days differ (0 = causal).

Only 49 bars: every 50-bar measure (ATR 50, 50-day volume, OBV / RS / close 50-day highs) needs 50 bars before it exists, so those footprints cannot be true before bar 50.

| footprint | first true in window | days true |
|---|---|---|
| base | never | 0 |
| range_contraction | never | 0 |
| volume_dryup | never | 0 |
| higher_lows | never | 0 |
| updown_volume | 2026-11-04 | 1 |
| obv_divergence | never | 0 |
| cmf_positive | 2026-11-03 | 22 |
| absorption | never | 0 |
| spring | never | 0 |
| pocket_pivot | 2026-10-26 | 10 |
| rs_leading | never | 0 |
| band_turn | 2026-10-29 | 8 |
| choch_up | never | 0 |
| in_discount_ob | never | 0 |
| tight_near_high | 2026-11-03 | 2 |
| pattern_a | never | 0 |
| pattern_b | never | 0 |

| stage | first date | pattern | ACCUM | pivot | entry | stop | T1 | T2 | T3 | note |
|---|---|---|---|---|---|---|---|---|---|---|
| WATCH | never | | | | | | | | | |
| TRIGGER | never | | | | | | | | | |
| BROKE OUT | never | | | | | | | | | |

Stages day by day: none

### Against the expected dates

Expected: WATCH in October, TRIGGER around 26-28 Oct.
- The module shows no stage at all, because the stock has no history: the first bar is 24 Sep 2026 (its listing), and Yahoo has 49 bars to 7 Dec (no 8 Dec bar yet; the NSE fill is for .NS symbols only).
- Pattern A needs a base with at least 20 bars before it and a 15% move into it. The earliest base would end about 13 Nov, and the fall from the listing high of 1,878 to about 1,700 is only 9.5%. Pattern B needs a 60-bar uptrend before the high. Neither can exist in the first weeks after a listing. That is a limit of the definitions (a post-listing base is a different setup), not a threshold to tune.
- The footprints did see what the eye sees: a pocket pivot from 26 Oct (after the 1,652 shakeout low), the EMA band turn on 29 Oct, money flow positive from 3 Nov, and a tight range near the high on 3 Nov. The 26 Oct shakeout is not a spring because there was no base low, recent equal lows or 50-bar SMC swing low for it to undercut.

