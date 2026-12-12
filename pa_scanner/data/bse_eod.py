"""Official BSE end-of-day bars from the UDiFF equity bhavcopy.

The BSE twin of nse_eod.py, for the stocks held as .BO tickers (curated
BSE-only names): Yahoo's .BO bars lag, and its latest .BO row often comes
without a close. One file per session is downloaded, cached as parquet in
data/bse_eod/, and shared by every lookup. A .BO ticker is matched on its BSE
scrip code when the name is numeric (544516.BO) and on the BSE symbol
otherwise (ASMTEC.BO). Prices are RAW; ``prev_close`` (PrvsClsgPric) lets
DailyStore check the row against the stored close (no patch when they differ
by more than 2%: a corporate action), exactly as for the NSE bhavcopy.

BSE posts the file in the evening; before that the URL answers 404
(``not_published``).
"""

from __future__ import annotations

import datetime as dt
import io
import math
import threading
from pathlib import Path
from typing import Final

import pandas as pd
import requests

from pa_scanner import DATA_DIR
from pa_scanner.data.nse_eod import CanonicalOHLCVRecord, validate_record

BSE_UDIFF_URL: Final[str] = (
    "https://www.bseindia.com/download/BhavCopy/Equity/"
    "BhavCopy_BSE_CM_0_0_0_{session}_F_0000.CSV"
)
COLUMNS: Final[tuple[str, ...]] = ("code", "symbol", "series", "name", "session", "open", "high", "low",
                                   "close", "volume", "prev_close")


def base_name(ticker: str) -> str:
    """ASMTEC.BO -> ASMTEC; 544516.BO -> 544516."""
    t = str(ticker or "").strip().upper()
    return t[:-3] if t.endswith(".BO") else t


