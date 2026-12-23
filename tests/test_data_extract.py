"""Offline tests for pa_scanner.data (no network: yf.download and HTTP are mocked)."""

from __future__ import annotations

import ast
import datetime as dt
import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import pa_scanner
from pa_scanner.data import calendar, history, nse_eod, symbols, universe, yahoo

PKG_DIR = Path(pa_scanner.__file__).parent


# ---- imports ----------------------------------------------------------------

def test_package_imports_only_itself_and_libraries():
    allowed = {"pa_scanner", "__future__", "pandas", "numpy", "yfinance", "requests", "plotly"}
    stdlib = set(sys.stdlib_module_names)
    for path in PKG_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                assert name.split(".")[0] in allowed | stdlib, f"{path.name} imports {name}"


# ---- symbols ----------------------------------------------------------------

def test_normalize_market_symbol():
    assert symbols.normalize_market_symbol(" reliance ") == "RELIANCE.NS"
    assert symbols.normalize_market_symbol("ASMTEC.BO") == "ASMTEC.BO"
    assert symbols.normalize_market_symbol("^NSEI") == "^NSEI"
    assert symbols.normalize_market_symbol("ltim") == "LTM.NS"  # SYMBOL_ALIASES


def test_resolve_symbol_identity():
    sme = symbols.resolve_symbol_identity("EFFWA-SM.NS")
    assert (sme.canonical_symbol, sme.exchange, sme.nse_symbol, sme.series_hint) == (
        "EFFWA-SM", "NSE", "EFFWA", "SM")
    assert symbols.resolve_symbol_identity("tcs").yahoo_symbol == "TCS.NS"
    bse = symbols.resolve_symbol_identity("SPELS.BO")
    assert (bse.exchange, bse.nse_symbol, bse.yahoo_symbol) == ("BSE", None, "SPELS.BO")
    assert symbols.resolve_symbol_identity("^NSEI").exchange == "INDEX"
    assert symbols.canonical_symbol("infy.ns") == "INFY"


# ---- calendar ---------------------------------------------------------------

def test_calendar_sessions():
    assert not calendar.is_nse_session(dt.date(2026, 12, 25))  # holiday
    assert not calendar.is_nse_session(dt.date(2026, 12, 5))   # Saturday
    assert calendar.previous_nse_session(dt.date(2026, 11, 25)) == dt.date(2026, 11, 23)
    assert calendar.nse_session_distance(dt.date(2026, 11, 20), dt.date(2026, 11, 27)) == 4


def test_calendar_2027_holidays():
    listed = sorted(d for d in calendar.NSE_HOLIDAYS if d.year == 2027)
    assert len(listed) == 10 and all(d.weekday() < 5 for d in listed)  # NSE/CMTR/78111
    assert calendar.HOLIDAY_YEARS[1] == 2027
    assert calendar.next_nse_session(dt.date(2027, 1, 25)) == dt.date(2027, 1, 27)      # Republic Day
    assert calendar.nse_sessions_ahead(dt.date(2027, 1, 22), 5) == dt.date(2027, 2, 1)
    assert calendar.next_nse_session(dt.date(2027, 4, 13)) == dt.date(2027, 4, 16)      # two in a row
    assert calendar.next_nse_session(dt.date(2027, 10, 28)) == dt.date(2027, 11, 1)     # Diwali


def test_latest_completed_session():
    ist = calendar.IST
    # 15:30 close + 15-minute buffer
    assert calendar.latest_completed_session(dt.datetime(2026, 12, 4, 15, 44, tzinfo=ist)) == dt.date(2026, 12, 3)
    assert calendar.latest_completed_session(dt.datetime(2026, 12, 4, 15, 45, tzinfo=ist)) == dt.date(2026, 12, 4)
    assert calendar.latest_completed_session(dt.datetime(2026, 12, 6, 12, 0, tzinfo=ist)) == dt.date(2026, 12, 4)


# ---- yahoo ------------------------------------------------------------------

