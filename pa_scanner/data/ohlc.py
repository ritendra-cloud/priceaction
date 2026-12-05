"""The OHLC contract used everywhere in pa_scanner.

A contract frame has:
- a tz-naive DatetimeIndex named "date": midnight timestamps, sorted, unique,
  one row per trading day;
- float columns open, high, low, close, volume (lower case, in that order);
- only COMPLETED sessions: a row dated after the latest completed NSE session
  (15:30 IST close + 15 min, see calendar.py) is dropped.

``normalize_ohlc`` turns common inputs into that contract. Column names are
matched case-insensitively and ignoring spaces, dots and underscores, so
Yahoo (Open, High, ...), NSE bhavcopy (OPEN, TOTTRDQTY, OpnPric, TtlTradgVol),
NSE historical equity (CH_TIMESTAMP, CH_OPENING_PRICE, ...) and NSE index
(EOD_TIMESTAMP, EOD_OPEN_INDEX_VAL, ...) all work. Numbers like "1,234.50"
have their commas stripped. Indices have no volume: it is filled with 0.0.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

from pa_scanner.data.calendar import IST, latest_completed_session

COLUMNS = ["open", "high", "low", "close", "volume"]

# Candidate source names per contract field, in priority order, written in
# "key" form: lower case with every non-alphanumeric character removed.
_ALIASES: dict[str, list[str]] = {
    "date": [
        "date", "chtimestamp", "eodtimestamp", "timestamp", "traddt", "tradedate",
        "mtimestamp", "datetime", "time", "index",
    ],
    "open": ["open", "chopeningprice", "eodopenindexval", "openprice", "opnpric", "openindexvalue"],
    "high": ["high", "chtradehighprice", "eodhighindexval", "highprice", "hghpric", "highindexvalue"],
    "low": ["low", "chtradelowprice", "eodlowindexval", "lowprice", "lwpric", "lowindexvalue"],
    "close": [
        "close", "chclosingprice", "eodcloseindexval", "closeprice", "clspric",
        "closingindexvalue", "closeindexvalue",
    ],
    "volume": [
        "volume", "chtottradedqty", "tottrdqty", "ttltradgvol", "sharestraded",
        "totaltradedquantity", "vol",
    ],
}

_ISO_DATE = re.compile(r"^\s*\d{4}-\d{2}-\d{2}")


def _key(name: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _read(obj: Any) -> pd.DataFrame:
    """Turn a DataFrame, file path, JSON string or list of dicts into a DataFrame."""
    if isinstance(obj, pd.DataFrame):
        return obj.copy()
    if isinstance(obj, (list, tuple)):
        return pd.DataFrame(list(obj))
    if isinstance(obj, dict):
        return _from_json_obj(obj)
    if isinstance(obj, Path) or (isinstance(obj, str) and not obj.lstrip().startswith(("[", "{"))):
        path = Path(obj)
        if not path.exists():
            raise FileNotFoundError(f"OHLC source not found: {path}")
        suffix = path.suffix.lower()
        if suffix == ".parquet":
            return pd.read_parquet(path)
        if suffix == ".json":
            return _from_json_obj(json.loads(path.read_text()))
        return pd.read_csv(path, dtype=str)
    if isinstance(obj, str):
        return _from_json_obj(json.loads(obj))
    raise TypeError(f"Cannot read OHLC data from {type(obj).__name__}")


def _from_json_obj(payload: Any) -> pd.DataFrame:
    # NSE APIs wrap rows as {"data": [...]}.
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        payload = payload["data"]
    if isinstance(payload, list):
        return pd.DataFrame(payload)
    return pd.read_json(io.StringIO(json.dumps(payload)))


def _pick(frame: pd.DataFrame, field: str) -> str | None:
    by_key: dict[str, str] = {}
    for column in frame.columns:
        by_key.setdefault(_key(column), column)
    for candidate in _ALIASES[field]:
        if candidate in by_key:
            return by_key[candidate]
    return None


def _numbers(values: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(values):
        return values.astype(float)
    text = values.astype(str).str.replace(",", "", regex=False).str.strip()
    return pd.to_numeric(text, errors="coerce").astype(float)


def _dates(values: pd.Series) -> pd.DatetimeIndex:
    if pd.api.types.is_datetime64_any_dtype(values):
        parsed = pd.to_datetime(values)
    elif pd.api.types.is_numeric_dtype(values):
        parsed = pd.to_datetime(values, unit="ms")  # pandas to_json epoch format
    else:
        text = values.astype(str).str.strip()
        if text.str.match(_ISO_DATE).all():
            # ISO first: dayfirst=True would read 2026-12-04 as 12 April.
            parsed = pd.to_datetime(text, errors="coerce", format="mixed")
        else:
            parsed = pd.to_datetime(text, errors="coerce", format="mixed", dayfirst=True)
    index = pd.DatetimeIndex(parsed)
    if index.tz is not None:
        index = index.tz_convert(IST).tz_localize(None)
    return index.normalize()


def completed_only(frame: pd.DataFrame, now: dt.datetime | None = None) -> pd.DataFrame:
    """Drop rows dated after the latest completed NSE session."""
    session = latest_completed_session(now)
    return frame.loc[frame.index.date <= session]


def normalize_ohlc(obj: Any, now: dt.datetime | None = None, drop_incomplete: bool = True) -> pd.DataFrame:
    """Return ``obj`` as a contract frame (see module docstring).

    ``now`` is the clock for the completed-session rule (default: real time).
    """
    frame = _read(obj)
    if isinstance(frame.columns, pd.MultiIndex):  # yfinance (Price, Ticker)
        frame.columns = frame.columns.get_level_values(0)
    if not isinstance(frame.index, pd.RangeIndex):
        frame = frame.reset_index()
    frame = frame.loc[:, ~pd.Index(frame.columns).duplicated()]

    picked = {field: _pick(frame, field) for field in ["date", *COLUMNS]}
    missing = [field for field in ["date", "open", "high", "low", "close"] if picked[field] is None]
    if missing:
        raise ValueError(f"OHLC data is missing {missing}; columns were {list(frame.columns)}")

    out = pd.DataFrame(
        {field: _numbers(frame[picked[field]]).to_numpy() for field in ["open", "high", "low", "close"]},
        index=_dates(frame[picked["date"]]),
    )
    out["volume"] = _numbers(frame[picked["volume"]]).fillna(0.0).to_numpy() if picked["volume"] else 0.0
    out = out[out.index.notna()].dropna(subset=["open", "high", "low", "close"])
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out.index.name = "date"
    out.columns.name = None
    out = out[COLUMNS].astype(float)
    return completed_only(out, now) if drop_incomplete else out
