"""DailyStore: the local daily-bar history in data/research_history/.

Files (Yahoo column names, split/dividend adjusted, auto_adjust=True):
    equities/<SYM>.NS.parquet     one file per stock
    benchmark/^NSEI.parquet       indices
    nse_eod_patches.json          dates appended from the NSE bhavcopy (.NS) or
                                  the BSE bhavcopy (.BO) (raw prices), replaced
                                  by Yahoo on the next update
    data_store_meta.json          per ticker, the last save: source (yahoo /
                                  nse_eod / bse_eod), last_downloaded_at (IST),
                                  last_bar_date, rows_added. Files without an
                                  entry predate it and count as "legacy".
                                  "redownload": the NSE previous close did not
                                  match the stored close (corporate action): the
                                  next update downloads the file in full.

Completeness (``update``): every symbol must end with a bar for the latest
completed session. Yahoo is asked first (end = session + 1 day: yf.download's
end is exclusive); symbols whose download failed on a network / rate-limit
error get a second pass one by one (waits 1, 2, 4 s, at most 3 tries); every
symbol still without the session bar is filled from that day's NSE bhavcopy
(one file for all stocks) when its stored file ends on the previous session
and NSE's previous close matches the stored close within 2%. A .BO ticker
(a curated BSE-only stock) is filled the same way from that day's BSE
bhavcopy (pa_scanner/data/bse_eod.py; source "bse_eod"). What is still
missing after that is listed in the summary ("missing"), never dropped silently.

``load`` returns the OHLC contract from ohlc.py (lower-case float columns,
"date" index, completed sessions only), starting at the latest PRICE BREAK.

Price break: a close-to-open gap of -35% or worse, or +50% or more. Yahoo's
split and bonus adjustments are already applied to the stored bars, so a gap
this size that is still there was not adjusted: a demerger (VEDL 30 Apr 2026,
-62.6%), an unadjusted bonus, or a real crash. The bars before it belong to a
different price series, so every engine sees only the bars from the latest
break on (``load(full=True)`` gives all of them). Breaks are recorded per
ticker in data_store_meta.json ("price_breaks": date, gap %, volume) on every
save and by ``python -m pa_scanner.data.store --price-breaks``.

Command line:
    python -m pa_scanner.data.store --universe nifty500 [--patch-nse]
"""

from __future__ import annotations

import argparse
import datetime as dt
import inspect
import json
import logging
import shutil
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.data.calendar import (
    INDEX_GAP_SESSIONS, IST, is_nse_session, latest_completed_session, previous_nse_session,
)
from pa_scanner.data.history import atomic_parquet, validate
from pa_scanner.data.ohlc import normalize_ohlc
from pa_scanner.data.symbols import normalize_market_symbol, resolve_symbol_identity
from pa_scanner.data.yahoo import DEFAULT_START, BatchChunk, YahooDownloader

LOGGER = logging.getLogger(__name__)

REFETCH_ROWS = 5            # re-download the last 5 stored days to pick up corrections
RETRY_WAITS = (1.0, 2.0, 4.0)   # one-by-one second pass: wait before each of at most 3 tries
RETRY_GIVE_UP = 5           # stop that pass after this many symbols in a row failed transiently
NSE_PREVCLOSE_TOLERANCE = 0.02  # bhavcopy PREVCLOSE vs stored close; more = corporate action
REDOWNLOAD = "redownload"   # meta key: download this ticker in full next time
BREAK_THRESHOLD = 0.02      # stored vs fresh close differs by >2% => new split/bonus
PATCH_FILE = "nse_eod_patches.json"
META_FILE = "data_store_meta.json"
LISTING_GRACE_SESSIONS = 5  # a file may start up to 5 sessions after the listing date
LEGACY = "legacy"
BREAK_DOWN = -0.35          # close-to-open gap at or below this ...
BREAK_UP = 0.50             # ... or at or above this = a price break


def price_breaks(frame: pd.DataFrame) -> list[dict]:
    """Every price break in ``frame`` (Yahoo or lower-case columns), oldest first:
    {"date", "gap_pct" (open vs the previous close), "volume", "volume_x" (vs the
    20-bar average before it)}."""
    cols = {c.lower(): c for c in frame.columns}
    if len(frame) < 2 or "open" not in cols or "close" not in cols:
        return []
    o, c = frame[cols["open"]].astype(float), frame[cols["close"]].astype(float)
    gap = o / c.shift() - 1
    hits = gap[(gap <= BREAK_DOWN) | (gap >= BREAK_UP)]
    vol = frame[cols["volume"]].astype(float) if "volume" in cols else None
    avg = vol.shift().rolling(20, min_periods=5).mean() if vol is not None else None
    out = []
    for day, g in hits.items():
        v = float(vol.loc[day]) if vol is not None else float("nan")
        a = float(avg.loc[day]) if avg is not None else float("nan")
        out.append({"date": day.date().isoformat(), "gap_pct": round(float(g) * 100, 1),
                    "volume": None if pd.isna(v) else int(v),
                    "volume_x": None if pd.isna(a) or a <= 0 or pd.isna(v) else round(v / a, 1)})
    return out


def after_break(frame: pd.DataFrame) -> pd.DataFrame:
    """The bars from the latest price break on (all bars without one). The cut frame carries
    attrs price_break (date), price_break_gap (%) and bars_before_break."""
    breaks = price_breaks(frame)
    if not breaks:
        return frame
    last = breaks[-1]
    cut = frame.loc[pd.Timestamp(last["date"]):].copy()
    cut.attrs.update(frame.attrs)
    cut.attrs.update(price_break=last["date"], price_break_gap=last["gap_pct"],
                     bars_before_break=len(frame) - len(cut))
    return cut


