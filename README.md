# Price Action Scanner: NSE, daily bars, Al Brooks setups

Scans NSE stocks every evening for Al Brooks style price action setups on
daily bars, ranks them by how each setup has actually performed (on that
stock and across the universe) in a conservative backtest, and writes a CSV
plus an HTML report with a chart per candidate.

This is a research tool, not investment advice.

**Status (2026-12-05): no setup passed the walk-forward check**
(`output/validation.md`), so all 12 are disabled by default and `scan` returns
no candidates. `backtest` and `chart` still test every setup. Put
`disabled_setups = []` in `config.toml` to scan them anyway, and re-check with
`python -m pa_scanner.validate` after changing any rule.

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

    python -m pa_scanner                                  # scan with config.toml settings
    python -m pa_scanner scan --universe nifty50 --open   # scan, open the HTML report
    python -m pa_scanner scan --capital 1000000 --lookback 3 --target-r 1.5
    python -m pa_scanner backtest --universe nifty500     # all-history stats per setup
    python -m pa_scanner chart RELIANCE --open            # every past signal on one chart

Options shared by all commands:

- `--provider yahoo` (default) updates the history from Yahoo first;
  `nse` also fills the latest session from the official NSE bhavcopy when
  Yahoo is late; `offline` uses what is stored.
- `--target-r` profit target in multiples of risk (default 2).
- `--config` another `config.toml`; `--out` another output folder.

`scan` options: `--universe`, `--lookback N` (signals from the last N bars),
`--capital` and `--risk-pct` (adds a share quantity risking that % per
trade), `--top`, `--open`.

Output goes to `output/<date>/`: `candidates.csv`, `trades.csv`,
`setup_stats.csv` and `report.html` (one self-contained file).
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
    disabled_setups = []    # scan these setups anyway (see below)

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

## How the backtest fills trades

Daily bars hide the order of events inside a day, so every doubt goes
against the trade: a gap past the entry fills at the open, a gap past the
stop exits at the open, a bar touching both stop and target counts as a
stop, the entry bar only counts the target if it closed beyond it, and
0.1% is charged per round trip. See `pa_scanner/engine/backtest.py`.

## Layout

- `pa_scanner/data/`: Yahoo and NSE downloads, local history store, NSE calendar, universes
- `pa_scanner/engine/`: bar features, setups, backtest
- `pa_scanner/scanner.py`: daily scan and ranking
- `pa_scanner/report.py`: CSV and HTML output
- `pa_scanner/cli.py`: the commands above
