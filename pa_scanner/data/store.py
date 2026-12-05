"""DailyStore: the local daily-bar history in data/research_history/.

Files (Yahoo column names, split/dividend adjusted, auto_adjust=True):
    equities/<SYM>.NS.parquet     one file per stock
    benchmark/^NSEI.parquet       indices
    nse_eod_patches.json          dates appended from the NSE bhavcopy (raw
                                  prices), replaced by Yahoo on the next update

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
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.data.calendar import latest_completed_session, previous_nse_session
from pa_scanner.data.history import atomic_parquet, validate
from pa_scanner.data.ohlc import normalize_ohlc
from pa_scanner.data.symbols import normalize_market_symbol, resolve_symbol_identity
from pa_scanner.data.yahoo import DEFAULT_START, YahooDownloader

LOGGER = logging.getLogger(__name__)

REFETCH_ROWS = 5            # re-download the last 5 stored days to pick up corrections
BREAK_THRESHOLD = 0.02      # stored vs fresh close differs by >2% => new split/bonus
PATCH_FILE = "nse_eod_patches.json"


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

    def update(self, symbols: Iterable[str]) -> dict:
        """Bring each symbol's file up to the latest completed session.

        Existing files: download from the 5th-last stored date onward and
        merge (fresh Yahoo rows win). If any overlapping close moved by more
        than 2%, Yahoo has re-adjusted the history (split/bonus): the file is
        replaced by a full download. Missing files: full download from
        ``history_start``. Files already at the latest completed session are
        not downloaded at all.
        """
        started = time.monotonic()
        session = latest_completed_session(self.clock())
        patches = self._load_patches()
        tickers = list(dict.fromkeys(self.ticker(s) for s in symbols if str(s).strip()))

        stored: dict[str, pd.DataFrame] = {}
        full: list[str] = []
        incremental: dict[dt.date, list[str]] = defaultdict(list)
        up_to_date: list[str] = []
        for ticker in tickers:
            old = self._read_raw(ticker)
            if old is None:
                full.append(ticker)
                continue
            if old.index.max().date() >= session and ticker not in patches:
                up_to_date.append(ticker)
                continue
            stored[ticker] = old
            incremental[old.index[-min(REFETCH_ROWS, len(old))].date()].append(ticker)

        total = len(tickers) - len(up_to_date)
        LOGGER.info(
            "Update to %s: %d symbols, %d already up to date, %d incremental, %d full",
            session, len(tickers), len(up_to_date), total - len(full), len(full),
        )
        done = 0

        def progress(n: int) -> None:
            nonlocal done
            done += n
            LOGGER.info("%d/%d updated", done, total)

        updated: list[str] = []
        failed: list[str] = []
        rebuilt: list[str] = []
        for start, group in sorted(incremental.items()):
            fresh_by_ticker = self.downloader.download_batch(
                group, start=start, chunk_size=self.chunk_size, on_chunk=progress,
            )
            for ticker in group:
                fresh, _ = validate(fresh_by_ticker.get(ticker))
                fresh = self._completed(fresh, session) if fresh is not None else None
                if fresh is None or fresh.empty:
                    failed.append(ticker)
                    continue
                old = stored[ticker]
                patched = {pd.Timestamp(d) for d in patches.get(ticker, [])}
                overlap = old.index.intersection(fresh.index).difference(pd.DatetimeIndex(sorted(patched)))
                if len(overlap):
                    change = (fresh.loc[overlap, "Close"] / old.loc[overlap, "Close"] - 1).abs().max()
                    if change > BREAK_THRESHOLD:
                        LOGGER.info("%s: close moved %.1f%% on stored dates; re-downloading in full", ticker, change * 100)
                        rebuilt.append(ticker)
                        continue
                merged = pd.concat([old.loc[~old.index.isin(fresh.index)], fresh]).sort_index()
                merged, _ = validate(merged)
                atomic_parquet(merged, self.path(ticker))
                if ticker in patches:
                    covered = {d.date().isoformat() for d in fresh.index}
                    patches[ticker] = [d for d in patches[ticker] if d not in covered]
                updated.append(ticker)

        downloaded_full: list[str] = []
        if rebuilt:
            LOGGER.info("Re-downloading %d symbols after adjustment breaks", len(rebuilt))
        # Rebuilt symbols were already counted in the progress total.
        for batch, on_chunk in ((full, progress), (rebuilt, None)):
            if not batch:
                continue
            fresh_by_ticker = self.downloader.download_batch(
                batch, start=self.history_start, chunk_size=self.chunk_size, on_chunk=on_chunk,
            )
            for ticker in batch:
                fresh, _ = validate(fresh_by_ticker.get(ticker))
                fresh = self._completed(fresh, session) if fresh is not None else None
                if fresh is None or fresh.empty:
                    failed.append(ticker)
                    continue
                atomic_parquet(fresh, self.path(ticker))
                patches.pop(ticker, None)
                downloaded_full.append(ticker)

        self._save_patches(patches)
        elapsed = time.monotonic() - started
        summary = {
            "session": session.isoformat(),
            "requested": len(tickers),
            "up_to_date": len(up_to_date),
            "updated": len(updated),
            "full_downloads": len([t for t in downloaded_full if t in full]),
            "rebuilt_after_break": rebuilt,
            "failed": sorted(set(failed)),
            "seconds": round(elapsed, 1),
        }
        LOGGER.info(
            "Done in %.1fs: %d updated, %d full, %d rebuilt, %d up to date, %d failed",
            elapsed, summary["updated"], summary["full_downloads"], len(rebuilt),
            summary["up_to_date"], len(summary["failed"]),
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
            patches.setdefault(ticker, []).append(session.isoformat())
            result["patched"].append(ticker)
        self._save_patches(patches)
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
