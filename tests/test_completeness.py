"""Every symbol gets the latest session's bar, or is listed: Yahoo's exclusive end date,
rate-limit retries without unavailable markers, the NSE bhavcopy fill with its
previous-close check, and the header list of stocks still without the bar.
Offline: yf.download and the bhavcopy are faked."""

from __future__ import annotations

import datetime as dt
import logging

import pandas as pd
import pytest

from pa_scanner.data import calendar, store as store_mod, yahoo
from pa_scanner.data.store import DailyStore
from pa_scanner.data.yahoo import YahooDownloader
from test_progress import Recorder
from test_store import FakeNSE, FakeYahoo, make_frame, save, sessions

IST = calendar.IST
TUE = dt.date(2026, 12, 8)
TUE_EVENING = dt.datetime(2026, 12, 8, 18, 0, tzinfo=IST)     # latest completed session: Tue 8 Dec
RATE_LIMIT = "YFRateLimitError('Too Many Requests. Rate limited. Try after a while.')"
YF_LOG = logging.getLogger("yfinance")                         # where yf.download reports per-ticker errors


@pytest.fixture
def make(tmp_path, monkeypatch):
    """make(truth) -> (store at Tue evening, fake Yahoo); sleeps are recorded, not slept."""
    sleeps: list[float] = []
    monkeypatch.setattr(yahoo.time, "sleep", sleeps.append)
    monkeypatch.setattr(store_mod.time, "sleep", sleeps.append)

    def build(truth):
        fake = FakeYahoo(truth)
        monkeypatch.setattr(yahoo.yf, "download", fake)
        store = DailyStore(root=tmp_path / "hist", history_start="2026-10-01",
                           downloader=YahooDownloader(unavailable_dir=tmp_path / "unavail"),
                           clock=lambda: TUE_EVENING)
        return store, fake

    build.sleeps = sleeps
    build.unavail = tmp_path / "unavail"
    return build


# ---- Yahoo's end date is exclusive ---------------------------------------------

def test_update_asks_through_the_session_and_gets_it(make):
    days = sessions("2026-10-01", "2026-12-09")                # Yahoo also has Wed's unfinished row
    store, fake = make({"AAA.NS": make_frame(days)})
    save(store, "AAA.NS", make_frame(days).loc[:"2026-12-07"])

    summary = store.update(["AAA"])

    assert fake.ends == ["2026-12-09"]                         # session + 1 day: end is exclusive
    assert store.load("AAA").index[-1].date() == TUE           # through Tue, not Mon, not Wed
    assert summary["current"] == ["AAA.NS"] and summary["missing"] == {}


def test_end_equal_to_the_session_would_drop_it(make):
    days = sessions("2026-10-01", "2026-12-08")
    store, fake = make({"AAA.NS": make_frame(days)})
    asked_tue = fake(["AAA.NS"], start="2026-12-01", end="2026-12-08", group_by="ticker", auto_adjust=True)
    asked_wed = fake(["AAA.NS"], start="2026-12-01", end="2026-12-09", group_by="ticker", auto_adjust=True)
    assert asked_tue.index[-1].date() == dt.date(2026, 12, 7)
    assert asked_wed.index[-1].date() == TUE


def test_yahoo_without_the_session_bar_is_missing_not_ok(make):
    days = sessions("2026-10-01", "2026-12-07")                # Yahoo has not published Tue
    store, _ = make({"AAA.NS": make_frame(days)})
    save(store, "AAA.NS", make_frame(days).loc[:"2026-12-04"])
    rec = Recorder()

    summary = store.update(["AAA"], progress=rec)              # the NSE fill is offline in tests

    assert rec.count("ok") == 0 and rec.count("missing") == 1
    assert summary["current"] == [] and "Yahoo has no bar for 2026-12-08" in summary["missing"]["AAA.NS"]
    assert store.load("AAA").index[-1].date() == dt.date(2026, 12, 7)     # Monday was still saved


# ---- rate limits: retried one by one, never an unavailable marker -----------------