class BSEOfficialEODProvider:
    """Fetch and cache one BSE UDiFF equity bhavcopy per session."""

    def __init__(self, cache_dir: str | Path = DATA_DIR, session: requests.Session | None = None) -> None:
        self.cache_dir = Path(cache_dir) / "bse_eod"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.http = session or requests.Session()
        self._lock = threading.Lock()
        self._loaded_session: dt.date | None = None
        self._by_code: dict[str, CanonicalOHLCVRecord] = {}
        self._by_symbol: dict[str, CanonicalOHLCVRecord] = {}
        self.last_fetch_status = "NOT_ATTEMPTED"
        self.last_error = ""
        self.last_http_status: int | None = None

    @property
    def not_published(self) -> bool:
        """The last download got 404: BSE has not posted that day's file (yet)."""
        return self.last_fetch_status == "FAILED" and self.last_http_status == 404

    def _cache_path(self, session: dt.date) -> Path:
        return self.cache_dir / f"{session.isoformat()}.parquet"

    def load_session(self, session: dt.date) -> dict[str, CanonicalOHLCVRecord]:
        """{scrip code: record} for ``session`` ({} if the file cannot be had)."""
        with self._lock:
            if self._loaded_session == session:
                return self._by_code
            path = self._cache_path(session)
            frame = None
            try:
                if path.exists():
                    frame = pd.read_parquet(path)
                    self.last_fetch_status = "CACHE_HIT"
            except Exception as exc:
                self.last_error = f"invalid session cache: {exc}"
                frame = None
            if frame is None:
                self.last_http_status = None
                try:
                    response = self.http.get(
                        BSE_UDIFF_URL.format(session=session.strftime("%Y%m%d")),
                        headers={"User-Agent": "Mozilla/5.0 (compatible; PAScanner/1.0)",
                                 "Accept": "text/csv,*/*", "Referer": "https://www.bseindia.com/"},
                        timeout=30,
                    )
                    self.last_http_status = getattr(response, "status_code", None)
                    response.raise_for_status()
                    frame = self.parse_udiff_csv(response.content, session)
                    if frame.empty:
                        raise ValueError("BSE bhavcopy contained no valid equity rows")
                    frame.to_parquet(path, index=False)
                    self.last_fetch_status = "DOWNLOADED"
                except Exception as exc:
                    self._by_code, self._by_symbol = {}, {}
                    self._loaded_session = session
                    self.last_fetch_status = "FAILED"
                    self.last_error = str(exc)
                    return self._by_code
            self._by_code, self._by_symbol = self._records(frame, session)
            self._loaded_session = session
            self.last_error = ""
            return self._by_code

    def get(self, ticker: str, session: dt.date) -> CanonicalOHLCVRecord | None:
        """The row of a .BO ticker: by scrip code (numeric name) or by BSE symbol."""
        if not str(ticker).upper().endswith(".BO"):
            return None
        self.load_session(session)
        name = base_name(ticker)
        return self._by_code.get(name) if name.isdigit() else self._by_symbol.get(name)

    @staticmethod
    def parse_udiff_csv(payload: bytes, expected_session: dt.date) -> pd.DataFrame:
        """The equity rows (CM / BSE / STK) of one UDiFF file, lower-case columns (COLUMNS)."""
        raw = pd.read_csv(io.BytesIO(payload), dtype=str)
        required = {"TradDt", "Sgmt", "Src", "FinInstrmTp", "FinInstrmId", "TckrSymb", "SctySrs",
                    "OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol"}
        missing = required - set(raw.columns)
        if missing:
            raise ValueError(f"BSE UDiFF report missing columns: {sorted(missing)}")
        frame = raw.loc[
            raw["Sgmt"].astype(str).str.upper().eq("CM")
            & raw["Src"].astype(str).str.upper().eq("BSE")
            & raw["FinInstrmTp"].astype(str).str.upper().eq("STK")
        ]
        number = lambda c: pd.to_numeric(frame[c], errors="coerce") if c in frame.columns else math.nan  # noqa: E731
        out = pd.DataFrame({
            "code": frame["FinInstrmId"].astype(str).str.strip(),
            "symbol": frame["TckrSymb"].astype(str).str.strip().str.upper(),
            "series": frame["SctySrs"].astype(str).str.strip().str.upper(),
            "name": frame["FinInstrmNm"].astype(str).str.strip() if "FinInstrmNm" in frame.columns else "",
            "session": pd.to_datetime(frame["TradDt"], errors="coerce").dt.date,
            "open": number("OpnPric"), "high": number("HghPric"), "low": number("LwPric"),
            "close": number("ClsPric"), "volume": number("TtlTradgVol"), "prev_close": number("PrvsClsgPric"),
        })
        out = out.loc[out["session"].eq(expected_session)].dropna(
            subset=["code", "symbol", "open", "high", "low", "close", "volume"])
        return out.drop_duplicates("code", keep="last").reset_index(drop=True)

    @staticmethod
    def _records(frame: pd.DataFrame, session: dt.date
                 ) -> tuple[dict[str, CanonicalOHLCVRecord], dict[str, CanonicalOHLCVRecord]]:
        by_code: dict[str, CanonicalOHLCVRecord] = {}
        by_symbol: dict[str, CanonicalOHLCVRecord] = {}
        for row in frame.to_dict("records"):
            try:
                record = CanonicalOHLCVRecord(
                    symbol=str(row["symbol"]).upper(), exchange="BSE",
                    session=pd.Timestamp(row["session"]).date(),
                    open=float(row["open"]), high=float(row["high"]), low=float(row["low"]),
                    close=float(row["close"]), volume=float(row["volume"]), source="BSE_EOD",
                    adjustment_state="RAW", fetched_at="", series=str(row.get("series") or ""),
                    prev_close=float(row.get("prev_close", math.nan)),
                )
            except (KeyError, TypeError, ValueError):
                continue
            if validate_record(record, session):
                by_code[str(row["code"])] = record
                by_symbol[record.symbol] = record
        return by_code, by_symbol
