"""Yahoo Finance daily OHLCV downloader.

Built from ParquetMarketDataLoader._download_frame, _clean_ohlcv,
_corporate_actions and the unavailable-marker helpers in AI Chart Scanner's
data_fetcher.py. Changes from the original: the history window is a ``start``
date (default 2017-01-01) instead of period="2y", and prices use
auto_adjust=True (split- and dividend-adjusted, the same basis as
data/research_history) so all stored history shares one adjustment basis.

``end`` is EXCLUSIVE in yf.download: to get the bar of session D ask for
end = D + 1 day. Asking with no end during market hours also returns the
live, unfinished row of today.

Unavailable markers (data/yahoo_unavailable/<ticker>.txt, skipped for 24 h)
are written only when Yahoo ANSWERED and had no data for the ticker. A
network error, a rate limit (YFRateLimitError, HTTP 429, "Too Many
Requests") or a chunk that came back empty as a whole is TRANSIENT: no
marker, and the caller may retry (BatchChunk.transient). yf.download does not
raise for one ticker's failure inside a batch, it only logs it; _yf_errors
collects those log lines per ticker.
"""

from __future__ import annotations

import datetime as dt
import contextlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

from pa_scanner import DATA_DIR

LOGGER = logging.getLogger(__name__)
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

DEFAULT_START = "2017-01-01"
OHLCV = ["Open", "High", "Low", "Close", "Volume"]
ADJUSTMENT_BASIS = "YAHOO_AUTO_ADJUST_TRUE"
NO_DATA = "No Yahoo data"
# A failure whose text matches this is a network / rate-limit problem, never "no data".
_TRANSIENT = re.compile(
    r"rate.?limit|too many requests|\b429\b|time[d ]?out|connection|network|curl|ssl|temporar"
    r"|\b50[0234]\b|reset by peer|remote end closed|max retries|name resolution|unreachable",
    re.IGNORECASE,
)


def is_transient(reason: str) -> bool:
    """True if ``reason`` is a network / rate-limit failure (retry later, no marker)."""
    return bool(_TRANSIENT.search(str(reason)))


@contextlib.contextmanager
def _yf_errors():
    """Collect yfinance's per-ticker download errors as {TICKER: message}.

    yf.download logs "['A.NS', 'B.NS']: YFRateLimitError(...)" on the "yfinance"
    logger instead of raising. The logger is raised to ERROR and detached from the
    root logger for the call, so nothing is printed.
    """
    logger = logging.getLogger("yfinance")
    found: dict[str, str] = {}

    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            match = re.match(r"\s*\[(.*?)\]:\s*(.*)", record.getMessage(), re.S)
            if match:
                for ticker in re.findall(r"'([^']+)'", match.group(1)):
                    found[ticker.upper()] = match.group(2).strip()

    handler = _Collect(level=logging.ERROR)
    level, propagate = logger.level, logger.propagate
    logger.addHandler(handler)
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    try:
        yield found
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        logger.propagate = propagate


@dataclass
class BatchChunk:
    """One yf.download chunk: ``results`` for the tickers that returned data,
    ``reasons`` for those that did not, ``transient`` for the subset of those that
    failed on a network / rate-limit error (no marker written, worth a retry),
    ``skipped`` for tickers not asked for because of a fresh unavailable marker
    (ticker -> reason)."""
    tickers: list[str]
    results: dict[str, pd.DataFrame] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    transient: dict[str, str] = field(default_factory=dict)