def _yahoo_frame(ticker: str = "RELIANCE.NS") -> pd.DataFrame:
    """Shape yfinance 0.2.5x+/1.x returns: (Price, Ticker) MultiIndex columns."""
    idx = pd.DatetimeIndex(["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-03"], name="Date")
    data = {
        "Close": [101.0, 102.0, np.nan, 103.0],
        "Dividends": [0.0, 0.0, 0.0, 0.0],
        "High": [102.0, 103.0, np.nan, 104.0],
        "Low": [99.0, 100.0, np.nan, 101.0],
        "Open": [100.0, 101.0, np.nan, 102.0],
        "Stock Splits": [0.0, 2.0, 0.0, 0.0],
        "Volume": [1000, 1100, np.nan, 1200],
    }
    frame = pd.DataFrame(data, index=idx)
    frame.columns = pd.MultiIndex.from_product([frame.columns, [ticker]], names=["Price", "Ticker"])
    return frame


def test_yahoo_download_cleans_frame(monkeypatch, tmp_path):
    calls = []

    def fake_download(symbol, **kwargs):
        calls.append((symbol, kwargs))
        return _yahoo_frame(symbol)

    monkeypatch.setattr(yahoo.yf, "download", fake_download)
    frame = yahoo.YahooDownloader(unavailable_dir=tmp_path).download("RELIANCE.NS", start="2024-01-01")

    assert calls[0][0] == "RELIANCE.NS"
    assert calls[0][1]["start"] == "2024-01-01"
    assert calls[0][1]["auto_adjust"] is True
    assert "period" not in calls[0][1]
    assert list(frame.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert len(frame) == 3 and frame.index.is_unique and frame.index.is_monotonic_increasing
    assert frame["Close"].iloc[-1] == 103.0
    assert frame.attrs["corporate_actions"] == [{"date": "2024-01-02", "split": 2.0}]
    assert frame.attrs["history_adjustment_basis"] == "YAHOO_AUTO_ADJUST_TRUE"


def test_yahoo_default_start(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(yahoo.yf, "download", lambda s, **kw: seen.update(kw) or _yahoo_frame(s))
    yahoo.YahooDownloader(unavailable_dir=tmp_path).download("TCS.NS")
    assert seen["start"] == "2017-01-01"


def test_yahoo_unavailable_marker(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(yahoo.time, "sleep", lambda _s: None)
    monkeypatch.setattr(yahoo.yf, "download", lambda s, **kw: calls.append(s) or pd.DataFrame())

    downloader = yahoo.YahooDownloader(unavailable_dir=tmp_path)
    assert downloader.download("NOPE.NS") is None
    assert len(calls) == 2                       # one retry
    assert (tmp_path / "NOPE.NS.txt").exists()
    assert downloader.download("NOPE.NS") is None
    assert len(calls) == 2                       # skipped: marked unavailable

    monkeypatch.setattr(yahoo.yf, "download", lambda s, **kw: _yahoo_frame(s))
    assert yahoo.YahooDownloader(unavailable_dir=tmp_path, force=True).download("NOPE.NS") is not None
    assert not (tmp_path / "NOPE.NS.txt").exists()  # cleared on success


# ---- history ----------------------------------------------------------------

def test_history_validate_drops_bad_rows():
    idx = pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03"])
    frame = pd.DataFrame({"Open": [1, -1, 2], "High": [2, 2, 1], "Low": [1, 1, 2],
                          "Close": [1.5, 1.5, 1.5], "Volume": [10, 10, 10]}, index=idx)
    clean, status = history.validate(frame)
    assert status == "VALID" and list(clean.index) == [pd.Timestamp("2024-01-01")]
    assert history.validate(pd.DataFrame()) == (None, "NO_DATA")


def test_history_acquire_and_resume(tmp_path):
    calls = []

    def fake_download(symbol, start, end, **kwargs):
        calls.append(symbol)
        assert kwargs["auto_adjust"] is True
        idx = pd.bdate_range(start, end)
        n = len(idx)
        return pd.DataFrame({"Open": np.full(n, 10.0), "High": np.full(n, 11.0),
                             "Low": np.full(n, 9.0), "Close": np.full(n, 10.5),
                             "Volume": np.full(n, 100.0)}, index=idx)

    manifest = history.acquire(["INFY.NS"], start="2024-01-01", end="2024-02-01",
                               root=tmp_path, downloader=fake_download)
    assert manifest["successful"] == 2 and calls == ["^NSEI", "INFY.NS"]
    assert (tmp_path / "equities" / "INFY.NS.parquet").exists()
    assert (tmp_path / "benchmark" / "^NSEI.parquet").exists()
    assert json.loads((tmp_path / "manifest.json").read_text())["successful"] == 2

    again = history.acquire(["INFY.NS"], start="2024-01-01", end="2024-02-01",
                            root=tmp_path, downloader=fake_download)
    assert again["already_complete"] == 2 and len(calls) == 2


# ---- nse_eod ----------------------------------------------------------------

def _udiff_zip(session: dt.date) -> bytes:
    rows = pd.DataFrame({
        "TradDt": [session.isoformat()] * 3, "Sgmt": ["CM"] * 3, "Src": ["NSE"] * 3,
        "FinInstrmTp": ["STK", "STK", "STK"], "TckrSymb": ["RELIANCE", "EFFWA", "BADROW"],
        "SctySrs": ["EQ", "SM", "EQ"], "OpnPric": [100, 50, 10], "HghPric": [105, 55, 9],
        "LwPric": [99, 49, 8], "ClsPric": [104, 54, 9], "TtlTradgVol": [1000, 200, 5],
    })
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("bhav.csv", rows.to_csv(index=False))
    return buf.getvalue()


class _FakeHTTP:
    def __init__(self, payload: bytes):
        self.payload, self.calls = payload, 0

    def get(self, url, headers=None, timeout=None):
        self.calls += 1
        outer = self

        class Response:
            content = outer.payload

            def raise_for_status(self):
                return None

        return Response()


def test_nse_eod_provider(tmp_path):
    session = dt.date(2026, 12, 4)
    http = _FakeHTTP(_udiff_zip(session))
    provider = nse_eod.NSEOfficialEODProvider(cache_dir=tmp_path, session=http)

    rel = provider.get(symbols.resolve_symbol_identity("RELIANCE.NS"), session)
    assert rel is not None and rel.close == 104 and rel.source == "NSE_EOD"
    assert provider.get(symbols.resolve_symbol_identity("EFFWA-SM.NS"), session).series == "SM"
    assert provider.get(symbols.resolve_symbol_identity("BADROW.NS"), session) is None  # high < open
    assert provider.get(symbols.resolve_symbol_identity("^NSEI"), session) is None
    assert (tmp_path / "nse_eod" / "2026-12-04.parquet").exists()

    fresh = nse_eod.NSEOfficialEODProvider(cache_dir=tmp_path, session=_FakeHTTP(b""))
    assert fresh.get(symbols.resolve_symbol_identity("RELIANCE"), session).close == 104
    assert fresh.last_fetch_status == "CACHE_HIT"


# ---- universe ---------------------------------------------------------------

def test_shipped_universe_files_load():
    assert len(universe.get_top1000_symbols()) == 1000
    curated = universe.get_curated_symbols()
    assert "ACUTAAS.NS" in curated and "ASMTEC.BO" in curated
    assert "INFY.NS" in universe.get_nifty_it_symbols()
    meta = universe.NiftyUniverseProvider(max_age_days=10**6).get_metadata()
    assert list(meta.columns) == ["Symbol", "CompanyName", "Sector", "Series", "ISIN"]
    assert len(meta) > 490


def test_nse_equity_list_filters_eq_series(tmp_path):
    pd.DataFrame({"SYMBOL": ["AAA", "BBB", "LTIM"], "SERIES": ["EQ", "BE", "EQ"]}).to_csv(
        tmp_path / "nse_equity_universe.csv", index=False)
    syms, info = universe.get_main_nse_equity_symbols(cache_dir=tmp_path)
    assert syms == ["AAA.NS", "LTM.NS"] and info["source"] == "cached NSE equity list"


def test_nse_equity_list_falls_back_to_top1000(tmp_path, monkeypatch):
    pd.DataFrame({"Symbol": ["x", "y"]}).to_csv(tmp_path / "top1000_universe.csv", index=False)

    def boom(*_a, **_k):
        raise OSError("offline")

    monkeypatch.setattr(universe.requests, "get", boom)
    syms, info = universe.get_main_nse_equity_symbols(cache_dir=tmp_path)
    assert syms == ["X.NS", "Y.NS"] and info["source"] == "Top 1000 fallback"
