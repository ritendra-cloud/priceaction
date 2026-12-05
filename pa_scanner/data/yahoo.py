"""Yahoo Finance daily OHLCV downloader.

Built from ParquetMarketDataLoader._download_frame, _clean_ohlcv,
_corporate_actions and the unavailable-marker helpers in AI Chart Scanner's
data_fetcher.py. Changes from the original: the history window is a ``start``
date (default 2017-01-01) instead of period="2y", and prices use
auto_adjust=True (split- and dividend-adjusted, the same basis as
data/research_history) so all stored history shares one adjustment basis.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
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

    def _mark_unavailable(self, symbol: str, reason: str = "No Yahoo data") -> None:
        try:
            self._unavailable_path(symbol).write_text(reason[:500])
        except OSError:
            pass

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
        frame = None
        last_error = "No Yahoo data"
        for attempt in range(2):
            try:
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
                if frame is not None and not frame.empty:
                    break
            except Exception as exc:
                last_error = str(exc)
                LOGGER.debug("Failed to fetch yfinance data for %s (attempt %s): %s", symbol, attempt + 1, exc)
            if attempt == 0:
                time.sleep(0.25)
        if frame is None or frame.empty:
            self._mark_unavailable(symbol, last_error)
            return None
        if isinstance(frame.columns, pd.MultiIndex):
            frame.columns = frame.columns.droplevel(1)
        actions = self._corporate_actions(frame)
        if not set(OHLCV).issubset(frame.columns):
            self._mark_unavailable(symbol, "Missing OHLCV columns")
            return None
        self._clear_unavailable(symbol)
        frame = self._clean_ohlcv(frame[OHLCV].copy())
        if frame.empty:
            self._mark_unavailable(symbol, "No complete OHLCV rows")
            return None
        if getattr(frame.index, "tz", None) is not None:
            frame.index = frame.index.tz_localize(None)
        frame.columns.name = None
        frame.attrs["corporate_actions"] = actions
        frame.attrs["corporate_action_fingerprint"] = json.dumps(actions, sort_keys=True, separators=(",", ":"))
        frame.attrs["history_adjustment_basis"] = ADJUSTMENT_BASIS
        return frame