class YahooDownloader:
    """Download one symbol's daily bars; remember symbols Yahoo has no data for."""

    def __init__(
        self,
        unavailable_dir: str | Path = DATA_DIR / "yahoo_unavailable",
        force: bool = False,
        retry_hours: float = 24,
    ) -> None:
        self.unavailable_dir = Path(unavailable_dir)
        self.unavailable_dir.mkdir(parents=True, exist_ok=True)
        # force=True ignores unavailable markers (the old REFRESH_CACHE_EVERY_RUN).
        self.force = force
        self.retry_hours = retry_hours

    # ---- unavailable markers -------------------------------------------------

    def _unavailable_path(self, symbol: str) -> Path:
        safe_name = symbol.replace("/", "_")
        return self.unavailable_dir / f"{safe_name}.txt"

    def _recently_unavailable(self, symbol: str) -> bool:
        """Avoid repeatedly asking Yahoo for the same unavailable symbol each run."""
        marker = self._unavailable_path(symbol)
        return marker.exists() and (time.time() - marker.stat().st_mtime) < self.retry_hours * 3600

    def _mark_unavailable(self, symbol: str, reason: str = NO_DATA) -> None:
        """Only for "Yahoo answered and has no data"; never for a transient failure."""
        if is_transient(reason):
            return
        try:
            self._unavailable_path(symbol).write_text(reason[:500])
        except OSError:
            pass

    def unavailable_reason(self, symbol: str) -> str:
        """Why the symbol is being skipped, from its marker (for reports)."""
        marker = self._unavailable_path(symbol)
        try:
            text = marker.read_text().strip() or "No Yahoo data"
            hours = (time.time() - marker.stat().st_mtime) / 3600
        except OSError:
            return "No Yahoo data"
        return f"{text} (marked {hours:.0f}h ago, retried after {self.retry_hours:g}h)"

    def _clear_unavailable(self, symbol: str) -> None:
        try:
            self._unavailable_path(symbol).unlink(missing_ok=True)
        except OSError:
            pass

    # ---- frame helpers -------------------------------------------------------

    @staticmethod
    def _corporate_actions(frame: pd.DataFrame) -> list[dict[str, object]]:
        """Extract Yahoo split metadata without treating ordinary gaps as splits."""
        if "Stock Splits" not in frame.columns:
            return []
        splits = pd.to_numeric(frame["Stock Splits"], errors="coerce").fillna(0)
        return [
            {"date": pd.Timestamp(index).date().isoformat(), "split": float(value)}
            for index, value in splits.items()
            if float(value) not in (0.0, 1.0)
        ]

    @staticmethod
    def _clean_ohlcv(frame: pd.DataFrame) -> pd.DataFrame:
        """Discard partial Yahoo rows so the last bar is always usable.

        Yahoo can publish a dated row whose OHLCV values are all NaN. Keeping
        that row makes downstream ``iloc[-1]`` reads look like a zero price.
        """
        if not set(OHLCV).issubset(frame.columns):
            return frame.iloc[0:0].copy()
        cleaned = frame.copy()
        cleaned[OHLCV] = cleaned[OHLCV].apply(pd.to_numeric, errors="coerce")
        cleaned = cleaned.replace([np.inf, -np.inf], np.nan).dropna(subset=OHLCV)
        return cleaned[~cleaned.index.duplicated(keep="last")].sort_index()

    # ---- download ------------------------------------------------------------

    def download(
        self,
        symbol: str,
        start: str | dt.date = DEFAULT_START,
        end: str | dt.date | None = None,
    ) -> pd.DataFrame | None:
        """Daily OHLCV for a Yahoo ticker (e.g. RELIANCE.NS, ^NSEI), or None.

        Returns columns Open, High, Low, Close, Volume with a tz-naive
        DatetimeIndex, sorted and de-duplicated. Splits are in
        ``attrs["corporate_actions"]``.
        """
        if not self.force and self._recently_unavailable(symbol):
            return None
        cleaned, reason, transient = None, NO_DATA, False
        for attempt in range(2):
            cleaned, reason, transient = self.fetch(symbol, start, end)
            if cleaned is not None:
                return cleaned
            if attempt == 0:
                time.sleep(0.25)
        if not transient:
            self._mark_unavailable(symbol, reason)
        return None

    def fetch(
        self,
        symbol: str,
        start: str | dt.date = DEFAULT_START,
        end: str | dt.date | None = None,
    ) -> tuple[pd.DataFrame | None, str, bool]:
        """ONE yf.download request for one ticker: (clean frame or None, reason, transient).

        Writes no unavailable marker (clears one on success): the caller decides.
        """
        try:
            with _yf_errors() as errors:
                frame = yf.download(
                    symbol,
                    start=str(start),
                    end=str(end) if end is not None else None,
                    interval="1d",
                    progress=False,
                    threads=False,
                    auto_adjust=True,
                    actions=True,
                )
        except Exception as exc:
            LOGGER.debug("Failed to fetch yfinance data for %s: %s", symbol, exc)
            return None, f"{type(exc).__name__}: {exc}", True
        error = errors.get(symbol.upper(), "")
        if frame is None or frame.empty:
            reason = error or NO_DATA
            return None, reason, is_transient(reason)
        if isinstance(frame.columns, pd.MultiIndex):
            frame.columns = frame.columns.droplevel(1)
        cleaned, reason = self._finish(frame)
        if cleaned is None:
            reason = error or reason
            return None, reason, is_transient(reason)
        self._clear_unavailable(symbol)
        return cleaned, "", False

    def _finish(self, frame: pd.DataFrame) -> tuple[pd.DataFrame | None, str]:
        """Single-level Yahoo frame -> clean OHLCV with attrs, or (None, reason)."""
        actions = self._corporate_actions(frame)
        if not set(OHLCV).issubset(frame.columns):
            return None, "Missing OHLCV columns"
        frame = self._clean_ohlcv(frame[OHLCV].copy())
        if frame.empty:
            return None, "No complete OHLCV rows"
        if getattr(frame.index, "tz", None) is not None:
            frame.index = frame.index.tz_localize(None)
        frame.columns.name = None
        frame.attrs["corporate_actions"] = actions
        frame.attrs["corporate_action_fingerprint"] = json.dumps(actions, sort_keys=True, separators=(",", ":"))
        frame.attrs["history_adjustment_basis"] = ADJUSTMENT_BASIS
        return frame, ""

    @staticmethod
    def _split_batch(raw: pd.DataFrame | None, tickers: list[str]) -> dict[str, pd.DataFrame]:
        """Split a multi-ticker yf.download result into one frame per ticker."""
        if raw is None or raw.empty:
            return {}
        if not isinstance(raw.columns, pd.MultiIndex):
            return {tickers[0]: raw} if len(tickers) == 1 else {}
        for level in range(raw.columns.nlevels):
            present = set(raw.columns.get_level_values(level))
            if present & set(tickers):
                return {
                    ticker: raw.xs(ticker, axis=1, level=level).dropna(how="all")
                    for ticker in tickers
                    if ticker in present
                }
        return {}

    def iter_batches(
        self,
        symbols: list[str],
        start: str | dt.date = DEFAULT_START,
        end: str | dt.date | None = None,
        chunk_size: int = 50,
        retries: int = 3,
        backoff_seconds: float = 2.0,
        markers: bool = True,
    ):
        """Download many tickers, ``chunk_size`` per yf.download call, yielding a
        BatchChunk after each chunk (so callers can save and report as they go).

        ``markers=False`` (an update of stored files, a window of a few days): no
        unavailable marker is read or written. "No data" for a short recent window
        is not "no data at all".

        Tickers with a fresh unavailable marker are not asked for: they come
        first, in a BatchChunk with no tickers and only ``skipped``.
        Each chunk gets up to ``retries`` attempts; later attempts ask only for
        the tickers still missing and wait backoff_seconds * 2**(attempt-1).
        A ticker still empty after the last attempt gets an unavailable marker
        (skipped for ``retry_hours``) only if that attempt's failure was "no
        data"; a transient failure (exception, rate limit, network, or the whole
        request empty with no error for the ticker) goes to BatchChunk.transient.
        """
        wanted = list(dict.fromkeys(symbols))
        skipped = {s: self.unavailable_reason(s) for s in wanted
                   if markers and not self.force and self._recently_unavailable(s)}
        if skipped:
            yield BatchChunk(tickers=[], skipped=skipped)
        todo = [s for s in wanted if s not in skipped]
        for offset in range(0, len(todo), chunk_size):
            chunk = todo[offset:offset + chunk_size]
            pending = list(chunk)
            results: dict[str, pd.DataFrame] = {}
            reasons = {ticker: NO_DATA for ticker in chunk}
            transient: set[str] = set()
            for attempt in range(retries):
                if not pending:
                    break
                if attempt:
                    time.sleep(backoff_seconds * 2 ** (attempt - 1))
                try:
                    with _yf_errors() as errors:
                        raw = yf.download(
                            pending,
                            start=str(start),
                            end=str(end) if end is not None else None,
                            interval="1d",
                            group_by="ticker",
                            auto_adjust=True,
                            actions=True,
                            progress=False,
                            threads=True,
                        )
                except Exception as exc:
                    LOGGER.debug("Batch download failed (attempt %s): %s", attempt + 1, exc)
                    for ticker in pending:
                        reasons[ticker] = f"{type(exc).__name__}: {exc}"
                    transient = set(pending)
                    continue
                parts = self._split_batch(raw, pending)
                # Nothing at all for several tickers and no error for them: the request
                # failed as a whole (throttled), not "these symbols have no data".
                whole_empty = len(pending) > 1 and not any(
                    not frame.dropna(how="all").empty for frame in parts.values())
                transient = set()
                for ticker in pending:
                    cleaned, reason = (self._finish(parts[ticker]) if ticker in parts
                                       else (None, NO_DATA))
                    if cleaned is not None:
                        results[ticker] = cleaned
                        self._clear_unavailable(ticker)
                        continue
                    error = errors.get(ticker.upper(), "")
                    reasons[ticker] = error or reason
                    if is_transient(reasons[ticker]) or (whole_empty and not error):
                        transient.add(ticker)
                pending = [ticker for ticker in pending if ticker not in results]
            for ticker in pending:
                if markers and ticker not in transient:
                    self._mark_unavailable(ticker, reasons[ticker])
            yield BatchChunk(tickers=chunk, results=results,
                             reasons={t: reasons[t] for t in pending},
                             transient={t: reasons[t] for t in pending if t in transient})

    def download_batch(
        self,
        symbols: list[str],
        start: str | dt.date = DEFAULT_START,
        end: str | dt.date | None = None,
        chunk_size: int = 50,
        retries: int = 3,
        backoff_seconds: float = 2.0,
        on_chunk=None,
    ) -> dict[str, pd.DataFrame]:
        """All of iter_batches at once: {ticker: frame} for the tickers with data.
        ``on_chunk(n)`` is called after each chunk with the number of tickers it covered."""
        results: dict[str, pd.DataFrame] = {}
        for part in self.iter_batches(symbols, start, end, chunk_size, retries, backoff_seconds):
            results.update(part.results)
            if on_chunk is not None and part.tickers:
                on_chunk(len(part.tickers))
        return results
