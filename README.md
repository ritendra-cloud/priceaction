# Price Action Scanner: NSE, daily bars, Al Brooks setups

Scans NSE stocks every evening for Al Brooks style price action setups on
daily bars and prints a WATCHLIST in the terminal: entry, stop loss, three
targets and the Brooks context filters each setup passes. You judge them;
every signal is recorded in a paper journal and tracked forward next to
random entries. CSV and HTML files are optional.

This is a research tool, not investment advice.

**Status (2026-12-05): no setup has a proven edge.** None passed the
walk-forward check (`output/validation.md`), and none survived the
context-filter research (`output/edge_research.md`). `output/validation.json`
still lists all 12 as disabled, but `scan` is now a watchlist: it shows every
setup under the header "WATCHLIST: setups are not proven to have an edge. Use
your own judgment." A `disabled_setups` list you write in `config.toml` still
hides those setups.

## Daily use: one command

    scripts/pa            # or double-click daily.command in Finder, or `pa` inside the venv

updates the data and the journal, then prints a SHORTLIST: a 2-line header,
TODAY'S FOCUS, and one compact table per module (`pa_scanner/tables.py`):

- TODAY'S FOCUS: at most 5 buy rows to check first (below)
0. MY CURATED STOCKS: your own list, every stock with anything today (below)
1. PRICE ACTION + SMC SETUPS: Brooks setups and smc_ob, by TOTAL
2. EARLY ACCUMULATION: TRIGGER rows, by ACCUM (WATCH rows hidden, see below)
3. BAND + CLOUD PULLBACKS: by TREND
4. DISCOUNT ZONES, TURNING UP: deepest first
5. JOURNAL: 2 lines

Sections 1-3 have one line per stock: `# STOCK CLOSE ENTRY TO ENT SL SL% T1 T2
T3 SCORE REASON FLAGS ALSO`, at most 140 characters wide. Prices from 1,000
are shown without decimals and those below 1,000 with 2; the CSVs keep every
digit.
- **CLOSE** is the last close.
- **TO ENT** is the % from the close up to the entry. A negative value means
  the close is already above the buy stop, and the row is flagged "above entry".
- **ENTRY** is the buy-stop price. A WATCH row shows its alert level with a
  trailing `a`, and its REASON starts with `watch:`. A provisional level
  (below) has a trailing `p`.
- **SCORE** depends on the section:
  - section 1: TOTAL/30;
  - section 2: T8 / W6, the stage letter plus ACCUM;
  - section 3: TREND/20, display only. It is band EMAs up (0-5), plus the
    cloud (above 5, inside 2, below 0), plus the MTF EMAs up scaled to 0-10.
- **REASON** (max 26 characters) and **FLAGS** (max 22: wide SL, SL=20d low,
  premium, bear OB<T1/T2, below/in cloud, few trades, gap>3%, above entry) are
  short tags, cut whole from the end.
- **ALSO** lists the other sections the stock is in.

Section 4 has `# STOCK CLOSE POS% RANGE TO BOTTOM TO EQ STRUCTURE BULL OB ALSO
ENTRY SL SL% T1 T2 T3`. The last six columns are provisional levels, so ENTRY
has a trailing `p`.

### Level check (every row with levels)

`pa_scanner/levels.py` checks every row before it is shown or logged, with the
thresholds in `config.toml [levels]`. For a buy (shorts mirror it):
- **levels out of order**: needs SL < entry < T1 < T2 <= T3, all above 0;
- **close below SL**: the setup is already dead;
- **ran past entry**: the close is above the buy stop by more than 1R (within
  1R the row stays, flagged "above entry");
- **SL too wide**: SL% above `max_sl_pct` (12). Between `wide_sl_pct` (8) and
  12 the row stays, flagged "wide SL";
- **entry too far**: TO ENT above `max_to_entry_pct` (10%).

T3 further than `max_t3_r` (5R) from the entry is capped there and flagged "T3
capped"; that is not a reject. A failing row is hidden from every table, and
the section ends with one dim line, e.g. `hidden 23 invalid rows (close below
SL 17, SL too wide 4, entry too far 2) - pa stock SYMBOL for detail`.
`pa stock SYMBOL` still shows the card, with a `Not in pa: <reason>` line. A
provisional row (section 0 ZONE / EVENT, section 4) that fails keeps its row,
with empty levels and FLAGS "no valid levels". Failing rows are not logged in
the journal.

The rows with close below SL all came from early accumulation. Its stop was
the latest higher swing low below the *entry*, even after a later bar had
traded below that low. KIRLOSENG, for example, had a stop of 1,690 under the
1 Dec low, but the low on 16 Dec was 1,550 and the close 1,678.
`engine/footprints.stop_for` now uses only a swing or spring low that no later
bar has undercut.

Section 2 hides WATCH rows (they failed validation) and ends with `+ 91 WATCH
rows hidden (config: early.show_watch = true)`. Section 0 still shows your own
stocks' WATCH rows (`[curated] show_watch = false` hides them), if they pass
the check.

One row per stock: a stock in both sections 1 and 2 is shown once, in the
section whose SL% is smaller; its ALSO names the other. Curated stocks are
shown only in section 0, which has its own ALSO column, and not again in
sections 1-4.

Rows whose stop breaks their setup's own rule but pass the check are SHOWN,
flagged and sorted last:
- a band + cloud or early accumulation stop more than 8% away is flagged "wide SL";
- an early accumulation row with no swing low gets the 20-day low as its stop,
  flagged "SL=20d low".

The journal records these rows with `rule_ok = false` and reports them apart.
Research results don't change.

### TODAY'S FOCUS

Right under the header, `pa_scanner/focus.py` picks at most `[focus] max_rows`
(5) buy rows that are actionable at the next session:
- shown in sections 0-3, so they passed the level check;
- not WATCH, not ZONE, and not a provisional row without levels;
- TO ENT from 0% to `max_to_entry_pct` (1.5%);
- SL% at most `max_sl_pct` (5%), with no "wide SL" flag, inside the setup's rule.

