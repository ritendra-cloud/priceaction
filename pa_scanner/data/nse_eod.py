"""Official NSE end-of-day bars from the UDiFF common bhavcopy.

Copied from canonical_eod.py of AI Chart Scanner without the Kite/Zerodha
provider. One report per session is downloaded, cached as parquet, and
shared by every symbol lookup. Prices are RAW (not adjusted for corporate
actions); callers merge a session row onto adjusted history. ``prev_close``
(UDiFF PrvsClsgPric) is NSE's previous close, for checking that the raw row
fits the stored (adjusted) history: DailyStore refuses the row when they
differ by more than 2% (a corporate action).

NSE posts the day's file in the evening; before that the URL answers 404
(``not_published``).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import math
import threading
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

import pandas as pd
import requests

from pa_scanner import DATA_DIR
from pa_scanner.data.symbols import SymbolIdentity

NSE_UDIFF_URL: Final[str] = (
    "https://nsearchives.nseindia.com/content/cm/"
    "BhavCopy_NSE_CM_0_0_0_{session}_F_0000.csv.zip"
)
SUPPORTED_EQUITY_SERIES: Final[frozenset[str]] = frozenset({"EQ", "BE", "BZ", "SM", "ST"})
_SERIES_PRIORITY: Final[dict[str, int]] = {"EQ": 0, "BE": 1, "BZ": 2, "SM": 3, "ST": 4}


@dataclass(frozen=True)
class CanonicalOHLCVRecord:
    symbol: str
    exchange: str
    session: dt.date
    open: float
    high: float
    low: float
    close: float
    volume: float
    source: str
    adjustment_state: str
    fetched_at: str
    validation_status: str = "VALID"
    series: str | None = None
    prev_close: float = math.nan

    def as_ohlcv_row(self) -> dict[str, float]:
        return {
            "Open": self.open,
            "High": self.high,
            "Low": self.low,
            "Close": self.close,
            "Volume": self.volume,
        }


def validate_record(record: CanonicalOHLCVRecord, expected_session: dt.date) -> bool:
    values = (record.open, record.high, record.low, record.close, record.volume)
    if record.session != expected_session or not all(pd.notna(value) for value in values):
        return False
    if min(record.open, record.high, record.low, record.close) <= 0 or record.volume < 0:
        return False
    return record.high >= max(record.open, record.close, record.low) and record.low <= min(
        record.open, record.close, record.high
    )


def record_to_json(record: CanonicalOHLCVRecord) -> str:
    payload = asdict(record)
    payload["session"] = record.session.isoformat()
    return json.dumps(payload, sort_keys=True)


class NSEOfficialEODProvider:
    """Fetch and cache one official UDiFF common bhavcopy per NSE session."""

    def __init__(self, cache_dir: str | Path = DATA_DIR, session: requests.Session | None = None) -> None:
        self.cache_dir = Path(cache_dir) / "nse_eod"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.http = session or requests.Session()
        self._lock = threading.Lock()
        self._loaded_session: dt.date | None = None
        self._records: dict[tuple[str, str], CanonicalOHLCVRecord] = {}
        self.last_fetch_status = "NOT_ATTEMPTED"
        self.last_error = ""
        self.last_http_status: int | None = None

    @property
    def not_published(self) -> bool:
        """The last download got 404: NSE has not posted that day's file (yet)."""
        return self.last_fetch_status == "FAILED" and self.last_http_status == 404

    def _cache_path(self, session: dt.date) -> Path:
        return self.cache_dir / f"{session.isoformat()}.parquet"

    def load_session(self, session: dt.date) -> dict[tuple[str, str], CanonicalOHLCVRecord]:
        with self._lock:
            if self._loaded_session == session:
                return self._records
            path = self._cache_path(session)
            try:
                cached = pd.read_parquet(path) if path.exists() else None
                if cached is not None and "prev_close" in cached.columns:   # older caches lack it
                    records = self._records_from_normalized(cached, session)
                    if records:
                        self._records = records
                        self._loaded_session = session
                        self.last_fetch_status = "CACHE_HIT"
                        self.last_error = ""
                        return records
            except Exception as exc:
                self.last_error = f"invalid session cache: {exc}"
            self.last_http_status = None
            try:
                response = self.http.get(
                    NSE_UDIFF_URL.format(session=session.strftime("%Y%m%d")),
                    headers={
                        "User-Agent": "Mozilla/5.0 (compatible; PAScanner/1.0)",
                        "Accept": "application/zip,*/*",
                        "Referer": "https://www.nseindia.com/",
                    },
                    timeout=30,
                )
                self.last_http_status = getattr(response, "status_code", None)
                response.raise_for_status()
                normalized = self.parse_udiff_zip(response.content, session)
                records = self._records_from_normalized(normalized, session)
                if not records:
                    raise ValueError("official report contained no valid equity OHLCV rows")
                normalized.to_parquet(path, index=False)
                self._records = records
                self._loaded_session = session
                self.last_fetch_status = "DOWNLOADED"
                self.last_error = ""
            except Exception as exc:
                self._records = {}
                self._loaded_session = session
                self.last_fetch_status = "FAILED"
                self.last_error = str(exc)
            return self._records

    def get(self, identity: SymbolIdentity, session: dt.date) -> CanonicalOHLCVRecord | None:
        if identity.exchange != "NSE" or not identity.nse_symbol:
            return None
        records = self.load_session(session)
        if identity.series_hint:
            hinted = records.get((identity.nse_symbol, identity.series_hint))
            if hinted is not None:
                return hinted
            # SME securities may move from SM to ST (or back) without changing
            # their exchange symbol; the suffix is only a hint.
        for series in sorted(SUPPORTED_EQUITY_SERIES, key=lambda value: _SERIES_PRIORITY[value]):
            record = records.get((identity.nse_symbol, series))
            if record is not None:
                return record
        return None

    @staticmethod
    def parse_udiff_zip(payload: bytes, expected_session: dt.date) -> pd.DataFrame:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if len(names) != 1:
                raise ValueError("UDiFF archive must contain exactly one CSV")
            raw = pd.read_csv(archive.open(names[0]))
        required = {
            "TradDt", "Sgmt", "Src", "FinInstrmTp", "TckrSymb", "SctySrs",
            "OpnPric", "HghPric", "LwPric", "ClsPric", "TtlTradgVol",
        }
        missing = required - set(raw.columns)
        if missing:
            raise ValueError(f"UDiFF report missing columns: {sorted(missing)}")
        frame = raw.loc[
            raw["Sgmt"].astype(str).str.upper().eq("CM")
            & raw["Src"].astype(str).str.upper().eq("NSE")
            & raw["FinInstrmTp"].astype(str).str.upper().eq("STK")
            & raw["SctySrs"].astype(str).str.upper().isin(SUPPORTED_EQUITY_SERIES)
        ].copy()
        output = pd.DataFrame({
            "symbol": frame["TckrSymb"].astype(str).str.strip().str.upper(),
            "exchange": "NSE",
            "session": pd.to_datetime(frame["TradDt"], errors="coerce").dt.date,
            "open": pd.to_numeric(frame["OpnPric"], errors="coerce"),
            "high": pd.to_numeric(frame["HghPric"], errors="coerce"),
            "low": pd.to_numeric(frame["LwPric"], errors="coerce"),
            "close": pd.to_numeric(frame["ClsPric"], errors="coerce"),
            "volume": pd.to_numeric(frame["TtlTradgVol"], errors="coerce"),
            "prev_close": (pd.to_numeric(frame["PrvsClsgPric"], errors="coerce")
                           if "PrvsClsgPric" in frame.columns else float("nan")),
            "source": "NSE_EOD",
            "adjustment_state": "RAW",
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "validation_status": "VALID",
            "series": frame["SctySrs"].astype(str).str.strip().str.upper(),
        })
        output = output.loc[output["session"].eq(expected_session)].dropna(
            subset=["symbol", "open", "high", "low", "close", "volume"]
        )
        valid = (
            output[["open", "high", "low", "close"]].gt(0).all(axis=1)
            & output["volume"].ge(0)
            & output["high"].ge(output[["open", "low", "close"]].max(axis=1))
            & output["low"].le(output[["open", "high", "close"]].min(axis=1))
        )
        return output.loc[valid].sort_values(["symbol", "series"]).drop_duplicates(
            ["symbol", "series"], keep="last"
        ).reset_index(drop=True)

    @staticmethod
    def _records_from_normalized(
        frame: pd.DataFrame, expected_session: dt.date,
    ) -> dict[tuple[str, str], CanonicalOHLCVRecord]:
        records: dict[tuple[str, str], CanonicalOHLCVRecord] = {}
        for row in frame.to_dict("records"):
            try:
                record = CanonicalOHLCVRecord(
                    symbol=str(row["symbol"]).upper(), exchange="NSE",
                    session=pd.Timestamp(row["session"]).date(),
                    open=float(row["open"]), high=float(row["high"]), low=float(row["low"]),
                    close=float(row["close"]), volume=float(row["volume"]), source="NSE_EOD",
                    adjustment_state="RAW", fetched_at=str(row.get("fetched_at") or ""),
                    validation_status=str(row.get("validation_status") or "VALID"),
                    series=str(row.get("series") or "").upper(),
                    prev_close=float(row.get("prev_close", math.nan)),
                )
            except (KeyError, TypeError, ValueError):
                continue
            if validate_record(record, expected_session) and record.series in SUPPORTED_EQUITY_SERIES:
                records[(record.symbol, record.series)] = record
        return records