def test_rate_limited_chunk_is_retried_without_a_marker(make, monkeypatch):
    days = sessions("2026-10-01", "2026-12-08")
    truth = {"AAA.NS": make_frame(days, 100), "BBB.NS": make_frame(days, 200)}
    store, fake = make(truth)
    for ticker, frame in truth.items():
        save(store, ticker, frame.loc[:"2026-12-07"])
    singles = {"n": 0}

    def throttled(tickers, **kw):
        if isinstance(tickers, str):                           # the one-by-one pass
            singles["n"] += 1
            if singles["n"] == 1:                              # still throttled on the first try
                YF_LOG.error(f"['{tickers}']: {RATE_LIMIT}")
                return pd.DataFrame()
            return fake(tickers, **kw)
        YF_LOG.error(f"['BBB.NS']: {RATE_LIMIT}")              # yf.download logs, it does not raise
        return fake([t for t in tickers if t != "BBB.NS"], **kw)

    monkeypatch.setattr(yahoo.yf, "download", throttled)
    rec = Recorder()
    summary = store.update(["AAA", "BBB"], progress=rec)

    assert not make.unavail.joinpath("BBB.NS.txt").exists()   # a rate limit is not "no data"
    assert summary["current"] == ["AAA.NS", "BBB.NS"] and summary["missing"] == {}
    assert summary["retried"] == {"tried": 1, "recovered": 1, "gave_up": 0}
    assert make.sleeps == [2.0, 4.0, 1.0, 2.0]                 # chunk backoff, then one by one 1 s, 2 s
    assert rec.count("ok") == 2 and rec.count("failed") == 0
    assert store.load("BBB").index[-1].date() == TUE


def test_rate_limit_after_3_tries_is_failed_but_not_marked(make, monkeypatch):
    days = sessions("2026-10-01", "2026-12-08")
    store, _ = make({})
    save(store, "BBB.NS", make_frame(days).loc[:"2026-12-07"])

    def always(tickers, **kw):
        names = [tickers] if isinstance(tickers, str) else tickers
        YF_LOG.error(f"{names}: {RATE_LIMIT}")
        return pd.DataFrame()

    monkeypatch.setattr(yahoo.yf, "download", always)
    summary = store.update(["BBB"])

    assert make.sleeps[-3:] == [1.0, 2.0, 4.0]                 # one by one: at most 3 tries
    assert "Rate limited" in summary["missing"]["BBB.NS"] and summary["failed"] == ["BBB.NS"]
    assert not make.unavail.exists() or not any(make.unavail.iterdir())
    assert store.plan(["BBB"]).incremental                     # asked again next run, not skipped


