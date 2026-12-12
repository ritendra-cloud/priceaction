"""BSE end-of-day fill for .BO tickers (pa_scanner/data/bse_eod.py + DailyStore.fill_from_bse_eod)
and the BSE history splice in front of short NSE data. Offline: the bhavcopy is faked."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from pa_scanner.data.bse import bse_ticker, splice_bse
from pa_scanner.data.bse_eod import BSEOfficialEODProvider
from pa_scanner.data.nse_eod import CanonicalOHLCVRecord
from pa_scanner.scanner import _nse_line
from test_completeness import TUE, make  # noqa: F401  (make is a fixture)
from test_store import FakeNSE, make_frame, save, sessions

CSV = (
    "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,FinInstrmNm,OpnPric,HghPric,LwPric,"
    "ClsPric,PrvsClsgPric,TtlTradgVol\n"
    "2026-12-08,2026-12-08,CM,BSE,STK,526433,INE1,ASMTEC,B,ASM TECHNOLOGIES LTD.,10,12,9,11,10.5,100\n"
    "2026-12-08,2026-12-08,CM,BSE,STK,544516,INE2,AIRFLOA,M,AIRFLOA RAIL,440,452,438,451.8,441.35,2000\n"
    "2026-12-08,2026-12-08,CM,BSE,STK,999999,INE3,BROKEN,B,BAD ROW,10,9,11,10,10,1\n"
    "2026-12-08,2026-12-08,FO,BSE,STF,111111,INE4,FUT,,FUTURE,1,1,1,1,1,1\n"
)


class FakeHTTP:
    def __init__(self, payload: bytes, status: int = 200):
        self.payload, self.status, self.urls = payload, status, []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        http = self

        class Response:
            status_code = http.status
            content = http.payload

            def raise_for_status(self):
                if http.status >= 400:
                    raise RuntimeError(f"HTTP {http.status}")

        return Response()


def test_bse_bhavcopy_matches_on_scrip_code_or_symbol_and_is_cached(tmp_path):
    http = FakeHTTP(CSV.encode())
    provider = BSEOfficialEODProvider(tmp_path, session=http)
    assert provider.get("ASMTEC.BO", TUE).close == 11.0
    row = provider.get("544516.BO", TUE)                       # a numeric name is the scrip code
    assert (row.symbol, row.close, row.prev_close, row.exchange) == ("AIRFLOA", 451.8, 441.35, "BSE")
    assert provider.get("AIRFLOA.BO", TUE) is row
    assert provider.get("BROKEN.BO", TUE) is None              # high < low: not a valid bar
    assert provider.get("ASMTEC.NS", TUE) is None              # .BO tickers only
    assert http.urls == ["https://www.bseindia.com/download/BhavCopy/Equity/"
                         "BhavCopy_BSE_CM_0_0_0_20261208_F_0000.CSV"]
    again = BSEOfficialEODProvider(tmp_path, session=FakeHTTP(b"", 500))
    assert again.get("ASMTEC.BO", TUE).close == 11.0 and again.last_fetch_status == "CACHE_HIT"
    late = BSEOfficialEODProvider(tmp_path / "none", session=FakeHTTP(b"", 404))
    assert late.get("ASMTEC.BO", TUE) is None and late.not_published


class FakeBSE:
    """One BSE bhavcopy row per .BO ticker: ``close`` and BSE's previous close ``prev_close``."""

    def __init__(self, close: float, prev_close: float):
        self.close, self.prev_close, self.asked = close, prev_close, []

    def load_session(self, session):
        return {"x": 1}

    def get(self, ticker, session):
        self.asked.append(ticker)
        return CanonicalOHLCVRecord(
            symbol=ticker[:-3], exchange="BSE", session=session, open=self.close, high=self.close + 1,
            low=self.close - 1, close=self.close, volume=7.0, source="BSE_EOD", adjustment_state="RAW",
            fetched_at="", series="B", prev_close=self.prev_close)