@dataclass
class UpdatePlan:
    """Result of DailyStore.plan: which tickers are cached, incremental, full
    (no file), backfill (file starts too late: re-download from history_start)
    or redownload (flagged by the NSE fill: corporate action suspected)."""
    session: dt.date
    tickers: list[str]
    cached: list[str] = field(default_factory=list)
    full: list[str] = field(default_factory=list)
    backfill: list[str] = field(default_factory=list)
    redownload: list[str] = field(default_factory=list)
    incremental: dict[dt.date, list[str]] = field(default_factory=lambda: defaultdict(list))
    stored: dict[str, pd.DataFrame] = field(default_factory=dict)

    @property
    def todo(self) -> int:
        """Tickers to download."""
        return (len(self.full) + len(self.backfill) + len(self.redownload)
                + sum(len(group) for group in self.incremental.values()))


class _NoProgress:
    def advance(self, n: int = 1, status: str = "ok") -> None:
        pass


MASTER_INDEX = "^NSEI"
CLEAN_KEYS = ("non_session", "flat_zero_volume", "zero_volume_kept")


def clean_bars(frame: pd.DataFrame, valid: frozenset | None, first_valid=None,
               is_index: bool = False) -> tuple[pd.DataFrame, dict[str, int]]:
    """THE cleaning rule for stored bars (store column names Open/High/Low/Close/Volume).

    - drop bars whose date is not a valid session (``valid``, from or after
      ``first_valid``; earlier bars cannot be judged and are kept);
    - drop bars with Volume == 0 and Open == High == Low == Close (fake bars);
      other zero-volume bars are kept and counted.
    Index frames (``is_index``) are the session master and are not filtered.
    Returns (clean frame, {"non_session": n, "flat_zero_volume": n, "zero_volume_kept": n}).
    """
    report = dict.fromkeys(CLEAN_KEYS, 0)
    if frame is None or frame.empty or is_index:
        return frame, report
    keep = pd.Series(True, index=frame.index)
    if valid is not None:
        judged = frame.index >= first_valid if first_valid is not None else True
        off = judged & ~frame.index.isin(list(valid))
        report["non_session"] = int(off.sum())
        keep &= ~off
    zero = frame["Volume"] == 0
    flat = zero & (frame["Open"] == frame["High"]) & (frame["High"] == frame["Low"]) & (frame["Low"] == frame["Close"])
    report["flat_zero_volume"] = int((flat & keep).sum())
    report["zero_volume_kept"] = int((zero & ~flat & keep).sum())
    keep &= ~flat
    return frame.loc[keep.to_numpy()], report