Rank: curated +2, a BUY from another watch list +1 (its `points`; WHY starts
`video pick`), and +1 for each other module in ALSO; ties go to the module
score (setup TOTAL/30, band TREND/20, early ACCUM/10; provisional lowest),
then the smaller SL%. Columns: `# STOCK CLOSE ENTRY TO ENT SL SL% T1 T2 T3
WHY`. WHY is at most 30 characters, e.g. `curated, H2 pullback, ACCUM 7`. With
none: `No clean setups today.` A stock whose call is WAIT in any watch list never
goes in. Set `[focus] only = true` to print only the
header line, this block and the journal line.

The text is saved to `output/daily_<date>.txt`, and every row of every section
to `output/<date>/1_setups.csv` ... `4_zones.csv` (overwritten daily). Late
breakouts go to `2_early_broke_out.csv`.

A second run reuses the results (about 10 seconds) only when all of these are
unchanged: the data date, every scan setting (config.toml + flags), the
universe list and the code. Row limits only re-render. `pa --fresh` forces a
rescan.

    pa stock JKCEMENT                   # every detail: the full card of each module that fires,
                                        # zone, order blocks, trend, cloud, MTF grid, footprints
    pa take JKCEMENT "clean pullback"   # record that you took the trade (pa skip: you passed)
    pa journal                          # did the picks beat random stocks? then the detail
    pa dips                             # limit orders for sharp dips (paper test, not for real money)
    pa strength                         # the 25 strongest stocks, and a paper test of holding them
    pa curated                          # your curated list and each stock's data
    pa curated add TITAN consumer_jewellery quality_growth   # [theme] [style]; pa curated remove TITAN
    pa list                             # every watch list: file, show, stocks, resolved, not found
    pa list "Video picks" add KMEW BUY  # [call]; pa list "Video picks" remove KMEW
    pa help                             # cheat sheet

`pa scan`, `pa zones` and `pa band` (the older card and table views) still
work, but `pa help` doesn't list them.

Settings are in `config.toml`, created with comments on first run and never
overwritten; a missing section is added at the end on the next run. `[daily]`: universe, capital, risk_pct, max_position_pct, rows_setups,
rows_early, rows_band, rows_zones (table rows; 0 = every row, the default for
sections 1 and 2; 15 for 3 and 4), top_buys and
top_zones (pa scan / pa zones), show_shorts, show_falling, min_price,
min_turnover_cr, min_bars.
Every command reads its defaults from there; a flag still overrides them
(`pa scan --universe nifty500`). `pip install -e .` puts `pa` in the venv.
The early accumulation thresholds are in `[footprints]`. The other sections are
`[levels]` (the level check), `[early]` (show_watch), `[focus]` (the focus
block) and `[journal]` (expiry_bars). `[[lists]]` (watch lists, below) is never
added automatically; `config.example.toml` has every section and an example.

### My curated stocks (section 0)

Your own list, `config.toml [curated] file` (default `universe/curated.csv`;
`max_rows = 0` shows every row). The format is detected
(`pa_scanner/curated.py`): one symbol per line, with or without a header (a
second cell is a note); a CSV with a `Symbol` column (Note / Group / Tag /
Comment / Sector columns become NOTE, a `Name` column is the company name
shown by `pa curated`, a `Series` column marks SM / ST / BE names (EQ, or a
BSE group on a `.BO` row, is no hint), `Theme` is a fine theme such as
`defence_electronics` and `Style` one such as `sme_high_risk`); or a TradingView watchlist export (`NSE:RELIANCE,NSE:TCS`, `###Section`
lines become the note). `RELIANCE`, `RELIANCE.NS`, `ASMTEC.BO` and
`EFFWA-SM.NS` are all accepted.

Each stock's Yahoo ticker is found once per run: `NAME.NS`, then for an SME /
BE name (a suffix, the Series column, or the latest stored NSE bhavcopy)
`NAME-SM.NS` / `NAME-BE.NS`, then `NAME.BO`; the first with at least 60 bars is
used.

Yahoo keeps almost no history for SME tickers (`NAMOEWASTE-SM.NS` answers with one
bar). So, before choosing a ticker, every curated stock in the latest NSE bhavcopy
whose NSE file has under 250 bars gets the missing days from NSE's own daily
bhavcopies (`pa_scanner/data/nse_history.py`):
- It looks back over the last 300 sessions. Each session's file is downloaded once
  (about 30 seconds for all 300) and cached in `data/nse_eod/`.
- The prices are raw, not adjusted for splits or bonuses. Only dates the stored file
  lacks are added, and nothing is added if the closes on shared days differ by more
  than 1%.
- The added days are marked as NSE patches, so Yahoo bars replace them when Yahoo has
  them, and no full Yahoo download wipes them.

Example: NAMOEWASTE went from 3 bars ("too new") to 300. The step line counts these
stocks: `..., 3 with NSE bhavcopy history`.

A stock listed on NSE recently (under 250 NSE bars) that traded on BSE
before gets its BSE bars in front of the NSE ones (the `data/bse.py` splice,
refused when the median close difference over the first 5 common days is
above 1%): it is scanned on NSE data with the longer history, flagged "BSE
history" (SPELS: 48 NSE bars + 2,366 BSE bars). One step line sums it up:
`Curated: 183 listed, 179 resolved (7 SME/BE, 9 via BSE, 5 with BSE history), 1 too new, 4 not found: ...`.
A stock not found anywhere stays listed with the reason: "no data source (new
SME listing)" for a Series SM / ST row, else "not on Yahoo (NSE or BSE)".