def test_bse_fill_for_bo_tickers_then_yahoo_replaces_it(make):  # noqa: F811
    published = make_frame(sessions("2026-10-01", "2026-12-08"), 100)
    nse_side = make_frame(sessions("2026-10-01", "2026-12-08"), 300)
    store, fake = make({"ASMTEC.BO": published.loc[:"2026-12-07"], "HAL.NS": nse_side.loc[:"2026-12-07"]})
    save(store, "ASMTEC.BO", published.loc[:"2026-12-07"])
    save(store, "HAL.NS", nse_side.loc[:"2026-12-07"])
    monday = float(published["Close"].loc["2026-12-07"])
    store._bse_provider = bse = FakeBSE(close=500.0, prev_close=monday * 1.01)
    store._nse_provider = FakeNSE(close=999.0, prev_close=float(nse_side["Close"].loc["2026-12-07"]))

    summary = store.update(["ASMTEC.BO", "HAL"])

    assert bse.asked == ["ASMTEC.BO"]                          # only .BO tickers go to the BSE file
    assert summary["filled_nse"] == ["ASMTEC.BO", "HAL.NS"] and summary["filled_bse"] == ["ASMTEC.BO"]
    assert summary["bse_filled_now"] == 1 and summary["missing"] == {}
    assert store.load("ASMTEC.BO")["close"].iloc[-1] == 500.0
    assert store.load_meta()["ASMTEC.BO"]["source"] == "bse_eod"
    assert store.load_meta()["HAL.NS"]["source"] == "nse_eod"
    ok, text = _nse_line(summary)
    assert ok and text == "2 filled (1 from the BSE bhavcopy)"

    fake.truth["ASMTEC.BO"] = published                       # Yahoo catches up: its row wins
    store.update(["ASMTEC.BO"])
    assert store.load("ASMTEC.BO")["close"].iloc[-1] == published["Close"].iloc[-1]
    assert store.load_meta()["ASMTEC.BO"]["source"] == "yahoo"


def test_bse_fill_refused_when_prev_close_is_more_than_2pct_off(make):  # noqa: F811
    published = make_frame(sessions("2026-10-01", "2026-12-08"), 100)
    store, _ = make({"ASMTEC.BO": published.loc[:"2026-12-07"]})
    save(store, "ASMTEC.BO", published.loc[:"2026-12-07"])
    monday = float(published["Close"].loc["2026-12-07"])
    store._bse_provider = FakeBSE(close=monday / 2, prev_close=monday / 2)       # a 1:2 split

    summary = store.update(["ASMTEC.BO"])

    assert summary["filled_bse"] == [] and summary["nse_flagged"] == ["ASMTEC.BO"]
    assert "BSE previous close differs >2%" in summary["missing"]["ASMTEC.BO"]
    assert store.load("ASMTEC.BO").index[-1].date() == dt.date(2026, 12, 7)
    assert "corporate action" in store.load_meta()["ASMTEC.BO"]["redownload"]["reason"]


def test_bse_file_not_published_is_one_status_line(make):  # noqa: F811
    published = make_frame(sessions("2026-10-01", "2026-12-08"), 100)
    store, _ = make({"ASMTEC.BO": published.loc[:"2026-12-07"]})
    save(store, "ASMTEC.BO", published.loc[:"2026-12-07"])

    class Late:
        not_published, last_error = True, "HTTP 404"

        def load_session(self, session):
            return {}

    store._bse_provider = Late()
    summary = store.update(["ASMTEC.BO"])
    assert summary["bse_status"] == ("BSE bhavcopy for Tue 8 Dec is not published yet (BSE posts it in the "
                                     "evening): 1 stock not filled from it")
    assert _nse_line(summary) == (True, "0 filled, 1 still missing (ASMTEC.BO); " + summary["bse_status"])


def test_bse_ticker_and_splice():
    assert bse_ticker("SPELS") == "SPELS.BO" and bse_ticker("EFFWA-SM") == "EFFWA.BO"
    assert bse_ticker("kpl.ns") == "KPL.BO"
    idx = pd.bdate_range("2026-01-01", periods=120, name="date")
    bse = pd.DataFrame({"close": np.linspace(50, 80, 120)}, index=idx)
    nse = bse.iloc[70:] * 1.002                                # 50 NSE bars, same prices within 0.2%
    out, message = splice_bse(nse, bse)
    assert len(out) == 120 and out.attrs["bse_rows"] == 70 and message.startswith("70 BSE bars")
    refused, why = splice_bse(nse * 1.2, bse)
    assert refused is None and "median" in why
