"""DailyStore: the local daily-bar history in data/research_history/.

Files (Yahoo column names, split/dividend adjusted, auto_adjust=True):
    equities/<SYM>.NS.parquet     one file per stock
    benchmark/^NSEI.parquet       indices
    nse_eod_patches.json          dates appended from the NSE bhavcopy (raw
                                  prices), replaced by Yahoo on the next update
    data_store_meta.json          per ticker, the last save: source (yahoo /
                                  nse_eod), last_downloaded_at (IST),
                                  last_bar_date, rows_added. Files without an
                                  entry predate it and count as "legacy".

``load`` returns the OHLC contract from ohlc.py (lower-case float columns,
"date" index, completed sessions only).

Command line:
    python -m pa_scanner.data.store --universe nifty500 [--patch-nse]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.data.calendar import IST, is_nse_session, latest_completed_session, previous_nse_session
from pa_scanner.data.history import atomic_parquet, validate
from pa_scanner.data.ohlc import normalize_ohlc
from pa_scanner.data.symbols import normalize_market_symbol, resolve_symbol_identity
from pa_scanner.data.yahoo import DEFAULT_START, BatchChunk, YahooDownloader

LOGGER = logging.getLogger(__name__)

REFETCH_ROWS = 5            # re-download the last 5 stored days to pick up corrections
BREAK_THRESHOLD = 0.02      # stored vs fresh close differs by >2% => new split/bonus
PATCH_FILE = "nse_eod_patches.json"
META_FILE = "data_store_meta.json"
LISTING_GRACE_SESSIONS = 5  # a file may start up to 5 sessions after the listing date
LEGACY = "legacy"


@dataclass
class UpdatePlan:
    """Result of DailyStore.plan: which tickers are cached, incremental, full
    (no file) or backfill (file starts too late: re-download from history_start)."""
    session: dt.date
    tickers: list[str]
    cached: list[str] = field(default_factory=list)
    full: list[str] = field(default_factory=list)
    backfill: list[str] = field(default_factory=list)
    incremental: dict[dt.date, list[str]] = field(default_factory=lambda: defaultdict(list))
    stored: dict[str, pd.DataFrame] = field(default_factory=dict)

    @property
    def todo(self) -> int:
        """Tickers to download."""
        return len(self.full) + len(self.backfill) + sum(len(group) for group in self.incremental.values())


class _NoProgress:
    def advance(self, n: int = 1, status: str = "ok") -> None:
        pass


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
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.chunk_size = chunk_size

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

    def load(self, symbol: str) -> pd.DataFrame:
        """Stored history of ``symbol`` in the OHLC contract."""
        path = self.path(symbol)
        if not path.exists():
            raise FileNotFoundError(f"No stored history for {symbol} at {path}")
        return normalize_ohlc(pd.read_parquet(path), now=self.clock())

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
        meta[ticker] = {
            "source": source,
            "last_downloaded_at": dt.datetime.now(IST).isoformat(timespec="seconds"),
            "last_bar_date": frame.index.max().date().isoformat(),
            "rows_added": int(rows_added),
        }
        if full_from or previous:
            meta[ticker]["full_history_from"] = str(full_from or previous)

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
            if not refresh and old.index.max().date() >= session and ticker not in patches:
                plan.cached.append(ticker)
                continue
            plan.stored[ticker] = old
            plan.incremental[old.index[-min(REFETCH_ROWS, len(old))].date()].append(ticker)
        return plan

    def _chunks(self, tickers: list[str], start) -> Iterable[BatchChunk]:
        """Downloader chunks; a downloader without iter_batches gives one chunk."""
        if hasattr(self.downloader, "iter_batches"):
            yield from self.downloader.iter_batches(tickers, start=start, chunk_size=self.chunk_size)
            return
        results = self.downloader.download_batch(tickers, start=start, chunk_size=self.chunk_size)
        yield BatchChunk(tickers=list(tickers), results=results,
                         reasons={t: "No Yahoo data" for t in tickers if t not in results})

    def update(self, symbols: Iterable[str], progress=None, refresh: bool = False,
               plan: "UpdatePlan | None" = None,
               listing_dates: dict[str, dt.date] | None = None) -> dict:
        """Bring each symbol's file up to the latest completed session.

        Existing files: download from the 5th-last stored date onward and
        merge (fresh Yahoo rows win). If any overlapping close moved by more
        than 2%, Yahoo has re-adjusted the history (split/bonus): the file is
        replaced by a full download. Missing files: full download from
        ``history_start``. Files already at the latest completed session are
        "cached" and not downloaded at all (``refresh=True`` re-fetches them).

        ``progress.advance(n, status)`` (see pa_scanner.progress) hears about
        every symbol once: cached, ok, skipped (fresh unavailable marker) or
        failed. Each chunk is saved as soon as it arrives, so an interrupted
        update keeps what it already downloaded.
        """
        started = time.monotonic()
        plan = plan or self.plan(symbols, refresh=refresh, listing_dates=listing_dates)
        session = plan.session
        patches = self._load_patches()
        meta = self.load_meta()
        progress = progress or _NoProgress()
        LOGGER.info(
            "Update to %s: %d symbols, %d already up to date, %d incremental, %d full",
            session, len(plan.tickers), len(plan.cached), plan.todo - len(plan.full), len(plan.full),
        )
        progress.advance(len(plan.cached), "cached")

        updated: list[str] = []
        rebuilt: list[str] = []
        downloaded_full: list[str] = []
        backfilled: list[str] = []
        failed: dict[str, str] = {}
        skipped: dict[str, str] = {}

        def fresh_rows(ticker: str, part: BatchChunk):
            if ticker not in part.results:
                failed[ticker] = part.reasons.get(ticker, "No Yahoo data")
                return None
            fresh, _ = validate(part.results[ticker])
            fresh = self._completed(fresh, session) if fresh is not None else None
            if fresh is None or fresh.empty:
                failed[ticker] = f"no valid rows up to {session}"
                return None
            return fresh

        def skip(part: BatchChunk) -> None:
            skipped.update(part.skipped)
            progress.advance(len(part.skipped), "skipped")

        interrupted = False
        try:
            for start, group in sorted(plan.incremental.items()):
                for part in self._chunks(group, start):
                    skip(part)
                    for ticker in part.tickers:
                        fresh = fresh_rows(ticker, part)
                        if fresh is None:
                            progress.advance(1, "failed")
                            continue
                        old = plan.stored.pop(ticker)
                        patched = {pd.Timestamp(d) for d in patches.get(ticker, [])}
                        overlap = old.index.intersection(fresh.index).difference(
                            pd.DatetimeIndex(sorted(patched)))
                        if len(overlap):
                            change = (fresh.loc[overlap, "Close"] / old.loc[overlap, "Close"] - 1).abs().max()
                            if change > BREAK_THRESHOLD:
                                LOGGER.info("%s: close moved %.1f%% on stored dates; re-downloading in full",
                                            ticker, change * 100)
                                rebuilt.append(ticker)          # counted when the full download ends
                                continue
                        merged = pd.concat([old.loc[~old.index.isin(fresh.index)], fresh]).sort_index()
                        merged, _ = validate(merged)
                        atomic_parquet(merged, self.path(ticker))
                        self._record(meta, ticker, "yahoo", merged, len(merged) - len(old))
                        if ticker in patches:
                            covered = {d.date().isoformat() for d in fresh.index}
                            patches[ticker] = [d for d in patches[ticker] if d not in covered]
                        updated.append(ticker)
                        progress.advance(1, "ok")

            if rebuilt:
                LOGGER.info("Re-downloading %d symbols after adjustment breaks", len(rebuilt))
            whole = plan.full + plan.backfill + rebuilt
            backfill = set(plan.backfill)
            if whole:
                for part in self._chunks(whole, self.history_start):
                    skip(part)
                    for ticker in part.tickers:
                        fresh = fresh_rows(ticker, part)
                        if fresh is None:
                            progress.advance(1, "failed")
                            continue
                        atomic_parquet(fresh, self.path(ticker))
                        self._record(meta, ticker, "yahoo", fresh, len(fresh), full_from=self.history_start)
                        patches.pop(ticker, None)
                        downloaded_full.append(ticker)
                        if ticker in backfill:
                            backfilled.append(ticker)
                        progress.advance(1, "backfilled" if ticker in backfill else "ok")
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
                "failed": sorted(failed),
                "failed_reasons": dict(sorted(failed.items())),
                "skipped": dict(sorted(skipped.items())),
                "interrupted": interrupted,
                "seconds": round(elapsed, 1),
            }
            LOGGER.info(
                "Done in %.1fs: %d updated, %d full, %d rebuilt, %d up to date, %d failed, %d skipped",
                elapsed, summary["updated"], summary["full_downloads"], len(rebuilt),
                summary["up_to_date"], len(failed), len(skipped),
            )
        return summary

    # ---- NSE EOD patch -------------------------------------------------------

    @property
    def nse_provider(self):
        if self._nse_provider is None:
            from pa_scanner.data.nse_eod import NSEOfficialEODProvider

            self._nse_provider = NSEOfficialEODProvider()
        return self._nse_provider

    def patch_latest_from_nse_eod(self, symbols: Iterable[str]) -> dict:
        """Append the latest completed session from the NSE bhavcopy where Yahoo lacks it.

        Only when the stored file ends exactly one session earlier (no gaps
        are bridged). Patched dates go to nse_eod_patches.json so the next
        ``update`` replaces them with Yahoo's adjusted rows. Indices are not
        in the bhavcopy and are skipped.
        """
        session = latest_completed_session(self.clock())
        previous = previous_nse_session(session)
        patches = self._load_patches()
        meta = self.load_meta()
        result: dict[str, list[str]] = defaultdict(list)
        for ticker in dict.fromkeys(self.ticker(s) for s in symbols):
            old = self._read_raw(ticker)
            if ticker.startswith("^") or not ticker.endswith(".NS") or old is None:
                result["skipped"].append(ticker)
                continue
            last = old.index.max().date()
            if last >= session:
                result["already_current"].append(ticker)
                continue
            if last != previous:
                result["gap"].append(ticker)
                continue
            record = self.nse_provider.get(resolve_symbol_identity(ticker), session)
            if record is None:
                result["not_in_bhavcopy"].append(ticker)
                continue
            row = pd.DataFrame([record.as_ohlcv_row()], index=pd.DatetimeIndex([pd.Timestamp(session)]))
            merged, _ = validate(pd.concat([old, row]))
            atomic_parquet(merged, self.path(ticker))
            self._record(meta, ticker, "nse_eod", merged, len(merged) - len(old))
            patches.setdefault(ticker, []).append(session.isoformat())
            result["patched"].append(ticker)
        self._save_patches(patches)
        if result.get("patched"):
            self._save_meta(meta)
        LOGGER.info(
            "NSE EOD patch for %s: %s", session,
            ", ".join(f"{k} {len(v)}" for k, v in result.items()) or "nothing to do",
        )
        return dict(result)


def main(argv: list[str] | None = None) -> None:
    from pa_scanner.data.universe import load_universe

    parser = argparse.ArgumentParser(description="Update the local daily history store.")
    parser.add_argument("--universe", default="nifty500")
    parser.add_argument("--benchmark", default="^NSEI")
    parser.add_argument("--patch-nse", action="store_true", help="fill the latest session from the NSE bhavcopy")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    symbols = [args.benchmark, *load_universe(args.universe)]
    store = DailyStore()
    print(json.dumps(store.update(symbols), indent=2))
    if args.patch_nse:
        print(json.dumps(store.patch_latest_from_nse_eod(symbols), indent=2))


if __name__ == "__main__":
    main()