Curated stocks are always scanned, even outside the universe, without the
price and turnover filters (60 bars are enough; under 250 bars the setup
statistics come from the whole universe and the row is flagged "new
listing"). Fewer than 60 bars: listed as "too new". No bar for the session:
listed above the table, not dropped.

Themes: `universe/theme_groups.csv` (yours to edit; config `[curated]
theme_groups`) maps the ~130 fine themes to 15 groups with glob patterns,
first match wins (`*defence*,Defence & aerospace,Defence/aero`); a theme no
row matches is shown as it is. `pa curated` lists the stocks grouped by theme
group. Theme and Style were imported once from AI Chart Scanner's list with
`python -m pa_scanner.curated_import` (parsed with ast, not run; `--write`
saves); since then only curated.csv is read.

Section 0 has one row per curated stock with a buy setup (section 1), an
accumulation TRIGGER or WATCH (2), a band + cloud pullback (3), a discount
zone turning up (4), or a NEW event on the last bar (CHoCH / BOS up, band
turned green, cloud breakout, equal lows swept, tapped a bullish order block):
`# STOCK THEME CLOSE NOTE WHAT ENTRY TO ENT SL SL% T1 T2 T3 SCORE REASON FLAGS ALSO` (THEME: the
group's short name; FLAGS adds "SME" for Style sme_high_risk and "new listing"
for recent_listing). Above the table: `Themes active today: Defence & aerospace
7 of 26, ...` (stocks with a row of the group's listed stocks, top 6 by share).
WHAT is the
strongest signal (SETUP > TRIGGER > PULLBACK > WATCH > ZONE > EVENT); the
prices come from it (provisional for ZONE / EVENT, below). REASON lists the stock's other
signals as `+` tags (`+watch W6`, `+discount 4%`, `+CHoCH up today`). Rows are
sorted by WHAT, then score. Below the table: `Quiet today: N of M curated`
and up to 3 `Near:` lines (closest below a watch level or the cloud top).
Every listed stock, quiet ones too, goes to `output/<date>/curated.csv`;
journal rows of curated stocks get `curated = true` and their `theme_group`.

### Watch lists (`[[lists]]`, sections 0b, 0c, ...)

More hand-picked lists, each its own section right after TODAY'S FOCUS and
before section 1, in config order (`pa_scanner/lists.py`; example in
`config.example.toml`). Adding a list needs no flag:

    [[lists]]
    name = "Video picks"
    file = "universe/video_picks.csv"
    show = "all"                # "firing" (the default): only stocks with a signal
    about = "host's calls, not checked"

`[curated]` stays the first list ("My curated stocks", show "firing") unless an
entry names its file; then that entry's place wins. Optional keys: `max_rows`,
`show_watch`, `about` (header text), `tag` (WHY prefix in TODAY'S FOCUS,
default the name in the singular) and `points` (focus rank bonus: 2 curated, 1
otherwise).

Every list works like the curated one: same file formats, ticker resolver,
NSE bhavcopy and BSE history, relaxed filters (60 bars) and themes. A list file
may also have `Call` (BUY / WAIT / ..., shown as CALL, 5 characters) and `When`
columns; When and Note show only in `pa stock SYMBOL`. On top of that, each run:
- looks up a row's `Name` in NSE EQUITY_L, NSE SME_EQUITY_L (cached in
  `data/nse_sme_list.csv`, refreshed weekly) and the BSE bhavcopy, in that order.
  A symbol with no data is replaced by the one listed under that name (only
  with exactly one match; otherwise "not found", never a guess) and the
  confirmed symbol is written back to the file, with "symbol was X" added to its
  Note so every later step line still names the correction and the company. A
  symbol that has data gets its name checked: "confirmed" or "mismatch: listed
  as X" (reported, not acted on);
- splices a former listing in front when the history starts later than the NSE
  listing date (or, for a row with `old symbol X` in its note or a `Former`
  column, later than history_start): the old symbol on NSE and BSE, then
  `NAME-SM.NS`, then `NAME.BO`. The join must match (BSE rule, or the last old bar
  at most 10 days before the first new one and within 10%); FLAGS shows
  "AMIORG.NS history" or "BSE history";
- flags a price break (see Corporate actions) in the last 250 bars:
  "demerger break 12 Jan" when the note or When mentions a demerger, else
  "price break 12 Jan". Only the bars after it are used.

One step line per list: `Video picks: 10 listed, 10 resolved (YASHHV -> YASHHV.BO
= Yash Highvoltage Limited (BSE SME), confirmed; PRICOL -> PRICOLLTD = Pricol
Limited (NSE), confirmed; 10 names confirmed; KMEW +854 BSE bars before 6 Dec
2024, NSE bars from then on), not found: none`.

A `show = "all"` list prints every stock every day, with levels: `# STOCK CALL
CLOSE WHAT PLAN ENTRY TO ENT SL SL% T1 T2 T3 REASON FLAGS ALSO`. The levels, in
this order:
- a real signal (SETUP / TRIGGER / WATCH / PULLBACK): its levels, as in section 0;
- a ZONE or EVENT: its provisional levels (below);
- otherwise a WATCH PLAN (`pa_scanner/watch_plan.py`; not a setup): WHAT `-`,
  REASON the state ("above OB, no setup", "in discount, no turn yet", "below
  20 EMA", "downtrend"), the entry with a "p", FLAGS "plan". Long side only, from
  the last completed bar, on the tick:
  - PB, pullback buy (a buy LIMIT; TO ENT negative), when the close is at or above
    the 20 EMA: entry = the highest support below the close + tick, among the
    nearest bull OB top (LuxAlgo internal or wugamlo), the 20 EMA, the
    discount-zone top (range bottom + 5%) and the pivot high of the last
    structure break up (old resistance, now support); SL = what is under it -
    tick: the OB bottom, 20 EMA - 1 ATR(14), the range low, or the highest pivot
    low below the broken high;
  - BRK, breakout buy (a buy STOP), when the close is below the 20 EMA: entry =
    max(highest high of the last 5 bars, 20 EMA) + tick; SL = the lowest low of
    the last 10 bars - tick;
  - T1 = 1R, T2 = 2R, T3 = the nearest swing high, internal high or range high
    above T2, else 3R; at most 5R ("T3 capped").

PLAN: SET, TRG, WCH, PB- (band pullback), ZON, EVT, or PB / BRK for a plan.
Levels that fail the level check keep their numbers, with the reason first in
FLAGS ("SL wide 14%", "entry far +12%"); such a row never goes into TODAY'S
FOCUS and is not journalled. Only a stock with no data (not found, too new, no
bar) has blank levels: REASON "no data (...)". Rows within +/-2% of the entry
come first (closest first), then the rest by distance. A WAIT row is dim.
`pa stock SYMBOL` shows the plan and how each level was derived ("entry
1,702.40 = bull OB top 1,702.35 (wugamlo) + tick").

A `show = "all"` list shows every stock, also one shown elsewhere: its ALSO
says where ("0 curated", "1 setups", "4 zones"), and the curated row of a
stock it holds gets its label ("2,0b"). Between two `show = "firing"` lists a
stock appears once, in the first, with the later list's name in ALSO. Stocks
of any list are not repeated in sections 1-4 (ALSO marks only). Each list
writes `output/<date>/<list>.csv` (`curated.csv` for the curated one); a
`show = "all"` list's has every row with its plan, level check and how the
levels were derived.

### Provisional levels (ZONE and EVENT rows)

A ZONE or EVENT row has no setup of its own. To let you shortlist it like any
other row, it gets provisional levels from `pa_scanner/provisional.py`. **They
are not validated setups.** They are marked three ways:
- ENTRY has a trailing `p` (`1,235p`).
- SCORE is the PA + SMC + OB rating for that entry and SL, shown as `14p`.
- "provisional" is the first item in FLAGS.

All the levels are for the long side. They are computed from the last completed
bar and rounded to the tick: entries up, stops down.

| Row | ENTRY | SL |
|---|---|---|
| tapped bull OB | today's high + tick | OB bottom - tick |
| CHoCH / BOS up (internal) | max(break bar high, today's high) + tick | the internal pivot low the break started from - tick |
| swing CHoCH / BOS up | max(break bar high, today's high) + tick | the higher, below the close, of the latest internal swing low and the 10-bar low - tick |
| band green | today's high + tick | min(band bottom, 5-bar low) - tick |
| cloud breakout | max(breakout bar high, today's high) + tick | min(cloud top, breakout bar low) - tick |
| EQL / low swept | sweep bar high + tick | sweep low - tick |
| ZONE | 3-bar high + tick | max(range bottom, 10-bar low) - tick, the higher one that is below the entry |

Every entry is at least today's high + tick: an old bar's high (a sweep days
ago) is never the entry. The levels then go through the level check (above);
levels that fail are shown empty with FLAGS "no valid levels" (nothing else is
tried).

When a stock has several events on the bar:
- the event with the tightest SL among those that pass the check sets the levels;
- the other events go to REASON.

Targets and flags:
- T1 = 1R and T2 = 2R.
- T3 is the nearest level beyond T2 among these:
  - the range equilibrium (ZONE rows below it);
  - the nearest unmitigated bearish OB bottom above the entry;
  - the last swing high.
  If none of them is beyond T2, T3 = 3R.
- T3 beyond 5R is capped at 5R ("T3 capped").
- Flags: "wide SL" (SL% over 8) and "gap>3%" (entry more than 3% above the close).

`pa stock SYMBOL` shows how each level was derived, e.g.
`SL 2,251.40 = OB bottom 2,251.45 - tick`, and the T3 basis.

The journal logs these rows (every section 4 zone with valid levels, and every
curated EVENT with valid levels) as kind `provisional`, with setup `zone` or `event`. They are
resolved like the other rows but kept out of every other statistic. `pa
journal` reports them in their own groups (ZONE, EVENT, score >= 15).

## Ratings (PA + SMC + OB, 0-30)

Every row gets three fixed scores, each 0-10 (rules in `pa_scanner/ratings.py`):
PA (Brooks setup, confluence, context filters), SMC (LuxAlgo swing trend or a
recent internal CHoCH, discount/premium half, liquidity sweep, room to the
swing extreme) and OB (near a fresh unmitigated order block made by a break,
room to T2). The scan sorts by TOTAL and prints the tags under each row with
`--details`; `--min-total N` hides low ratings. A new entry type, "SMC OB
buy/sell" (`smc_ob_long` / `smc_ob_short`), adds stocks tapping an order block
in the right half of the range with an up (down) close, even without a Brooks
setup. The SMC and order-block features are ports of LuxAlgo "Smart Money
Concepts" (CC BY-NC-SA 4.0, non-commercial) and wugamlo "Order Block Finder"
(MPL 2.0): `pa_scanner/engine/smc.py`, `pa_scanner/engine/order_blocks.py`.

**The ratings are not proven to predict returns.** On 2022-2024 a higher
TOTAL did NOT go with better results; see `output/rating_research.md`
(`python -m pa_scanner.rating_research`). They are context for your judgment,
and the paper journal records them on every row so the forward results can
answer the question.

## Paper journal

Every scan first resolves open journal rows from the updated bars, then
appends each new signal once (key: symbol + setup + signal date) to
`output/paper_journal.csv`, plus, once a day, 5 random liquid stocks with a
long "random" signal (buy stop above the last bar, stop below it) as a
baseline. Rows that fail the level check (above) are not logged, and neither
is a repeat of a logged trade (same stock + module + side + entry: the first
one counts). Past rows are never rewritten except the outcome columns, your
decision and the audit columns. `--no-journal` skips all of it.

    python -m pa_scanner journal update                        # resolve open rows (scan does this too)
    python -m pa_scanner journal mark RELIANCE take "clean H2"  # or skip; today's rows of that stock
    python -m pa_scanner journal report                        # results by group

Outcomes use the backtest rules. The order triggers within its own expiry,
at most `[journal] expiry_bars` (5); otherwise it expires, which counts as 0R
and is never a loss. A gap fills at the open. Then whichever of stop / T1 / T2
/ T3 comes first wins (the stop wins on a bar touching both; an open beyond
the stop exits at that open). Whatever is left exits at the close 30 bars
after entry. Each row gets `r_t1`, `r_t2`, `r_t3` (the whole position aimed at
that target), `r_scaled` (1/3 out at each target, stop to breakeven after
T1) and `r_now` (the same, with what is still open marked at the last close). R = (exit - fill - 0.1% cost) / (logged entry - SL), so a gap fill costs
R instead of hiding in a bigger denominator.

The first run of this version audits the file once. The old file is kept as
`output/paper_journal_before_audit.csv`. Every row gets `invalid` (`true` when
its logged levels fail the check or it repeats an earlier trade, with the
reason in `invalid_why`), and every row is resolved again with the rules
above. No row is deleted.

Yahoo rewrites old prices after a split, bonus or dividend, while the journal
keeps the rupees of the day it was logged. Before a row is resolved, its bars
are scaled so that the signal day closes where the journal says it did
(`align` in `pa_scanner/journal.py`). Without this a 1:5 split turned an open
buy into "expired" and gave a sell a fill that never happened. A gap of -35% / +50%
(demerger, or a split Yahoo has not adjusted) ends a trade at the close before it,
once it is 5 sessions old. A real crash of that size is booked the same way, so
it looks better than it was.

`pa journal` starts with the SCORECARD (`pa_scanner/scorecard.py`): did the
picks beat the same bets on other stocks? Every filled trade counts, also the
open ones, marked at the last close (`r_now`). Each is compared with up to 40
random liquid stocks bought or sold on the same day with the same entry, SL and
target distances in ATR. EXCESS is the difference, so a rising or falling market
cancels out. Picks and random stocks are valued on the same stored bars. A verdict
needs 100 trades on 120 signal days (about half a year); until then it says too
early. It then averages EXCESS over blocks of 20 signal days, because trades of
nearby days overlap, and asks for a t that luck gives once in 370 tries.

Then one table of closed trades only, for brooks setups, smc_ob, band+cloud,
early TRIGGER, early WATCH, zones, provisional, curated, one group per other
watch list (journal column `list`, e.g. `Video picks`), one `<list> plans` group
per `show = "all"` list (watch plans that pass the level check, kind `plan`,
setup `plan_pb` / `plan_brk`: a PB fills only when the low reaches the entry, at
the open if it opens below; kept out of every other group and statistic) and the
random baseline. Do not judge a setup by that table: losers close within days and
winners take weeks, so closed trades alone look far worse than the truth. The
detail below it (your takes, your skips, each setup, each filter count) uses
every filled trade again. Early accumulation cards are journalled as kind `early` (every
TRIGGER, and a WATCH on its first day or when its base high moves) and get
their own report groups; provisional ZONE / EVENT levels are kind
`provisional`, also apart (see section 0). The scan header shows one line, e.g.
`Journal: 23 days, 412 signals, 196 filled (100 still open), avg R +0.04 (random -0.02)`.

## Sharp dips (`pa dips`)

Can long-only daily patterns make 5% a week? About 30 were tested against similar
stocks on the same days (`output/weekly_research.md`). Not one comes close on an
account. Breakouts (also on 2.5x volume), 52-week highs, gaps, hammers and rebuilt
TODAY'S FOCUS picks did no better than random stocks, or not by enough to pay the
costs. Sharp dips were the only family that held up. The best of three versions: RSI(2)
below 5 in a stock above its 200-day average with a 6-month return in the top 20%,
bought with a limit order half an ATR below the close, sold at +5% or on the 5th day.

**The charts on this list are falling.** About 9 in 10 past signals closed below their
20-day EMA, almost half below the whole 20-60 band. Of 19 trend filters, 4 ways to
wait for a bounce and 11 volume filters none made it better in both 2018-2021 and
2022-2024. The trend (`60-DAY EMA`, `FROM HIGH`) and `VOLUME` (last 3 days against the
50 before) are shown on each row instead.

It is a paper test, not for real money. All signals together made +1.0% a trade after
costs in 2025-2026, but the at most 5 a day shown here made only **+0.2%**, because the
average comes from crowded sell-off days. An account of five positions broke even.

Stocks in free fall are left out: locked at the lower limit, or down 10%+ on one of
the last 3 days. So is a stock whose earlier order is still open. `QTY` risks `risk_pct`
of `capital` at the stop, at most `max_position_pct` per position (config.toml). Filled
below the limit, sell at +5% of your own price.

`pa` prints the orders at the end and saves them to `output/dip_picks.csv` before the
next session opens; later ones do not count. They are scored on the saved prices next
to the same orders on stocks of similar volatility. The pass mark is fixed in
`pa_scanner/dips.py`: 200 filled trades on 60 days, then above 0 and above those stocks.

## Strongest stocks (`pa strength`)

`pa_scanner/momentum_research.py` tested, with rules fixed before any result was
seen, whether holding the 25 strongest of the 500 most traded stocks beats holding
all 500. On 2022-2024 it returned about 12 points a year more and narrowly passed.
On the data held back, 2025 on, it did worse than all 500 (-0.7% a year against
+2.4%): NOT CONFIRMED. Market breadth as an on/off switch for the setups also
passed 2022-2024 and then failed on 2025+. Numbers: `output/momentum_research.md`.
Nothing from this study is a signal.

`pa strength` lists those 25 stocks today and follows them forward on paper. At
each month end `pa` saves the picks to `output/strength_picks.csv` and later
compares them with every stock and the Nifty, after costs. It waits until 95% of
the stocks have the month end's bar. Picks saved up to 5 sessions late count; a
later or missed month is spent in cash by all three. No verdict before 24 months.

## Discount zones (`zones`)

    python -m pa_scanner zones --universe nifty500             # Discount + Lower half, deepest first
    python -m pa_scanner zones --zone discount-band --details  # only pos <= 5%, with a plain-English line
    python -m pa_scanner zones --zone premium --falling --csv  # mirror; also list group B; output/zones_<date>.csv

Lists stocks by where the last close sits in the LuxAlgo swing range (trailing
bottom to top, swing size 50, `--swing-size` to change): pos% <= 5 Discount,
< 47.5 Lower half, 47.5-52.5 Equilibrium, < 95 Upper half, >= 95 Premium.
Group A "turning up" = the LATEST internal structure event is bullish (CHoCH or
BOS up) and at most 20 sessions old; everything else is group B "still
falling", only counted unless `--falling`. STRUCTURE shows that event and, when
it disagrees, the swing bias ("int CHoCH up 4d | swing down"). Each row
shows distance to the range bottom and to equilibrium, the last structure event,
the nearest unmitigated bullish OB (LuxAlgo or wugamlo) and any buy setup `scan`
finds today with its rating. Same data update and filters as `scan`; writes
nothing to the paper journal. Discount is not a buy signal.

## Corporate actions (price breaks)

Yahoo back-adjusts splits and bonuses but not demergers (VEDL 30 Apr 2026:
-62.6% overnight). A close-to-open gap of -35% or worse, or +50% or more, still
in the stored bars is a "price break": every engine uses only the bars from the
latest break on, and a stock left with fewer than min_bars is skipped as
"corporate action on <date>, history too short". Breaks are recorded in
data_store_meta.json; list them with

    .venv/bin/python -m pa_scanner.data.store --price-breaks --universe all_nse

## Band + cloud breakout, pullback buy

`band_cloud_pullback_long` (short = mirror, only with `--shorts`), in
`pa_scanner/engine/band_cloud.py`:

1. **Breakout:** a close above the EMA band (EMAs 20/30/40/50/60, a port of
   BigBeluga's Multi-Timeframe Trend Analysis, MPL 2.0) and above the Ichimoku
   cloud (9/26/52, the cloud on a bar uses the spans from 26 bars earlier),
   with no such close on the 5 bars before it. The band must turn green (all
   EMAs up) within 3 bars.
2. **Pullback:** a lower low within 15 bars. A close below the lower of the
   band bottom and the cloud top cancels the setup.
3. **Entry:** buy above the first good High 1 / High 2 bull signal bar.
4. **Stop:** one tick below the pullback low. Skip the setup if the stop is
   more than 8% away (`pa` still shows it, flagged "wide SL", outside the rule).
5. **Targets:** 1R / 2R / the breakout leg as a measured move.

Tags: down trendline break (swing pivots of 5 bars), EMA set, band, cloud and
MTF. Every BUY card shows a `Trend` line: band colour, cloud position and the
EMA colours on 1D / 2D / 1W / 2W / 1M (shown, not used in rules).
The cloud has two colours:
- "now" is the cloud under today's bar, from the spans computed 26 sessions ago.
- "ahead" is the cloud computed today, drawn 26 bars ahead.

After a rally younger than ~26 sessions a stock often sits above a red cloud
with a green one ahead. TradingView's built-in plots the spans 25 bars ahead,
so its cloud under a bar is one bar later than this one.
`pa stock SYMBOL` prints the band EMAs, the cloud, the trendline points and the
5 x 5 MTF grid.

Settings: `band_ema_set = "20-60"` (or `"40-120"`, the video's doubled set)
and `band_trendline_required = false`.

**Validation:** `python -m pa_scanner.band_research` writes
`output/band_cloud_research.md`. It uses Nifty 500, TRAIN 2017-2021, TEST
2022-2024 and 8 pre-registered combinations. None passed, so the setup is a
watchlist setup like the others.

## Early accumulation footprints

`pa` section **1a. EARLY ACCUMULATION** flags stocks while they may be under
accumulation, before a breakout (`pa_scanner/engine/footprints.py`, cards in
`pa_scanner/early.py`; every rule and threshold is in the module docstring and
`config.toml [footprints]`). It is causal: a value on a day uses bars up to
that day only.

- **Footprints (14):** range contraction, volume dry-up, higher lows, up/down
  volume, OBV divergence, CMF > 0.10, absorption, spring, pocket pivot, RS
  leading, EMA band turn, CHoCH up, discount + fresh bullish OB, tight near
  the high. ACCUM = how many are true (0-10).
- **Pattern A, base accumulation:** a base after a move plus at least 3 of 8
  accumulation footprints. **Pattern B, pullback reclaim:** a 10%+ pullback in
  an uptrend to discount / an OB, absorption or a spring, then a CHoCH or band turn.
- **Stages:** WATCH (pattern holds, close not above the pivot: an alert above
  the base high, not an order), TRIGGER (pocket pivot, band turn or CHoCH
  today: buy above today's high, next session only), BROKE OUT (closed above
  the pivot on 1.5x volume: late, listed, no order).
- **Levels:** stop under the most recent higher swing low or spring low, T1
  1R, T2 2R, T3 the measured move or 3R. A stop more than 8% away, or the
  20-day-low stop used when there is no swing low, is outside the rule: the row
  is shown and flagged, but never traded in research.

**Validation:** `python -m pa_scanner.footprint_research` writes
`output/footprint_research.md` (liquid stocks of nifty500 + all_nse, TRAIN
2017-2021, TEST 2022-2024, 9 pre-registered variants, 0.1% costs).
`--reference` writes the AZAD / NSE.BO day-by-day check to
`output/footprint_reference.md`. On TEST, 4 TRIGGER variants passed the Prompt
15 rule, mostly because of 2023. All of them lost money in 2025-2026, though
less than random entries. WATCH alerts failed. Treat it as a watchlist; the
journal is the real test.

## Install

Python 3.11 or newer.

    git clone https://github.com/ritendra-cloud/priceaction.git
    cd priceaction
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m pytest          # offline tests, under a minute

The first scan downloads daily history from Yahoo Finance (from 2017) into
`data/research_history/`. That takes a few minutes for the Nifty 500;
later runs only fetch the missing days.

## Universe files (Nifty index lists)

The symbol lists live in `universe/` and are committed:

| name | file | source |
|---|---|---|
| `nifty50` | `nifty50_universe.csv` | NSE, downloaded automatically the first time |
| `nifty500` | `nifty500_universe.csv` | NSE index constituents |
| `top1000` | `top1000_universe.csv` | older list kept from the previous project |
| `nifty_it` | `nifty_it_symbols.csv` | NIFTY IT constituents |
| `all_nse` | `nse_equity_universe.csv` | NSE EQUITY_L, series EQ only |
| `curated` | `curated.csv` | hand-picked names (BSE names keep `.BO`) |
| - | `video_picks.csv` | a watch list (`[[lists]]`): a video host's calls |

To refresh them from NSE (index membership changes twice a year):

    .venv/bin/python -c "from pa_scanner.data.universe import load_universe as u; [u(n, refresh=True) for n in ('nifty50', 'nifty500', 'all_nse')]"

Or download by hand and save into `universe/`:

- Nifty 50: https://archives.nseindia.com/content/indices/ind_nifty50list.csv
  → save as `nifty50_universe.csv`, keep only a `Symbol` column with `.NS` added
- Nifty 500: https://archives.nseindia.com/content/indices/ind_nifty500list.csv
  → `nifty500_metadata.csv` as is; `nifty500_universe.csv` = its `Symbol` column with `.NS`
- All NSE equities: https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv
  → save as `nse_equity_universe.csv`

Other index lists are on https://www.niftyindices.com (Indices → Equity → the
index → "Index Constituent").

## Commands

    python -m pa_scanner                                  # scan, print to the terminal
    python -m pa_scanner scan --universe nifty500 --capital 1000000
    python -m pa_scanner scan --csv --html --open         # also write files, open the report
    python -m pa_scanner backtest --universe nifty500     # all-history stats per setup
    python -m pa_scanner chart RELIANCE --open            # every past signal on one chart

Options shared by all commands:

- `--provider yahoo` (default) updates the history from Yahoo first and
  fills the latest session from the official NSE bhavcopy where Yahoo is
  late (`nse` does the same); `offline` uses what is stored.
- `--target-r` profit target in multiples of risk (default 2).
- `--config` another `config.toml`; `--out` another output folder.

`scan` options: `--universe`, `--lookback N` (signals from the last N bars),
`--capital`, `--risk-pct` (default 1) and `--max-position-pct` (default 20):
QTY = min(capital × risk% / risk per share, capital × max-position% / entry),
shown as "(capped)" when the second is smaller. `--min-edge` (hide rows
with HIST R below it; default off), `--min-total` (hide rows with a TOTAL
rating below it; default 0), `--all` (also disabled setups),
`--no-journal`, `--min-price` (default 50),
`--min-turnover-cr` (default 5; 20-day average close × volume),
`--min-bars` (default 250, at least 60: new listings then use universe
stats), `--show-skipped` (skipped stocks by reason with the failing value,
30 per reason; full list in `output/skipped_<date>.csv`), `--details` (one sentence per
stock), `--top N` (rows per side, default 20), `--no-color` (also off when
`NO_COLOR` is set or output is piped), `-q` / `--quiet` (no live bars),
`--refresh` (download up-to-date symbols again), `-v` (debug logging),
`--csv`, `--html`, `--open`.

### Progress

`scan` reports four phases on **stderr**; the results go to **stdout**, so
`python -m pa_scanner scan > today.txt` saves only the results.

    [1/4] Checking data store ... 2,612 symbols, 2,560 already up to date for Fri 4 Dec 2026
    [2/4] Downloading 52 symbols
    Downloading  [####################]  2,612/2,612  100%  updated 48  cached 2,560  filled from NSE 41  still missing 8  3.1/s  done in 17s
    Failed: 4 symbols (full list: output/failed_2026-12-04.txt)
    [3/4] Scanning setups
    [4/4] Backtest stats

- A symbol is "cached" (not downloaded again; `--refresh` overrides) only
  if its file ends on the latest completed session AND starts no later than
  max(history_start, NSE listing date), each plus 5 sessions. A file that
  starts too late is re-downloaded from history_start once ("backfilled");
  if Yahoo has nothing earlier, `full_history_from` in
  `data_store_meta.json` stops it being tried again.
- Every symbol must end with a bar for the latest completed session
  ("updated" counts only those). Yahoo is asked with end = session + 1 day
  (yf.download's end is exclusive). Symbols whose download failed on a
  network or rate-limit error (429, "Too Many Requests") get a second pass
  one by one (waits 1, 2, 4 s, at most 3 tries). Symbols Yahoo answered
  without the bar (not published yet) and those still failing are filled
  from that day's NSE bhavcopy ("filled from NSE", source `nse_eod`; one
  file for all stocks), but only when the stored file ends on the previous
  session and NSE's previous close matches the stored close within 2%. A
  bigger difference means a corporate action: the row is not added and the
  stock is downloaded in full from Yahoo on the next run. The next Yahoo
  update replaces NSE rows with Yahoo's. Before the evening NSE has not
  posted the file: one line says so. What is left is "still missing".
  `.BO` tickers (curated BSE-only stocks; Yahoo's BSE bars lag and its
  latest row often has no close) are filled the same way from BSE's daily
  equity bhavcopy (`data/bse_eod.py`, cached in `data/bse_eod/`), matched on
  the scrip code (`544516.BO`) or the BSE symbol (`ASMTEC.BO`), with the same
  2% previous-close check; source `bse_eod`, replaced by Yahoo later. The
  step line says how many: `11 filled (9 from the BSE bhavcopy)`.
- Symbols Yahoo had no data at all for are not asked again for 24 hours
  ("skipped"); a network or rate-limit failure never causes that. Failed,
  skipped and still-missing symbols with reasons go to
  `output/failed_<date>.txt`.
- On a terminal each bar redraws one line (at most 10 times a second, with
  an ETA after 3 seconds). Piped, or with `--quiet`, each phase prints one
  summary line.
- Ctrl+C stops cleanly: every chunk downloaded so far is already saved.
- The header shows the provider (`OFFLINE: ...` with `--provider offline`),
  where the stored data came from (`Data source: yahoo 2,540, nse_eod 20,
  legacy 52`, from `data/research_history/data_store_meta.json`; files saved
  before that record existed count as legacy), the true counts ("Data for
  Tue 8 Dec: updated 2,380, filled from NSE 41, still missing 8") and every
  stock without the session's bar by name ("8 stocks have no bar for Tue 8
  Dec (suspended or not published yet): X, Y, Z ..."; yellow when more than
  5% of the stored symbols). Those stocks are skipped with that reason.

### Default output: cards

`scan` prints a 3-line header (data date, the session the orders are for,
capital and risk per trade) and one card per stock for the top 10 BUY setups
by TOTAL rating (`--top N`): entry, stop, targets with % from the entry,
quantity with cost and loss at the stop, "Why" (the setup and the strongest
rating reasons in plain English) and "Watch out" (up to two negatives).
Progress is one line updated in place, replaced by a summary line; the four
phases and failed-symbol lists appear with `--verbose`.

- `--table`: the full wide table described below instead of cards.
- `--details`: all rating tags and stats (FILTERS, N, HIST WIN%, HIST R,
  PA/SMC/OB) under each card or row.
- `--shorts`: adds SELL setups, F&O stocks only (`universe/fo_symbols.csv`,
  one `Symbol` column; NSE's list is
  https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv). Overnight
  shorts in the cash market are not possible, and short setups lost like
  random entries in the research. The SMC OB sell entry stays off unless
  `--shorts --all-setups`.

### The wide table (`--table`)

A header (data date, universe, stocks scanned, setups found, disabled
setups, filter), then a green **BULLISH (buy stop)** and a red **BEARISH
(sell stop)** table:

    #  STOCK  SETUP  CONFLUENCE  FILTERS  CLOSE  ENTRY  STOP LOSS  T1  T2  T3 (basis)  RISK%  N  HIST WIN%  HIST R  [QTY]

- One row per stock and side. When several setups fire together, SETUP
  joins their names with " + ", CONFLUENCE counts them, and the prices come
  from the setup passing the most context filters (ties: lower risk).
- FILTERS lists the context filters passed at the signal bar (context, not a
  score): F1 market always-in, F2 strong trend, F3 not barbwire, F4 good
  signal bar, F5 at the EMA (pullback setups only), F6 relative strength vs
  Nifty. The definitions are in `pa_scanner/research.py`.
- Sorted by CONFLUENCE, then filters passed, then lower RISK%.
- N, HIST WIN% and HIST R are greyed: backtest history, not a forecast.

With `--details`, one sentence per stock follows each table, e.g.

    RELIANCE  BULLISH  High 2 buy: buy above 2,915.05, stop loss 2,860.95, T1 2,969.15,
    T2 3,023.25, T3 3,120.00 (MM leg). Valid for the next session only.

- T1 = entry ± 1R, T2 = entry ± 2R (R = entry − stop loss).
- T3: trend pullbacks use a measured move ("MM leg": the last leg's
  size added to the pullback extreme); wedges use the start of the wedge and
  failed breakouts the other side of the range (the extreme of the 20 bars
  before the signal). If that is not beyond T2, T3 = 3R. See
  `pa_scanner/engine/targets.py`.
- N, HIST WIN% and HIST R (average R after costs) are the stock's own backtest
  when it has at least 10 trades of that setup (N >= 10), otherwise the
  whole universe, marked `*`.
- Prices use Indian grouping (12,34,567.89) and are rounded to the 0.05 tick.

### Files (only when asked)

`--csv` writes `output/<date>/candidates.csv`, `trades.csv` and
`setup_stats.csv`; `--html` (or `--open`) writes `output/<date>/report.html`
(one self-contained file with a chart per candidate).
`backtest` writes `output/backtest_<date>.csv`; `chart` writes
`output/chart_<SYMBOL>_<date>.html`.

## Settings (`config.toml`, optional)

    universe = "nifty500"
    target_r = 2.0          # profit target in R
    max_hold = 20           # exit at the close after this many bars
    cost_pct = 0.1          # round-trip cost, % of the entry price
    min_bars = 250          # history needed before a stock is scanned
    min_price = 50          # rupees
    min_avg_turnover_cr = 5 # 20-day average turnover, crore rupees
    disabled_setups = ["wedge_top"]   # optional: setups to hide from the watchlist
    band_ema_set = "20-60"            # band + cloud setup: "20-60" or "40-120"
    band_trendline_required = false   # band + cloud setup: only with a trendline break

## The setups

Every setup is a stop order one tick beyond the signal bar, with the
protective stop one tick beyond its other end.

- **h2_bull**: in a bull trend, buy the second push up after a two-legged pullback to near the 20 EMA.
- **l2_bear**: in a bear trend, sell the second push down after a two-legged rally to near the 20 EMA.
- **h1_strong**: right after a strong bull spike, buy the first small pullback.
- **l1_strong**: right after a strong bear spike, sell the first small bounce.
- **wedge_bottom**: buy a bull reversal bar that makes a third lower low after two falling swing lows.
- **wedge_top**: sell a bear reversal bar that makes a third higher high after two rising swing highs.
- **db_bull_flag**: in a bull trend, buy a pullback that holds the last swing low again (a double bottom).
- **dt_bear_flag**: in a bear trend, sell a rally that fails at the last swing high again (a double top).
- **failed_bo_long**: buy when a break below the 20-bar low reverses straight back up.
- **failed_bo_short**: sell when a break above the 20-bar high reverses straight back down.
- **ma_gap_bull**: buy the first touch of the 20 EMA after 20+ bars entirely above it.
- **ma_gap_bear**: sell the first touch of the 20 EMA after 20+ bars entirely below it.
- **band_cloud_pullback_long / _short**: the band + cloud breakout and pullback (section above).
  Its stop is the pullback low, not the signal bar.

## Data cleaning

Every load and save of a stored file goes through one rule
(`pa_scanner/data/store.py`, `clean_bars`):

- bars on days that are not NSE sessions are dropped. The session master is
  the stored ^NSEI history (no holiday bars, special sessions such as Budget
  Saturday 1 Feb 2025 and Diwali Muhurat included), plus 1 Jan 2018 and
  1 Jan 2019 which Yahoo's index lacks, plus the latest session if the index
  is a day behind;
- flat bars with zero volume (open = high = low = close) are dropped; other
  zero-volume bars are kept and counted.

Per-symbol counts go to `data_store_meta.json` ("clean"). To clean a store
written before this rule: `python -m pa_scanner.data.store --clean` (copies
it to `data/research_history_backup_<date>/` first). `data/calendar.py`
lists NSE holidays 2017-2027; `calendar_vs_index()` shows where the list and
^NSEI disagree.

`scan --bse-backfill` (off by default): for stocks with fewer NSE bars than
`--min-bars`, prepend their BSE (.BO) bars from before the first NSE bar, if
the first 5 overlapping closes agree within 1%. Used for signals and backtest
statistics only (price and turnover filters use NSE rows); such stocks show
as `STOCK+`.

## How the backtest fills trades

Daily bars hide the order of events inside a day, so every doubt goes
against the trade: a gap past the entry fills at the open, a gap past the
stop exits at the open, a bar touching both stop and target counts as a
stop, the entry bar only counts the target if it closed beyond it, and
0.1% is charged per round trip. See `pa_scanner/engine/backtest.py`.

## Layout

- `pa_scanner/data/`: Yahoo and NSE downloads, local history store, NSE calendar, universes
- `pa_scanner/engine/`: bar features, setups, targets, backtest, SMC, order blocks,
  EMA band (`ema_band.py`, MPL 2.0), Ichimoku, trendlines, band + cloud setup
- `pa_scanner/scanner.py`: daily scan and ranking; from 100 stocks up it uses several processes
- `pa_scanner/journal.py`, `pa_scanner/scorecard.py`: paper journal, and the comparison with random stocks
- `pa_scanner/dips.py`: sharp dips, orders and paper test
- `pa_scanner/strength.py`, `pa_scanner/momentum_research.py`: strongest stocks, forward paper test, the study
- `pa_scanner/engine/footprints.py`, `pa_scanner/early.py`: early accumulation footprints and cards
- `pa_scanner/terminal.py`: the terminal output
- `pa_scanner/progress.py`: progress bars and phase lines (stderr)
- `pa_scanner/report.py`: optional CSV and HTML output
- `pa_scanner/cli.py`: the commands above