class DailyStore:
    def __init__(
        self,
        root: str | Path = "data/research_history",
        history_start: str = DEFAULT_START,
        downloader: YahooDownloader | None = None,
        nse_provider=None,
        clock: Callable[[], dt.datetime] | None = None,
        chunk_size: int = 50,
    ) -> None:
        root = Path(root)
        self.root = root if root.is_absolute() else PROJECT_ROOT / root
        self.history_start = history_start
        self.downloader = downloader or YahooDownloader()
        self._nse_provider = nse_provider
        self._bse_provider = None
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.chunk_size = chunk_size
        self._valid: tuple[frozenset, pd.Timestamp | None] | None = None
        self.clean_reports: dict[str, dict[str, int]] = {}     # last clean per ticker
        self.nse_status: str | None = None     # one line when the NSE bhavcopy was not available
        self.bse_status: str | None = None     # the same for the BSE bhavcopy (.BO tickers)

    # ---- paths and reading ---------------------------------------------------

    @staticmethod
    def ticker(symbol: str) -> str:
        """RELIANCE -> RELIANCE.NS; ^NSEI and .NS/.BO tickers unchanged."""
        return normalize_market_symbol(symbol)

    def path(self, symbol: str) -> Path:
        ticker = self.ticker(symbol)
        folder = "benchmark" if ticker.startswith("^") else "equities"
        return self.root / folder / f"{ticker}.parquet"

    def _read_raw(self, ticker: str) -> pd.DataFrame | None:
        path = self.path(ticker)
        if not path.exists():
            return None
        frame, _status = validate(pd.read_parquet(path))
        return frame

    # ---- sessions and cleaning --------------------------------------------------

    def valid_sessions(self) -> tuple[frozenset, pd.Timestamp | None]:
        """(valid session dates, first date they cover).

        Master calendar = the ^NSEI dates in the store (no holiday bars, special
        sessions included), plus calendar.INDEX_GAP_SESSIONS (real sessions
        Yahoo's index lacks) and the calendar sessions after the index's last
        bar up to the latest completed session (index a day behind). Without a
        stored ^NSEI the holiday calendar alone decides.
        """
        if self._valid is None:
            end = latest_completed_session(self.clock())
            index = self._read_raw(MASTER_INDEX)
            if index is None or index.empty:
                start = dt.date(2017, 1, 1)
                days = {start + dt.timedelta(days=i) for i in range((end - start).days + 1)}
                valid = {pd.Timestamp(d) for d in days if is_nse_session(d)}
                self._valid = (frozenset(valid), pd.Timestamp(start))
            else:
                valid = set(index.index)
                valid |= {pd.Timestamp(d) for d in INDEX_GAP_SESSIONS}
                day = index.index.max().date()
                while day < end:
                    day += dt.timedelta(days=1)
                    if is_nse_session(day):
                        valid.add(pd.Timestamp(day))
                self._valid = (frozenset(valid), index.index.min())
        return self._valid

    def clean(self, ticker: str, frame: pd.DataFrame) -> pd.DataFrame:
        """Apply clean_bars (the one cleaning rule) and remember its report."""
        ticker = self.ticker(ticker)
        valid, first = self.valid_sessions()
        out, report = clean_bars(frame, valid, first, is_index=ticker.startswith("^"))
        self.clean_reports[ticker] = report
        return out

    def _save(self, ticker: str, frame: pd.DataFrame) -> pd.DataFrame:
        """Clean, then write atomically. Every write of a bar file goes through here."""
        frame = self.clean(ticker, frame)
        atomic_parquet(frame, self.path(ticker))
        if ticker == MASTER_INDEX:
            self._valid = None                      # the session master changed
        return frame

    def load(self, symbol: str, full: bool = False) -> pd.DataFrame:
        """Stored history of ``symbol`` in the OHLC contract, cleaned (see clean_bars), from
        the latest price break on (``full=True``: every stored bar)."""
        path = self.path(symbol)
        if not path.exists():
            raise FileNotFoundError(f"No stored history for {symbol} at {path}")
        raw, _status = validate(pd.read_parquet(path))
        if raw is None:
            raise ValueError(f"No valid rows stored for {symbol} at {path}")
        frame = normalize_ohlc(self.clean(symbol, raw), now=self.clock())
        return frame if full or self.ticker(symbol).startswith("^") else after_break(frame)

    def price_break_report(self, symbols: Iterable[str]) -> list[dict]:
        """Check every stored file of ``symbols`` for price breaks, record them in the meta
        (adds or clears "price_breaks"), and return one row per stock with a break."""
        meta = self.load_meta()
        rows = []
        for symbol in symbols:
            ticker = self.ticker(symbol)
            if ticker.startswith("^") or not self.path(symbol).exists():
                continue
            try:
                frame = self.load(symbol, full=True)
            except Exception:
                continue
            breaks = price_breaks(frame)
            entry = meta.setdefault(ticker, {})
            if breaks:
                entry["price_breaks"] = breaks
                last = breaks[-1]
                rows.append({"symbol": ticker, **last, "breaks": len(breaks),
                             "bars_after": len(frame.loc[pd.Timestamp(last["date"]):])})
            else:
                entry.pop("price_breaks", None)
        self._save_meta(meta)
        return sorted(rows, key=lambda r: r["date"], reverse=True)

    def symbols(self) -> list[str]:
        """Tickers that have a stored file."""
        return sorted(p.stem for folder in ("equities", "benchmark") for p in (self.root / folder).glob("*.parquet"))

    # ---- NSE patch sidecar ---------------------------------------------------

    # ---- source records ------------------------------------------------------

    def load_meta(self) -> dict[str, dict]:
        path = self.root / META_FILE
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            LOGGER.warning("Could not read %s (%s); treating sources as unknown", path, exc)
            return {}

    def _save_meta(self, meta: dict[str, dict]) -> None:
        path = self.root / META_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(dict(sorted(meta.items())), indent=1) + "\n", encoding="utf-8")
        tmp.replace(path)

    def _record(self, meta: dict, ticker: str, source: str, frame: pd.DataFrame, rows_added: int,
                full_from: str | None = None) -> None:
        """``full_from``: this save was a full download from that date (kept on later saves)."""
        previous = meta.get(ticker, {}).get("full_history_from")
        clean = self.clean_reports.get(ticker)
        meta[ticker] = {
            "source": source,
            "last_downloaded_at": dt.datetime.now(IST).isoformat(timespec="seconds"),
            "last_bar_date": frame.index.max().date().isoformat(),
            "rows_added": int(rows_added),
        }
        if full_from or previous:
            meta[ticker]["full_history_from"] = str(full_from or previous)
        if clean and any(clean.values()):
            meta[ticker]["clean"] = clean
        if not ticker.startswith("^"):
            breaks = price_breaks(frame)
            if breaks:
                meta[ticker]["price_breaks"] = breaks

    def sources(self, symbols: Iterable[str]) -> dict[str, int]:
        """Stored files by source of their last save: {"yahoo": n, "nse_eod": n, "legacy": n}."""
        meta = self.load_meta()
        counts: dict[str, int] = {}
        for ticker in dict.fromkeys(self.ticker(s) for s in symbols if str(s).strip()):
            if self.path(ticker).exists():
                source = meta.get(ticker, {}).get("source", LEGACY)
                counts[source] = counts.get(source, 0) + 1
        return counts

    def _load_patches(self) -> dict[str, list[str]]:
        path = self.root / PATCH_FILE
        try:
            return {k: list(v) for k, v in json.loads(path.read_text()).items() if v}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_patches(self, patches: dict[str, list[str]]) -> None:
        path = self.root / PATCH_FILE
        clean = {k: sorted(set(v)) for k, v in sorted(patches.items()) if v}
        if clean:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(clean, indent=2) + "\n")
        elif path.exists():
            path.unlink()

    # ---- update --------------------------------------------------------------

    def _completed(self, frame: pd.DataFrame, session: dt.date) -> pd.DataFrame:
        return frame.loc[frame.index.date <= session]

    @staticmethod
    def _plus_sessions(day: dt.date, sessions: int = LISTING_GRACE_SESSIONS) -> dt.date:
        counted = 0
        while counted < sessions:
            day += dt.timedelta(days=1)
            counted += is_nse_session(day)
        return day

    def required_first(self, listed: dt.date | None) -> dt.date:
        """Latest acceptable first stored date: max(history_start, listing date), each
        plus 5 sessions of grace. The grace on history_start matters: 2017-01-01 is a
        Sunday, so the first real bar is 2 Jan (and the calendar lists 2026 holidays only)."""
        start = self._plus_sessions(dt.date.fromisoformat(str(self.history_start)))
        return start if listed is None else max(start, self._plus_sessions(listed))

    def is_complete_start(self, ticker: str, first: dt.date, listed: dt.date | None,
                          meta: dict | None = None) -> bool:
        """The file reaches back far enough, or a full download from history_start
        already gave all the history Yahoo has (``full_history_from`` in the meta)."""
        if first <= self.required_first(listed):
            return True
        full_from = (meta or {}).get(ticker, {}).get("full_history_from")
        return bool(full_from) and dt.date.fromisoformat(full_from) <= dt.date.fromisoformat(str(self.history_start))

    def plan(self, symbols: Iterable[str], refresh: bool = False,
             listing_dates: dict[str, dt.date] | None = None) -> "UpdatePlan":
        """What update() would download.

        A file is complete only if its last date is the latest completed session
        AND its first date is no later than max(history_start, listing date + 5
        sessions) (see is_complete_start). Complete files are "cached" and not
        downloaded (unless refresh). Files that start too late are re-downloaded
        in full ("backfill"), whatever their last date. ``listing_dates`` maps
        ticker (e.g. "ABC.NS") to its NSE listing date; unknown = history_start.
        """
        session = latest_completed_session(self.clock())
        patches = self._load_patches()
        meta = self.load_meta()
        listing_dates = listing_dates or {}
        plan = UpdatePlan(session=session, tickers=list(dict.fromkeys(
            self.ticker(s) for s in symbols if str(s).strip())))
        for ticker in plan.tickers:
            old = self._read_raw(ticker)
            if old is None:
                plan.full.append(ticker)
                continue
            if not self.is_complete_start(ticker, old.index.min().date(), listing_dates.get(ticker), meta):
                plan.backfill.append(ticker)
                continue
            if meta.get(ticker, {}).get(REDOWNLOAD):
                plan.redownload.append(ticker)
                continue
            if not refresh and old.index.max().date() >= session and ticker not in patches:
                plan.cached.append(ticker)
                continue
            plan.stored[ticker] = old
            plan.incremental[old.index[-min(REFETCH_ROWS, len(old))].date()].append(ticker)
        return plan

    def _chunks(self, tickers: list[str], start, end=None, full: bool = True) -> Iterable[BatchChunk]:
        """Downloader chunks; a downloader without iter_batches gives one chunk. ``full=False``
        (stored files, a short window): no unavailable markers (see YahooDownloader.iter_batches)."""
        if hasattr(self.downloader, "iter_batches"):
            extra = {}
            if not full and "markers" in inspect.signature(self.downloader.iter_batches).parameters:
                extra["markers"] = False
            yield from self.downloader.iter_batches(tickers, start=start, end=end, chunk_size=self.chunk_size,
                                                    **extra)
            return
        results = self.downloader.download_batch(tickers, start=start, end=end, chunk_size=self.chunk_size)
        yield BatchChunk(tickers=list(tickers), results=results,
                         reasons={t: "No Yahoo data" for t in tickers if t not in results})

    def _merge_save(self, ticker: str, old: pd.DataFrame, fresh: pd.DataFrame,
                    patches: dict, meta: dict) -> pd.DataFrame | None:
        """Merge fresh Yahoo rows into the stored ones (fresh wins) and save. None, without
        saving, if a stored close moved more than 2% (Yahoo re-adjusted: download in full).
        NSE-patched dates are left out of that check; the ones Yahoo now covers lose their mark."""
        patched = {pd.Timestamp(d) for d in patches.get(ticker, [])}
        overlap = old.index.intersection(fresh.index).difference(pd.DatetimeIndex(sorted(patched)))
        if len(overlap):
            change = (fresh.loc[overlap, "Close"] / old.loc[overlap, "Close"] - 1).abs().max()
            if change > BREAK_THRESHOLD:
                LOGGER.info("%s: close moved %.1f%% on stored dates; re-downloading in full",
                            ticker, change * 100)
                return None
        merged = pd.concat([old.loc[~old.index.isin(fresh.index)], fresh]).sort_index()
        merged, _ = validate(merged)
        merged = self._save(ticker, merged)
        if ticker in patches:
            covered = {d.date().isoformat() for d in fresh.index}
            patches[ticker] = [d for d in patches[ticker] if d not in covered]
        # rows from the bhavcopy still in the file: the source stays nse_eod / bse_eod
        self._record(meta, ticker, _patch_source(ticker) if patches.get(ticker) else "yahoo", merged,
                     len(merged) - len(old))
        return merged

    def _save_full(self, ticker: str, fresh: pd.DataFrame, patches: dict, meta: dict) -> pd.DataFrame:
        fresh = self._save(ticker, fresh)
        self._record(meta, ticker, "yahoo", fresh, len(fresh), full_from=self.history_start)
        patches.pop(ticker, None)
        return fresh

    def update(self, symbols: Iterable[str], progress=None, refresh: bool = False,
               plan: "UpdatePlan | None" = None,
               listing_dates: dict[str, dt.date] | None = None, nse_fill: bool = True,
               on_yahoo_done=None, bse_fill: bool | None = None) -> dict:
        """Bring each symbol's file up to the latest completed session.

        1. Yahoo, in chunks, asking for the session's bar explicitly
           (end = session + 1 day). Existing files: download from the
           5th-last stored date onward and merge (fresh Yahoo rows win; NSE
           rows are replaced). If any overlapping close moved by more than 2%,
           Yahoo has re-adjusted the history (split/bonus): the file is
           replaced by a full download. Missing files: full download from
           ``history_start``. Files already at the latest completed session
           are "cached" and not downloaded (``refresh=True`` re-fetches them).
        2. Symbols whose download failed on a network / rate-limit error: one
           by one, waiting 1, 2, 4 s before each of at most 3 tries. (Symbols
           Yahoo answered WITHOUT the session bar are not retried: it has not
           published that bar, and asking again gives the same answer.)
        3. ``nse_fill``: every symbol still without the session bar is filled
           from the NSE bhavcopy where safe (see fill_from_nse_eod); ``bse_fill``
           (default: as nse_fill) does the same for .BO tickers from the BSE
           bhavcopy (fill_from_bse_eod; summary "filled_bse", "bse_status").

        ``progress.advance(n, status)`` (see pa_scanner.progress) hears about
        every symbol once: cached, ok / backfilled (has the session bar from
        Yahoo), nse (filled from the bhavcopy), missing (no session bar: Yahoo
        has not published it), failed (download failed) or skipped (fresh
        unavailable marker). Each chunk is saved as soon as it arrives, so an
        interrupted update keeps what it already downloaded.

        ``on_yahoo_done(counts)`` is called once between steps 2 and 3 with
        {"up_to_date", "updated" (have the bar from Yahoo now), "earlier_nse" (still
        the bar from an earlier NSE fill), "without_bar", "failed", "skipped",
        "unreachable" (failed on a network / rate-limit error)}: the
        caller can report the Yahoo step before the NSE fill starts. The summary's
        "nse_seconds" is the time step 3 took and "nse_filled_now" how many it filled
        (``filled_nse`` also counts bars kept from an earlier run's fill).
        """
        started = time.monotonic()
        plan = plan or self.plan(symbols, refresh=refresh, listing_dates=listing_dates)
        session = plan.session
        end = session + dt.timedelta(days=1)            # yf.download's end is exclusive
        patches = self._load_patches()
        meta = self.load_meta()
        progress = progress or _NoProgress()
        self.nse_status = None
        self.bse_status = None
        bse_fill = nse_fill if bse_fill is None else bse_fill
        bse_result: dict[str, list[str]] = {}
        LOGGER.info(
            "Update to %s: %d symbols, %d already up to date, %d incremental, %d full",
            session, len(plan.tickers), len(plan.cached), plan.todo - len(plan.full), len(plan.full),
        )
        progress.advance(len(plan.cached), "cached")

        updated: list[str] = []          # incremental saves (with or without the session bar)
        rebuilt: list[str] = []
        downloaded_full: list[str] = []
        backfilled: list[str] = []
        current: list[str] = []          # have the session bar from Yahoo, downloaded this run
        filled_nse: list[str] = []       # have it from the NSE bhavcopy
        behind: dict[str, str] = {}      # Yahoo answered without the session bar
        failed: dict[str, str] = {}      # no usable Yahoo rows
        transient: dict[str, str] = {}   # failed on a network / rate-limit error: retry
        skipped: dict[str, str] = {}
        retried = {"tried": 0, "recovered": 0, "gave_up": 0}
        nse_result: dict[str, list[str]] = {}
        missing: dict[str, str] = {}
        day = session.isoformat()
        whole_set = set(plan.full) | set(plan.backfill) | set(plan.redownload)
        backfill = set(plan.backfill)

        def resolve(ticker: str, frame: pd.DataFrame, ok_status: str = "ok") -> None:
            """Count a saved file: current (Yahoo), current from an earlier NSE patch, or behind."""
            if frame.index.max().date() >= session:
                if day in patches.get(ticker, []):
                    filled_nse.append(ticker)
                    progress.advance(1, "nse")
                else:
                    current.append(ticker)
                    progress.advance(1, ok_status)
            else:
                behind[ticker] = f"Yahoo has no bar for {day} yet (last bar {frame.index.max().date()})"

        def fresh_rows(ticker: str, frame: pd.DataFrame | None, reason: str = "No Yahoo data"):
            if frame is None:
                failed[ticker] = reason
                return None
            fresh, _ = validate(frame)
            fresh = self._completed(fresh, session) if fresh is not None else None
            if fresh is None or fresh.empty:
                failed[ticker] = f"no valid rows up to {session}"
                transient.pop(ticker, None)
                return None
            failed.pop(ticker, None)
            transient.pop(ticker, None)
            return fresh

        def take(part: BatchChunk) -> None:
            skipped.update(part.skipped)
            transient.update(part.transient)

        interrupted = False
        nse_seconds = 0.0
        try:
            for start, group in sorted(plan.incremental.items()):
                for part in self._chunks(group, start, end, full=False):
                    take(part)
                    for ticker in part.tickers:
                        fresh = fresh_rows(ticker, part.results.get(ticker),
                                           part.reasons.get(ticker, "No Yahoo data"))
                        if fresh is None:
                            continue
                        old = plan.stored.pop(ticker)
                        merged = self._merge_save(ticker, old, fresh, patches, meta)
                        if merged is None:
                            rebuilt.append(ticker)          # counted when the full download ends
                            continue
                        updated.append(ticker)
                        resolve(ticker, merged)

            if rebuilt:
                LOGGER.info("Re-downloading %d symbols after adjustment breaks", len(rebuilt))
            whole = plan.full + plan.backfill + plan.redownload + rebuilt
            whole_set |= set(rebuilt)
            if whole:
                for part in self._chunks(whole, self.history_start, end):
                    take(part)
                    for ticker in part.tickers:
                        fresh = fresh_rows(ticker, part.results.get(ticker),
                                           part.reasons.get(ticker, "No Yahoo data"))
                        if fresh is None:
                            continue
                        fresh = self._save_full(ticker, fresh, patches, meta)
                        downloaded_full.append(ticker)
                        if ticker in backfill:
                            backfilled.append(ticker)
                        resolve(ticker, fresh, "backfilled" if ticker in backfill else "ok")

            # 2. second pass, one by one, for network / rate-limit failures
            retry = [t for t in failed if t in transient]
            if retry and hasattr(self.downloader, "fetch"):
                LOGGER.info("Retrying %d symbols one by one after network / rate-limit errors", len(retry))
                streak = 0
                for ticker in retry:
                    if streak >= RETRY_GIVE_UP:
                        retried["gave_up"] += 1
                        failed[ticker] += " (not retried: Yahoo kept failing)"
                        continue
                    retried["tried"] += 1
                    old = None if ticker in whole_set else self._read_raw(ticker)
                    start = self.history_start if old is None else old.index[-min(REFETCH_ROWS, len(old))].date()
                    frame, reason, is_transient = None, failed[ticker], True
                    for wait in RETRY_WAITS:
                        time.sleep(wait)
                        frame, reason, is_transient = self.downloader.fetch(ticker, start, end)
                        if frame is not None or not is_transient:
                            break
                    if frame is None:
                        failed[ticker] = reason
                        if not is_transient:
                            transient.pop(ticker, None)
                            mark = getattr(self.downloader, "_mark_unavailable", None)
                            if mark is not None and old is None:
                                mark(ticker, reason)        # Yahoo answered: no data at all
                        streak = streak + 1 if is_transient else 0
                        continue
                    streak = 0
                    fresh = fresh_rows(ticker, frame)
                    if fresh is None:
                        continue
                    retried["recovered"] += 1
                    if old is None:
                        saved = self._save_full(ticker, fresh, patches, meta)
                        downloaded_full.append(ticker)
                        if ticker in backfill:
                            backfilled.append(ticker)
                    else:
                        saved = self._merge_save(ticker, old, fresh, patches, meta)
                        if saved is None:                   # re-adjusted: full download next run
                            meta.setdefault(ticker, {})[REDOWNLOAD] = {
                                "reason": "Yahoo re-adjusted the history", "flagged_on": day}
                            failed[ticker] = "Yahoo re-adjusted the history: full download next run"
                            continue
                        updated.append(ticker)
                    resolve(ticker, saved, "backfilled" if ticker in backfill else "ok")

            # 3. NSE bhavcopy for every symbol still without the session bar
            have = set(plan.cached) | set(current) | set(filled_nse)
            unresolved = [t for t in plan.tickers if t not in have]
            if on_yahoo_done is not None:
                left = set(unresolved)
                on_yahoo_done({"up_to_date": len(plan.cached), "updated": len(current),
                               "earlier_nse": len(filled_nse),
                               "failed": len(left & set(failed)), "skipped": len(left & set(skipped)),
                               "unreachable": len(left & set(transient)),
                               "without_bar": len(left - set(failed) - set(skipped))})
            nse_started = time.monotonic()
            on_nse = [t for t in unresolved if not t.endswith(".BO")]
            on_bse = [t for t in unresolved if t.endswith(".BO")]
            if nse_fill and on_nse:
                nse_result = self.fill_from_nse_eod(on_nse, session, meta, patches)
            if bse_fill and on_bse:
                bse_result = self.fill_from_bse_eod(on_bse, session, meta, patches)
            filled = set(nse_result.get("patched", [])) | set(bse_result.get("patched", []))
            why_not = {}
            for exchange, result in (("NSE", nse_result), ("BSE", bse_result)):
                for key, text in (("prevclose_mismatch", f"{exchange} previous close differs >2% from the stored "
                                                         "close (corporate action?): full Yahoo download next run"),
                                  ("not_in_bhavcopy", f"not in the {exchange} bhavcopy (suspended?)"),
                                  ("gap", "stored file ends before the previous session"),
                                  ("no_prev_close", f"{exchange} row has no previous close to check")):
                    for ticker in result.get(key, []):
                        why_not[ticker] = text
            for ticker in unresolved:
                if ticker in filled:
                    filled_nse.append(ticker)
                    progress.advance(1, "nse")
                    continue
                stored = self._read_raw(ticker)
                if stored is not None and not stored.empty and stored.index.max().date() >= session:
                    # the file already has the bar (an earlier NSE fill): present, not missing
                    (filled_nse if day in patches.get(ticker, []) else current).append(ticker)
                    progress.advance(1, "nse" if day in patches.get(ticker, []) else "ok")
                    continue
                reason = skipped.get(ticker) or failed.get(ticker) or behind.get(ticker) or "no bar"
                if ticker in why_not:
                    reason += f"; {why_not[ticker]}"
                missing[ticker] = reason
                progress.advance(1, "skipped" if ticker in skipped else "failed" if ticker in failed
                                 else "missing")
            nse_seconds = time.monotonic() - nse_started
        except KeyboardInterrupt:
            interrupted = True
            raise
        finally:
            self._save_patches(patches)
            self._save_meta(meta)
            elapsed = time.monotonic() - started
            self.last_summary = summary = {
                "session": session.isoformat(),
                "requested": len(plan.tickers),
                "up_to_date": len(plan.cached),
                "cached": len(plan.cached),
                "updated": len(updated),
                "full_downloads": len([t for t in downloaded_full if t in plan.full]),
                "rebuilt_after_break": rebuilt,
                "backfilled": backfilled,
                "redownloaded": [t for t in downloaded_full if t in set(plan.redownload)],
                "current": sorted(current),
                "filled_nse": sorted(filled_nse),
                "filled_bse": sorted(t for t in filled_nse if t.endswith(".BO")),
                "missing": dict(sorted(missing.items())),
                "retried": retried,
                "nse_status": self.nse_status,
                "nse_flagged": sorted(nse_result.get("prevclose_mismatch", [])
                                      + bse_result.get("prevclose_mismatch", [])),
                "bse_status": self.bse_status,
                "failed": sorted(failed),
                "failed_reasons": dict(sorted(failed.items())),
                "skipped": dict(sorted(skipped.items())),
                "interrupted": interrupted,
                "seconds": round(elapsed, 1),
                "nse_seconds": round(nse_seconds, 1),
                "nse_filled_now": len(nse_result.get("patched", [])) + len(bse_result.get("patched", [])),
                "bse_filled_now": len(bse_result.get("patched", [])),
            }
            LOGGER.info(
                "Done in %.1fs for %s: %d updated from Yahoo, %d filled from NSE, %d still missing "
                "(%d up to date before, %d full, %d rebuilt, %d failed, %d skipped, %d retried one by one)",
                elapsed, session, len(current), len(filled_nse), len(missing), len(plan.cached),
                summary["full_downloads"], len(rebuilt), len(failed), len(skipped), retried["tried"],
            )
        return summary

    # ---- one-off cleaning of the whole store -------------------------------------

    def clean_all(self, backup: bool = True) -> dict:
        """Rewrite every stored file through clean_bars (atomic writes).

        First copies the store to <root>_backup_<YYYY-MM-DD>/ (skipped if that
        folder exists). Per-ticker reports go to data_store_meta.json ("clean").
        """
        today = dt.datetime.now(IST).date().isoformat()
        backup_dir = self.root.parent / f"{self.root.name}_backup_{today}"
        if backup:
            if backup_dir.exists():
                LOGGER.info("Backup %s exists; not copying again", backup_dir)
            else:
                shutil.copytree(self.root, backup_dir)
        self._valid = None
        meta = self.load_meta()
        totals = dict.fromkeys(CLEAN_KEYS, 0)
        files = changed = 0
        per_ticker: dict[str, dict[str, int]] = {}
        for path in sorted(self.root.glob("*/*.parquet")):
            ticker = path.stem
            raw, _ = validate(pd.read_parquet(path))
            if raw is None:
                continue
            files += 1
            cleaned = self.clean(ticker, raw)
            report = self.clean_reports[ticker]
            for key in CLEAN_KEYS:
                totals[key] += report[key]
            if len(cleaned) != len(raw):
                atomic_parquet(cleaned, path)
                changed += 1
                per_ticker[ticker] = report
                meta.setdefault(ticker, {})["clean"] = report
        self._save_meta(meta)
        return {"files": files, "changed": changed, "backup": str(backup_dir) if backup else None,
                **totals, "per_ticker": per_ticker}

    # ---- NSE EOD patch -------------------------------------------------------

    @property
    def nse_provider(self):
        if self._nse_provider is None:
            self._nse_provider = self._make_nse_provider()
        return self._nse_provider

    @staticmethod
    def _make_nse_provider():
        from pa_scanner.data.nse_eod import NSEOfficialEODProvider

        return NSEOfficialEODProvider()

    @property
    def bse_provider(self):
        if self._bse_provider is None:
            self._bse_provider = self._make_bse_provider()
        return self._bse_provider

    @staticmethod
    def _make_bse_provider():
        from pa_scanner.data.bse_eod import BSEOfficialEODProvider

        return BSEOfficialEODProvider()

    def fill_from_nse_eod(self, tickers: Iterable[str], session: dt.date, meta: dict,
                          patches: dict) -> dict[str, list[str]]:
        """Append ``session``'s row from the NSE bhavcopy to stored files that lack it.

        Only when the file ends exactly one session earlier (no gaps are bridged), and
        only when the bhavcopy's previous close (raw) matches the stored close of
        that session (adjusted) within 2%: a larger difference means a corporate
        action the stored history does not reflect yet, so the row is NOT added and
        the ticker is flagged (meta "redownload") for a full Yahoo download next run.
        Patched dates go to nse_eod_patches.json; the next Yahoo update replaces them.
        Indices and .BO tickers are not in the bhavcopy and are skipped. ``meta`` and
        ``patches`` are updated in place (the caller saves them). If the bhavcopy is
        not available, ``self.nse_status`` says why in one line.
        Returns {"patched", "already_current", "gap", "skipped", "not_in_bhavcopy",
        "prevclose_mismatch", "no_prev_close", "bhavcopy_unavailable": [tickers]} (non-empty keys).
        """
        provider = self.nse_provider
        return self._fill_from_eod(tickers, session, meta, patches, "NSE", ".NS", provider,
                                   lambda ticker: provider.get(resolve_symbol_identity(ticker), session))

    def fill_from_bse_eod(self, tickers: Iterable[str], session: dt.date, meta: dict,
                          patches: dict) -> dict[str, list[str]]:
        """fill_from_nse_eod for .BO tickers, from the BSE bhavcopy (pa_scanner/data/bse_eod.py):
        matched on the scrip code (544516.BO) or the BSE symbol (ASMTEC.BO), the same
        previous-close check, source "bse_eod"; ``self.bse_status`` when the file is missing."""
        provider = self.bse_provider
        return self._fill_from_eod(tickers, session, meta, patches, "BSE", ".BO", provider,
                                   lambda ticker: provider.get(ticker, session))

    def _fill_from_eod(self, tickers: Iterable[str], session: dt.date, meta: dict, patches: dict,
                       exchange: str, suffix: str, provider, lookup) -> dict[str, list[str]]:
        previous = previous_nse_session(session)
        result: dict[str, list[str]] = defaultdict(list)
        todo: list[tuple[str, pd.DataFrame]] = []
        for ticker in dict.fromkeys(self.ticker(t) for t in tickers):
            old = None if ticker.startswith("^") or not ticker.endswith(suffix) else self._read_raw(ticker)
            if old is None:
                result["skipped"].append(ticker)
                continue
            last = old.index.max().date()
            if last >= session:
                result["already_current"].append(ticker)
            elif last != previous:
                result["gap"].append(ticker)
            else:
                todo.append((ticker, old))
        if not todo:
            return dict(result)
        day = f"{session:%a} {session.day} {session:%b}"
        loader = getattr(provider, "load_session", None)
        if loader is not None and not loader(session):
            if getattr(provider, "not_published", False):
                status = (f"{exchange} bhavcopy for {day} is not published yet ({exchange} posts it in the "
                          f"evening): {len(todo):,} stock{'s' if len(todo) != 1 else ''} not filled from it")
            else:
                error = " ".join(str(getattr(provider, "last_error", "")).split())[:100]
                status = f"{exchange} bhavcopy for {day} could not be downloaded ({error})"
            if exchange == "BSE":
                self.bse_status = status
            else:
                self.nse_status = status
            LOGGER.warning(status)
            result["bhavcopy_unavailable"] = [t for t, _ in todo]
            return dict(result)
        source = _patch_source(suffix)
        for ticker, old in todo:
            record = lookup(ticker)
            if record is None:
                result["not_in_bhavcopy"].append(ticker)
                continue
            stored = float(old["Close"].iloc[-1])
            prev = float(getattr(record, "prev_close", float("nan")))
            if not prev > 0 or not stored > 0:
                result["no_prev_close"].append(ticker)
                continue
            diff = prev / stored - 1
            if abs(diff) > NSE_PREVCLOSE_TOLERANCE:
                LOGGER.info("%s: %s previous close %.2f vs stored %.2f (%+.1f%%): not patched, "
                            "full download next run", ticker, exchange, prev, stored, diff * 100)
                meta.setdefault(ticker, {})[REDOWNLOAD] = {
                    "reason": f"{exchange} previous close {prev:g} vs stored close {stored:g} ({diff:+.1%}) "
                              f"on {previous}: corporate action?",
                    "flagged_on": session.isoformat()}
                result["prevclose_mismatch"].append(ticker)
                continue
            row = pd.DataFrame([record.as_ohlcv_row()], index=pd.DatetimeIndex([pd.Timestamp(session)]))
            merged, _ = validate(pd.concat([old, row]))
            merged = self._save(ticker, merged)
            self._record(meta, ticker, source, merged, len(merged) - len(old))
            patches.setdefault(ticker, []).append(session.isoformat())
            result["patched"].append(ticker)
        return dict(result)

    def add_bhavcopy_history(self, ticker: str, rows: pd.DataFrame, tolerance: float = 0.01) -> tuple[int, str]:
        """Add the bhavcopy bars ``rows`` (pa_scanner/data/nse_history.py) on the dates the stored
        file lacks; (rows added, what happened). Refused (0 added) when the closes on the dates
        both have differ by more than ``tolerance`` (median): the stored history is adjusted
        differently. The added dates are NSE patches (Yahoo rows replace them when it has
        them) and the meta says Yahoo has nothing earlier (``full_history_from``), so no
        full Yahoo download replaces the file."""
        ticker = self.ticker(ticker)
        rows, _ = validate(rows)
        if rows is None or rows.empty:
            return 0, "no bhavcopy rows"
        old = self._read_raw(ticker)
        if old is not None and not old.empty:
            common = old.index.intersection(rows.index)
            if len(common):
                diff = float((rows.loc[common, "Close"] / old.loc[common, "Close"] - 1).abs().median())
                if diff > tolerance:
                    return 0, (f"not added: median close difference {diff:.1%} with the stored bars on "
                               f"{len(common)} common days (limit {tolerance:.0%})")
            new = rows.loc[~rows.index.isin(old.index)]
        else:
            new = rows
        if new.empty:
            return 0, "nothing missing"
        merged, _ = validate(new if old is None or old.empty else pd.concat([old, new]))
        merged = self._save(ticker, merged)
        added = len(merged) - (0 if old is None else len(old))
        meta, patches = self.load_meta(), self._load_patches()
        kept = {d.date().isoformat() for d in merged.index}
        patches[ticker] = sorted((set(patches.get(ticker, [])) | {d.date().isoformat() for d in new.index}) & kept)
        self._record(meta, ticker, _patch_source(ticker), merged, added, full_from=self.history_start)
        self._save_patches(patches)
        self._save_meta(meta)
        span = f"{new.index.min().date()} to {new.index.max().date()}" if added > 1 else f"on {new.index.min().date()}"
        return added, f"{added:,} NSE bhavcopy bar{'s' if added != 1 else ''} added ({span})"

    def patch_latest_from_nse_eod(self, symbols: Iterable[str]) -> dict:
        """fill_from_nse_eod for the latest completed session, on its own (update() already
        does this for every symbol it could not bring up to date)."""
        session = latest_completed_session(self.clock())
        patches = self._load_patches()
        meta = self.load_meta()
        self.nse_status = None
        result = self.fill_from_nse_eod(symbols, session, meta, patches)
        self._save_patches(patches)
        if result.get("patched") or result.get("prevclose_mismatch"):
            self._save_meta(meta)
        LOGGER.info(
            "NSE EOD patch for %s: %s", session,
            ", ".join(f"{k} {len(v)}" for k, v in result.items()) or "nothing to do",
        )
        return result