def test_markers_only_when_yahoo_has_no_data(tmp_path, monkeypatch):
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)

    def download(tickers, **kw):                               # nothing at all: throttled as a whole,
        YF_LOG.error("['DEAD.NS']: $DEAD.NS: possibly delisted; no price data found")   # DEAD really is
        return pd.DataFrame()

    monkeypatch.setattr(yahoo.yf, "download", download)
    dl = YahooDownloader(unavailable_dir=tmp_path)
    [part] = list(dl.iter_batches(["AAA.NS", "BBB.NS", "DEAD.NS"], start="2026-12-01", end="2026-12-09"))
    assert sorted(part.transient) == ["AAA.NS", "BBB.NS"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["DEAD.NS.txt"]

    def raises(tickers, **kw):
        raise ConnectionError("Connection reset by peer")

    monkeypatch.setattr(yahoo.yf, "download", raises)
    [part] = list(dl.iter_batches(["CCC.NS"], start="2026-12-01"))
    assert list(part.transient) == ["CCC.NS"] and not (tmp_path / "CCC.NS.txt").exists()
    assert dl.download("CCC.NS") is None and not (tmp_path / "CCC.NS.txt").exists()


# ---- NSE bhavcopy fill ------------------------------------------------------------

def test_bhavcopy_fills_when_prev_close_matches_then_yahoo_replaces_it(make):
    published = make_frame(sessions("2026-10-01", "2026-12-08"), 100)
    store, fake = make({"AAA.NS": published.loc[:"2026-12-07"]})          # Yahoo lacks Tue
    save(store, "AAA.NS", published.loc[:"2026-12-07"])
    monday = float(published["Close"].loc["2026-12-07"])
    store._nse_provider = FakeNSE(close=500.0, prev_close=monday * 1.015)   # 1.5% off: same basis
    rec = Recorder()

    summary = store.update(["AAA"], progress=rec)

    assert summary["filled_nse"] == ["AAA.NS"] and summary["missing"] == {} and rec.count("nse") == 1
    assert store.load("AAA")["close"].iloc[-1] == 500.0
    meta = store.load_meta()["AAA.NS"]
    assert meta["source"] == "nse_eod" and meta["last_bar_date"] == "2026-12-08"

    # run again before Yahoo publishes: the NSE row stays, still counted as filled from NSE
    summary = store.update(["AAA"])
    assert summary["filled_nse"] == ["AAA.NS"] and store.load("AAA")["close"].iloc[-1] == 500.0
    assert store.load_meta()["AAA.NS"]["source"] == "nse_eod"

    # Yahoo publishes Tue: the next update replaces the NSE row with Yahoo's
    fake.truth["AAA.NS"] = published
    summary = store.update(["AAA"])
    assert summary["current"] == ["AAA.NS"] and summary["filled_nse"] == []
    assert store.load("AAA")["close"].iloc[-1] == published["Close"].iloc[-1]
    assert store.load_meta()["AAA.NS"]["source"] == "yahoo"
    assert not (store.root / "nse_eod_patches.json").exists()


@pytest.mark.parametrize("ratio", [0.5, 1.03])                 # a 1:2 split; a 3% jump
def test_bhavcopy_prev_close_off_by_more_than_2pct_is_not_patched(make, ratio):
    published = make_frame(sessions("2026-10-01", "2026-12-08"), 100)
    store, fake = make({"AAA.NS": published.loc[:"2026-12-07"]})
    save(store, "AAA.NS", published.loc[:"2026-12-07"])
    monday = float(published["Close"].loc["2026-12-07"])
    store._nse_provider = FakeNSE(close=monday * ratio, prev_close=monday * ratio)

    summary = store.update(["AAA"])

    assert summary["filled_nse"] == [] and summary["nse_flagged"] == ["AAA.NS"]
    assert "corporate action" in summary["missing"]["AAA.NS"]
    assert store.load("AAA").index[-1].date() == dt.date(2026, 12, 7)     # not patched
    assert "corporate action" in store.load_meta()["AAA.NS"]["redownload"]["reason"]

    # next run: a full Yahoo download, which clears the flag
    fake.truth["AAA.NS"] = published
    assert store.plan(["AAA"]).redownload == ["AAA.NS"]
    fake.calls.clear()
    summary = store.update(["AAA"])
    assert fake.calls == [(["AAA.NS"], "2026-10-01")] and summary["redownloaded"] == ["AAA.NS"]
    assert "redownload" not in store.load_meta()["AAA.NS"] and store.plan(["AAA"]).cached == ["AAA.NS"]


class UnpublishedNSE:
    not_published = True
    last_error = "404 Client Error: Not Found"

    def load_session(self, session):
        return {}

    def get(self, identity, session):
        raise AssertionError("no lookups without the file")


def test_bhavcopy_not_published_yet_is_one_line(make):
    days = sessions("2026-10-01", "2026-12-07")
    store, _ = make({"AAA.NS": make_frame(days), "BBB.NS": make_frame(days)})
    for ticker in ("AAA.NS", "BBB.NS"):
        save(store, ticker, make_frame(days))
    store._nse_provider = UnpublishedNSE()

    summary = store.update(["AAA", "BBB"])

    assert summary["nse_status"] == ("NSE bhavcopy for Tue 8 Dec is not published yet (NSE posts it in the "
                                     "evening): 2 stocks not filled from it")
    assert sorted(summary["missing"]) == ["AAA.NS", "BBB.NS"]


def test_no_data_in_a_short_window_is_no_marker_and_a_stored_bar_is_not_missing(make, monkeypatch):
    """ACEVECTOR, 9 Dec: filled from NSE on the first run; on the next run Yahoo said "possibly
    delisted; no price data found" for the 5-day update window. That is no marker (the stock
    has years of data) and, with Tuesday's bar already stored, not missing."""
    published = make_frame(sessions("2026-10-01", "2026-12-08"), 100)
    store, _ = make({"AAA.NS": published.loc[:"2026-12-07"]})
    save(store, "AAA.NS", published.loc[:"2026-12-07"])
    store._nse_provider = FakeNSE(close=500.0, prev_close=float(published["Close"].loc["2026-12-07"]))
    assert store.update(["AAA"])["filled_nse"] == ["AAA.NS"]

    def download(tickers, **kw):
        YF_LOG.error("['AAA.NS']: $AAA.NS: possibly delisted; no price data found  (1d 2026-12-02 -> 2026-12-09)")
        return pd.DataFrame()

    monkeypatch.setattr(yahoo.yf, "download", download)
    store._nse_provider = UnpublishedNSE()
    rec = Recorder()

    summary = store.update(["AAA"], progress=rec)

    assert summary["missing"] == {} and summary["filled_nse"] == ["AAA.NS"] and rec.count("nse") == 1
    assert not make.unavail.exists() or not any(make.unavail.iterdir())
    assert store.load("AAA")["close"].iloc[-1] == 500.0


# ---- the header lists what is still missing -----------------------------------------

def test_header_shows_true_counts_and_lists_missing_stocks():
    from pa_scanner.terminal import completeness_lines
    attrs = {"update": {"updated": 2380, "cached": 0, "nse_patched": 41, "missing": 8},
             "stale_symbols": ["AAA", "BBB", "CCC"], "with_data": 2429,
             "nse_status": "NSE bhavcopy for Tue 8 Dec is not published yet (NSE posts it in the evening): "
                           "8 stocks not filled from it"}
    lines = completeness_lines(attrs, TUE, color=False)
    assert lines == [
        "Data for Tue 8 Dec: updated 2,380, filled from NSE 41, still missing 8",
        "NSE bhavcopy for Tue 8 Dec is not published yet (NSE posts it in the evening): 8 stocks not "
        "filled from it.",
        "3 stocks have no bar for Tue 8 Dec (suspended or not published yet): AAA, BBB, CCC",
    ]
    many = completeness_lines({"stale_symbols": [f"S{i:02d}" for i in range(20)], "with_data": 100}, TUE, True)
    assert many[0].startswith("\033[33m20 stocks have no bar")                     # >5%: yellow
    assert "S11 ... (+8 more, pa scan --show-skipped)" in many[0] and "S12" not in many[0]


def test_daily_header_lists_missing_stocks():
    from pa_scanner import daily
    from test_daily import DAILY, result
    r = result()
    r.candidates.attrs.update(update={"updated": 2, "cached": 0, "nse_patched": 0, "missing": 1},
                              stale_symbols=["ZZZ"], with_data=3, stale=1)
    head = daily.render(r, DAILY, "all_nse").splitlines()[:2]
    assert head[0] == "NSE DAILY | data Fri 4 Dec 2026 | orders Mon 7 Dec | 478 scanned | 1 missing (ZZZ)"
    r.candidates.attrs.update(update={"missing": 7}, stale_symbols=[f"S{i}" for i in range(7)])
    assert daily.render(r, DAILY, "all_nse").splitlines()[0].endswith("7 missing (S0, S1, S2, S3, S4, +2)")


def test_stale_stock_is_skipped_with_the_reason():
    from pa_scanner.config import Settings
    from pa_scanner.scanner import skip_check
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1e6},
                      index=pd.DatetimeIndex(sessions("2025-01-01", "2026-12-07"), name="date"))
    reason, _value, detail = skip_check(df, Settings(), TUE)
    assert reason == "stale"
    assert detail == "no bar for Tue 8 Dec (suspended or not published yet), last bar 2026-12-07"
