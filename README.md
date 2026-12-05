# Price Action Scanner: NSE, daily bars, Al Brooks setups

Scans NSE stocks every evening for Al Brooks style price action setups on
daily bars, ranks them by how each setup has actually performed (on that
stock and across the universe) in a conservative backtest, and prints
everything needed to place the orders in the terminal: entry, stop loss and
three targets per stock. CSV and HTML files are optional.

This is a research tool, not investment advice.

**Status (2026-12-05): no setup passed the walk-forward check**
(`output/validation.md`). The list of disabled setups is read from
`output/validation.json` (written by `python -m pa_scanner.validate`), so all
12 are disabled by default and `scan` hides them. `backtest` and `chart`
still test every setup. Put `disabled_setups = []` in `config.toml` to
override the validation, and re-check with `python -m pa_scanner.validate`
after changing any rule.

## Install

Python 3.11 or newer.

    git clone https://github.com/ritendra-cloud/priceaction.git
    cd priceaction
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m pytest          # offline tests, about 3 seconds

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

- `--provider yahoo` (default) updates the history from Yahoo first;
  `nse` also fills the latest session from the official NSE bhavcopy when
  Yahoo is late; `offline` uses what is stored.
- `--target-r` profit target in multiples of risk (default 2).
- `--config` another `config.toml`; `--out` another output folder.

`scan` options: `--universe`, `--lookback N` (signals from the last N bars),
`--capital`, `--risk-pct` (default 1) and `--max-position-pct` (default 20):
QTY = min(capital × risk% / risk per share, capital × max-position% / entry),
shown as "(capped)" when the second is smaller. `--min-edge` (default 0.05),
`--all` (also weak and disabled setups), `--min-price` (default 50),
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
    Downloading  [####################]  2,612/2,612  100%  ok 48  cached 2,560  failed 4  3.1/s  done in 17s
    Failed: 4 symbols (full list: output/failed_2026-12-04.txt)
    [3/4] Scanning setups
    [4/4] Backtest stats

- A symbol is "cached" (not downloaded again; `--refresh` overrides) only
  if its file ends on the latest completed session AND starts no later than
  max(history_start, NSE listing date), each plus 5 sessions. A file that
  starts too late is re-downloaded from history_start once ("backfilled");
  if Yahoo has nothing earlier, `full_history_from` in
  `data_store_meta.json` stops it being tried again.
- Symbols Yahoo had no data for are not asked again for 24 hours
  ("skipped"); failed and skipped symbols with reasons go to
  `output/failed_<date>.txt`.
- On a terminal each bar redraws one line (at most 10 times a second, with
  an ETA after 3 seconds). Piped, or with `--quiet`, each phase prints one
  summary line.
- Ctrl+C stops cleanly: every chunk downloaded so far is already saved.
- The header shows the provider (`OFFLINE: ...` with `--provider offline`),
  where the stored data came from (`Data source: yahoo 2,540, nse_eod 20,
  legacy 52`, from `data/research_history/data_store_meta.json`; files saved
  before that record existed count as legacy) and a yellow warning when more
  than 5% of the stored symbols end before the latest session.

### What `scan` prints

A header (data date, universe, stocks scanned, setups found, disabled
setups, filter), then a green **BULLISH (buy stop)** and a red **BEARISH
(sell stop)** table:

    #  STOCK  SETUP  CONFLUENCE  CLOSE  ENTRY  STOP LOSS  T1  T2  T3 (basis)  RISK%  N  WIN%  EDGE  [QTY]

- One row per stock and side. When several setups fire together, SETUP
  joins their names with " + ", CONFLUENCE counts them, and the prices come
  from the setup with the best EDGE.
- Sorted by EDGE (as shown, 2 decimals), then CONFLUENCE, then lower RISK%.
- Shown only if EDGE >= `--min-edge` and the setup is enabled; a "Hidden:"
  line under each table counts the rest (`--all` shows them, disabled
  setups marked `[off]`).

With `--details`, one sentence per stock follows each table, e.g.

    RELIANCE  BULLISH  High 2 buy: buy above 2,915.05, stop loss 2,860.95, T1 2,969.15,
    T2 3,023.25, T3 3,120.00 (MM leg). Valid for the next session only.

- T1 = entry ± 1R, T2 = entry ± 2R (R = entry − stop loss).
- T3: trend pullbacks use a measured move ("MM leg": the last leg's
  size added to the pullback extreme); wedges use the start of the wedge and
  failed breakouts the other side of the range (the extreme of the 20 bars
  before the signal). If that is not beyond T2, T3 = 3R. See
  `pa_scanner/engine/targets.py`.
- N, WIN% and EDGE (average R after costs) are the stock's own backtest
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
    disabled_setups = []    # omit to use output/validation.json; [] = disable nothing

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
lists NSE holidays 2017-2026; `calendar_vs_index()` shows where the list and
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
- `pa_scanner/engine/`: bar features, setups, targets, backtest
- `pa_scanner/scanner.py`: daily scan and ranking
- `pa_scanner/terminal.py`: the terminal output
- `pa_scanner/progress.py`: progress bars and phase lines (stderr)
- `pa_scanner/report.py`: optional CSV and HTML output
- `pa_scanner/cli.py`: the commands above