def _patch_source(ticker: str) -> str:
    """The meta source of a bhavcopy row: bse_eod for .BO tickers, nse_eod otherwise."""
    return "bse_eod" if ticker.upper().endswith(".BO") else "nse_eod"


def price_break_text(rows: list[dict], universe: str, limit: int = 30) -> str:
    out = [f"{len(rows)} stocks in {universe} have a price break (gap <= {BREAK_DOWN:.0%} or >= +{BREAK_UP:.0%}, "
           "open vs previous close); engines use only the bars from the latest one on.",
           f"{'STOCK':<14}{'DATE':<12}{'GAP':>8}{'VOLUME':>14}{'VOL x20D':>10}{'BARS AFTER':>12}"]
    for r in rows[:limit]:
        vx = "-" if r["volume_x"] is None else f"{r['volume_x']:.1f}x"
        vol = "-" if r["volume"] is None else f"{r['volume']:,}"
        out.append(f"{r['symbol'].removesuffix('.NS'):<14}{r['date']:<12}{r['gap_pct']:>+7.1f}%{vol:>14}{vx:>10}"
                   f"{r['bars_after']:>12,}" + (f"   ({r['breaks']} breaks)" if r["breaks"] > 1 else ""))
    if len(rows) > limit:
        out.append(f"... {len(rows) - limit} more (all in data_store_meta.json, key price_breaks)")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> None:
    from pa_scanner.data.universe import load_universe

    parser = argparse.ArgumentParser(description="Update the local daily history store.")
    parser.add_argument("--universe", default="nifty500")
    parser.add_argument("--benchmark", default="^NSEI")
    parser.add_argument("--patch-nse", action="store_true", help="fill the latest session from the NSE bhavcopy")
    parser.add_argument("--price-breaks", action="store_true",
                        help="list stocks with a price break (demerger etc.) and record them in the meta")
    parser.add_argument("--clean", action="store_true",
                        help="back up the store, then rewrite every file through the cleaning rule")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    if args.clean:
        report = DailyStore().clean_all()
        print(json.dumps({k: v for k, v in report.items() if k != "per_ticker"}, indent=2))
        return
    if args.price_breaks:
        print(price_break_text(DailyStore().price_break_report(load_universe(args.universe)), args.universe))
        return
    symbols = [args.benchmark, *load_universe(args.universe)]
    store = DailyStore()
    print(json.dumps(store.update(symbols), indent=2))
    if args.patch_nse:
        print(json.dumps(store.patch_latest_from_nse_eod(symbols), indent=2))


if __name__ == "__main__":
    main()
