"""Daily history from NSE's own bhavcopies, for stocks Yahoo has (almost) no history for.

Yahoo keeps next to nothing for NSE Emerge (SME, series SM / ST) tickers: NAMOEWASTE-SM.NS
answers with one bar although the stock has traded every day since October 2025. The
official daily bhavcopy (pa_scanner/data/nse_eod.py) lists every SME stock, so the history
can be rebuilt from it, one file per session.

``bars(provider, symbols, days)`` downloads the sessions not cached yet (data/nse_eod/, one
parquet per session, the same cache the daily fill uses; once downloaded, a session is never
fetched again) and returns each symbol's daily bars, one row per session (series EQ before
BE / BZ / SM / ST when a stock is in more than one).

The bars are RAW (not adjusted for splits or bonuses): DailyStore.add_bhavcopy_history only
fills dates missing from a stored file, refuses when the closes on the dates both have
differ by more than TOLERANCE (the stored ones are adjusted differently), and a price break
inside the new history is handled as for every stock (DailyStore.load keeps the bars after
the latest break).
"""

from __future__ import annotations

import datetime as dt
import logging
from pathlib import Path

import pandas as pd

LOGGER = logging.getLogger(__name__)

SESSIONS = 300            # how far back (sessions); a stock with FULL_BARS (250) is no longer "new"
TOLERANCE = 0.01          # median close difference allowed on the dates both have
SERIES_ORDER = ("EQ", "BE", "BZ", "SM", "ST")
GIVE_UP_AFTER = 5         # consecutive failed downloads: stop (network down, NSE blocking)
COLUMNS = ["symbol", "series", "session", "open", "high", "low", "close", "volume"]


def cache_dir(provider) -> Path | None:
    """The provider's bhavcopy cache folder (None for providers without one, e.g. offline)."""
    folder = getattr(provider, "cache_dir", None)
    return Path(folder) if folder else None


def recent_sessions(store, count: int = SESSIONS) -> list[dt.date]:
    """The last ``count`` NSE sessions up to the latest completed one (the store's master
    calendar: ^NSEI dates plus the holiday calendar)."""
    from pa_scanner.data.calendar import latest_completed_session

    valid, _first = store.valid_sessions()
    end = latest_completed_session(store.clock())
    days = sorted(d.date() for d in valid if d.date() <= end)
    return days[-count:]


def cached(provider, day: dt.date) -> Path:
    return cache_dir(provider) / f"{day.isoformat()}.parquet"


def fetch(provider, days: list[dt.date], download: bool = True) -> dict:
    """Make sure each session's bhavcopy is cached; {"cached", "downloaded", "failed"}."""
    out = {"cached": 0, "downloaded": 0, "failed": 0}
    streak = 0
    for day in sorted(days, reverse=True):          # newest first: a broken connection costs the oldest
        if cached(provider, day).exists():
            out["cached"] += 1
            continue
        if not download or streak >= GIVE_UP_AFTER:
            out["failed"] += 1
            continue
        provider.load_session(day)
        if cached(provider, day).exists():
            out["downloaded"] += 1
            streak = 0
        else:
            out["failed"] += 1
            streak += 1
            LOGGER.info("NSE bhavcopy %s: %s", day, getattr(provider, "last_error", ""))
    return out


def bars(provider, symbols, days: list[dt.date], download: bool = True) -> tuple[dict[str, pd.DataFrame], dict]:
    """({symbol: bars with Open High Low Close Volume, by date}, fetch counts) from the
    bhavcopies of ``days``; symbols are NSE symbols (NAMOEWASTE, not NAMOEWASTE-SM.NS)."""
    folder = cache_dir(provider)
    if folder is None or not days:
        return {}, {"cached": 0, "downloaded": 0, "failed": 0}
    counts = fetch(provider, days, download=download)
    wanted = set(symbols)
    parts = []
    for day in days:
        path = cached(provider, day)
        if not path.exists():
            continue
        try:
            frame = pd.read_parquet(path, columns=COLUMNS)
        except Exception as exc:                  # an unreadable cache file is skipped
            LOGGER.debug("bhavcopy %s unreadable: %s", path, exc)
            continue
        parts.append(frame[frame["symbol"].isin(wanted)])
    if not parts:
        return {}, counts
    rows = pd.concat(parts, ignore_index=True)
    rows["rank"] = rows["series"].map({s: i for i, s in enumerate(SERIES_ORDER)}).fillna(len(SERIES_ORDER))
    rows = rows.sort_values(["symbol", "session", "rank"]).drop_duplicates(["symbol", "session"])
    out = {}
    for symbol, group in rows.groupby("symbol"):
        index = pd.DatetimeIndex(pd.to_datetime(group["session"]), name="Date")
        out[symbol] = pd.DataFrame({"Open": group["open"].to_numpy(float), "High": group["high"].to_numpy(float),
                                    "Low": group["low"].to_numpy(float), "Close": group["close"].to_numpy(float),
                                    "Volume": group["volume"].to_numpy(float)}, index=index)
    return out, counts


def latest_symbols(provider) -> set[str]:
    """Symbols in the latest cached bhavcopy (no download): who is worth a backfill."""
    folder = cache_dir(provider)
    files = sorted(folder.glob("*.parquet")) if folder and folder.exists() else []
    if not files:
        return set()
    try:
        return set(pd.read_parquet(files[-1], columns=["symbol"])["symbol"].astype(str))
    except Exception:
        return set()
