# Price Action Scanner: NSE, daily bars, Al Brooks setups

A small scanner for NSE equities on daily bars, looking for Al Brooks style
price action setups.

## Layout

- `pa_scanner/data/`: market data
  - `yahoo.py`: `YahooDownloader`, daily OHLCV from Yahoo Finance (auto-adjusted, from 2017-01-01)
  - `history.py`: resumable bulk download into `data/research_history/`
  - `nse_eod.py`: official NSE end-of-day bhavcopy (raw prices, one file per session)
  - `universe.py`: NIFTY 500, NSE EQUITY_L, top 1000, NIFTY IT and curated symbol lists
  - `symbols.py`, `calendar.py`: symbol normalisation and the NSE trading calendar
- `universe/`: symbol list CSVs
- `data/`: downloaded market data (not in git)
- `tests/`: offline tests

## Setup

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m pytest

The data code was kept from the earlier AI Chart Scanner project.
