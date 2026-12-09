"""Offline tests for the OHLC contract, DailyStore, Settings and load_universe."""

from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

from pa_scanner.config import Settings
from pa_scanner.data import calendar, store as store_mod, yahoo
from pa_scanner.data.nse_eod import CanonicalOHLCVRecord
from pa_scanner.data.ohlc import COLUMNS, normalize_ohlc
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import load_universe
from pa_scanner.data.yahoo import YahooDownloader

IST = calendar.IST
SAT_DEC_5 = dt.datetime(2026, 12, 5, 10, 0, tzinfo=IST)  # latest completed session: Fri 4 Dec


def assert_contract(frame: pd.DataFrame) -> None:
    assert list(frame.columns) == COLUMNS
    assert frame.index.name == "date"
    assert isinstance(frame.index, pd.DatetimeIndex) and frame.index.tz is None
    assert frame.index.is_monotonic_increasing and frame.index.is_unique
    assert (frame.index == frame.index.normalize()).all()
    assert all(frame[c].dtype == float for c in COLUMNS)


# ---- normalize_ohlc -------------------------------------------------------------

def test_normalize_nse_historical_json_with_commas():
    rows = [  # NSE equity history API, newest first, numbers as strings with commas
        {"CH_TIMESTAMP": "2026-12-04", "CH_OPENING_PRICE": "2,510.00", "CH_TRADE_HIGH_PRICE": "2,540.50",
         "CH_TRADE_LOW_PRICE": "2,501.10", "CH_CLOSING_PRICE": "2,532.25", "CH_TOT_TRADEDQTY": "1,234,567",
         "CH_PREVIOUS_CLS_PRICE": "2,505.00"},
        {"CH_TIMESTAMP": "2026-12-03", "CH_OPENING_PRICE": "2,490.00", "CH_TRADE_HIGH_PRICE": "2,512.00",
         "CH_TRADE_LOW_PRICE": "2,480.00", "CH_CLOSING_PRICE": "2,505.00", "CH_TOT_TRADEDQTY": "987,654"},
    ]
    out = normalize_ohlc(rows, now=SAT_DEC_5)
    assert_contract(out)
    assert list(out.index.date) == [dt.date(2026, 12, 3), dt.date(2026, 12, 4)]
    assert out.loc["2026-12-04"].tolist() == [2510.0, 2540.5, 2501.1, 2532.25, 1234567.0]
    # same rows as a JSON string wrapped the way NSE APIs do
    assert normalize_ohlc(json.dumps({"data": rows}), now=SAT_DEC_5).equals(out)


def test_normalize_bhavcopy_csv_and_index_json(tmp_path):
    csv = tmp_path / "bhav.csv"
    csv.write_text(
        "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TIMESTAMP\n"
        'RELIANCE,EQ,"1,350.00","1,360.00","1,340.00","1,355.50",1355,1349,"2,000,000",04-DEC-2026\n'
        'RELIANCE,EQ,"1,340.00","1,352.00","1,335.00","1,349.00",1349,1330,"1,500,000",03-DEC-2026\n'
    )
    out = normalize_ohlc(csv, now=SAT_DEC_5)
    assert_contract(out)
    assert out["close"].tolist() == [1349.0, 1355.5] and out["volume"].iloc[-1] == 2_000_000.0

    index_rows = json.dumps({"data": [
        {"EOD_INDEX_NAME": "NIFTY 50", "EOD_TIMESTAMP": "04-DEC-2026", "EOD_OPEN_INDEX_VAL": "26,100.5",
         "EOD_HIGH_INDEX_VAL": "26,200", "EOD_LOW_INDEX_VAL": "26,050.25", "EOD_CLOSE_INDEX_VAL": "26,180.75"},
    ]})
    idx = normalize_ohlc(index_rows, now=SAT_DEC_5)
    assert_contract(idx)
    assert idx.iloc[0].tolist() == [26100.5, 26200.0, 26050.25, 26180.75, 0.0]  # no volume -> 0


def test_normalize_yahoo_frame():
    dates = pd.DatetimeIndex(["2026-12-03", "2026-12-04", "2026-12-04"], name="Date")
    raw = pd.DataFrame({"Open": [1, 2, 2.5], "High": [2, 3, 3.5], "Low": [0.5, 1.5, 2],
                        "Close": [1.5, 2.5, 3], "Adj Close": [9, 9, 9], "Volume": [10, 20, 30]}, index=dates)
    raw.columns = pd.MultiIndex.from_product([raw.columns, ["X.NS"]])
    out = normalize_ohlc(raw, now=SAT_DEC_5)
    assert_contract(out)
    assert len(out) == 2 and out["close"].iloc[-1] == 3.0  # Close, not Adj Close; last duplicate wins


def test_normalize_missing_columns_raises():
    with pytest.raises(ValueError, match="missing"):
        normalize_ohlc([{"date": "2026-12-04", "close": 1}], now=SAT_DEC_5)


# ---- completed-session rule ---------------------------------------------------

@pytest.mark.parametrize("clock, last_date", [
    (dt.datetime(2026, 12, 4, 9, 30, tzinfo=IST), dt.date(2026, 12, 3)),    # market open
    (dt.datetime(2026, 12, 4, 15, 40, tzinfo=IST), dt.date(2026, 12, 3)),   # closed, inside buffer
    (dt.datetime(2026, 12, 4, 15, 45, tzinfo=IST), dt.date(2026, 12, 4)),   # buffer passed
    (dt.datetime(2026, 12, 4, 10, 15, tzinfo=dt.timezone.utc), dt.date(2026, 12, 4)),  # 15:45 IST in UTC
])
def test_incomplete_session_dropped(clock, last_date):
    rows = [{"Date": d, "Open": 1, "High": 2, "Low": 0.5, "Close": 1.5, "Volume": 1}
            for d in ("2026-12-02", "2026-12-03", "2026-12-04")]
    assert normalize_ohlc(rows, now=clock).index[-1].date() == last_date


# ---- DailyStore with a fake Yahoo -----------------------------------------------

def sessions(start: str, end: str) -> pd.DatetimeIndex:
    days = pd.date_range(start, end, freq="D")
    return pd.DatetimeIndex([d for d in days if calendar.is_nse_session(d.date())])


def make_frame(index: pd.DatetimeIndex, base: float = 100.0) -> pd.DataFrame:
    close = base + np.arange(len(index), dtype=float)
    return pd.DataFrame({"Open": close - 0.5, "High": close + 1, "Low": close - 1,
                         "Close": close, "Volume": np.full(len(index), 1000.0)}, index=index)


class FakeYahoo:
    """Stands in for yf.download(list, group_by="ticker", ...); serves rows from ``truth``."""

    def __init__(self, truth: dict[str, pd.DataFrame]):
        self.truth = truth
        self.calls: list[tuple[list[str], str]] = []
        self.ends: list[str | None] = []

    def __call__(self, tickers, start=None, end=None, **kwargs):
        assert kwargs.get("group_by", "ticker") == "ticker" and kwargs["auto_adjust"] is True
        single = isinstance(tickers, str)
        tickers = [tickers] if single else tickers
        self.calls.append((list(tickers), str(start)))
        self.ends.append(end)
        stop = pd.Timestamp(end) - pd.Timedelta(days=1) if end else None     # end is EXCLUSIVE, as in yfinance
        parts = {t: self.truth[t].loc[pd.Timestamp(start):stop] for t in tickers if t in self.truth}
        if not parts:
            return pd.DataFrame()
        if single:                       # yf.download("X.NS"): columns (Price, Ticker)
            frame = parts[tickers[0]].copy()
            frame.columns = pd.MultiIndex.from_product([frame.columns, tickers])
            return frame
        return pd.concat(parts, axis=1)  # columns: (Ticker, Price)


@pytest.fixture
def env(tmp_path, monkeypatch):
    truth = {
        "AAA.NS": make_frame(sessions("2026-10-01", "2026-12-04"), 100),
        "BBB.NS": make_frame(sessions("2026-10-01", "2026-12-04"), 200),
        "CCC.NS": make_frame(sessions("2026-10-01", "2026-12-04"), 300),
    }
    fake = FakeYahoo(truth)
    monkeypatch.setattr(yahoo.yf, "download", fake)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    store = DailyStore(
        root=tmp_path / "hist", history_start="2026-10-01",
        downloader=YahooDownloader(unavailable_dir=tmp_path / "unavail"),
        clock=lambda: SAT_DEC_5,
    )
    return store, truth, fake


def save(store: DailyStore, ticker: str, frame: pd.DataFrame) -> None:
    path = store.path(ticker)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path)


def test_update_fetches_only_missing_days(env):
    store, truth, fake = env
    old_a = truth["AAA.NS"].loc[:"2026-11-27"]           # 5 sessions behind
    save(store, "AAA.NS", old_a)
    save(store, "BBB.NS", truth["BBB.NS"])               # already at 2026-12-04
    # CCC has no file

    summary = store.update(["AAA", "BBB", "CCC"])

    assert fake.calls == [
        (["AAA.NS"], str(old_a.index[-5].date())),       # last 5 stored days re-fetched
        (["CCC.NS"], "2026-10-01"),                      # full download from history_start
    ]
    assert summary["up_to_date"] == 1 and summary["updated"] == 1 and summary["full_downloads"] == 1
    for sym in ("AAA", "CCC"):
        loaded = store.load(sym)
        assert_contract(loaded)
        assert loaded.index[-1].date() == dt.date(2026, 12, 4)
        assert len(loaded) == len(truth[f"{sym}.NS"])

    fake.calls.clear()
    assert store.update(["AAA", "BBB", "CCC"])["up_to_date"] == 3
    assert fake.calls == []                              # nothing re-downloaded


def test_update_drops_unfinished_session(env):
    store, truth, fake = env
    truth["AAA.NS"] = make_frame(sessions("2026-10-01", "2026-12-07"), 100)  # includes Mon 7 Dec
    store.clock = lambda: dt.datetime(2026, 12, 7, 14, 0, tzinfo=IST)        # market still open
    store.update(["AAA"])
    assert store.load("AAA").index[-1].date() == dt.date(2026, 12, 4)


def test_adjustment_break_triggers_full_redownload(env):
    store, truth, fake = env
    # Stored history is pre-split: every close twice Yahoo's new adjusted value.
    stale = truth["AAA.NS"].loc[:"2026-11-27"].copy()
    stale[["Open", "High", "Low", "Close"]] *= 2
    save(store, "AAA.NS", stale)

    summary = store.update(["AAA"])

    assert summary["rebuilt_after_break"] == ["AAA.NS"]
    assert [start for _, start in fake.calls] == [str(stale.index[-5].date()), "2026-10-01"]
    loaded = store.load("AAA")
    expected = normalize_ohlc(truth["AAA.NS"], now=SAT_DEC_5)
    pd.testing.assert_frame_equal(loaded, expected)


def test_small_revision_is_not_a_break(env):
    store, truth, fake = env
    old = truth["AAA.NS"].loc[:"2026-11-27"].copy()
    old.loc[old.index[-1], "Close"] *= 1.01             # 1% correction by Yahoo
    save(store, "AAA.NS", old)
    summary = store.update(["AAA"])
    assert summary["rebuilt_after_break"] == [] and len(fake.calls) == 1
    assert store.load("AAA")["close"].loc["2026-11-27"] == truth["AAA.NS"]["Close"].loc["2026-11-27"]


class FakeNSE:
    """One bhavcopy row per symbol: ``close`` and NSE's previous close ``prev_close``."""

    def __init__(self, close: float, prev_close: float = float("nan")):
        self.close = close
        self.prev_close = prev_close

    def get(self, identity, session):
        return CanonicalOHLCVRecord(
            symbol=identity.nse_symbol, exchange="NSE", session=session, open=self.close,
            high=self.close + 1, low=self.close - 1, close=self.close, volume=5.0,
            source="NSE_EOD", adjustment_state="RAW", fetched_at="", series="EQ",
            prev_close=self.prev_close)


def test_nse_patch_then_overwritten_by_yahoo(env):
    store, truth, fake = env
    yahoo_late = truth["AAA.NS"].loc[:"2026-12-03"]
    save(store, "AAA.NS", yahoo_late)
    store._nse_provider = FakeNSE(close=999.0, prev_close=float(yahoo_late["Close"].iloc[-1]))

    result = store.patch_latest_from_nse_eod(["AAA", "^NSEI"])
    assert result["patched"] == ["AAA.NS"] and result["skipped"] == ["^NSEI"]
    assert store.load("AAA")["close"].iloc[-1] == 999.0
    sidecar = json.loads((store.root / "nse_eod_patches.json").read_text())
    assert sidecar == {"AAA.NS": ["2026-12-04"]}
    assert store.sources(["AAA"]) == {"nse_eod": 1}

    # The patched row differs from Yahoo by far more than 2%, but it is not a break:
    summary = store.update(["AAA"])
    assert summary["updated"] == 1 and summary["rebuilt_after_break"] == []
    assert store.load("AAA")["close"].iloc[-1] == truth["AAA.NS"]["Close"].iloc[-1]
    assert not (store.root / "nse_eod_patches.json").exists()
    assert store.sources(["AAA"]) == {"yahoo": 1}


def test_patch_does_not_bridge_gaps(env):
    store, truth, fake = env
    save(store, "AAA.NS", truth["AAA.NS"].loc[:"2026-12-01"])
    store._nse_provider = FakeNSE(close=999.0)
    assert store.patch_latest_from_nse_eod(["AAA"]) == {"gap": ["AAA.NS"]}


def test_batch_retries_with_backoff_and_marks_dead(tmp_path, monkeypatch):
    truth = {"AAA.NS": make_frame(sessions("2026-11-02", "2026-12-04"))}
    attempts = {"n": 0}

    def flaky(tickers, start=None, end=None, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise ConnectionError("rate limited")
        return FakeYahoo(truth)(tickers, start=start, end=end, **kwargs)

    sleeps = []
    monkeypatch.setattr(yahoo.yf, "download", flaky)
    monkeypatch.setattr(yahoo.time, "sleep", sleeps.append)
    dl = YahooDownloader(unavailable_dir=tmp_path)
    got = dl.download_batch(["AAA.NS", "DEAD.NS"], start="2026-11-02")

    assert list(got) == ["AAA.NS"]
    assert attempts["n"] == 3 and sleeps == [2.0, 4.0]   # 3 tries, exponential backoff
    assert (tmp_path / "DEAD.NS.txt").exists()
    attempts["n"] = 1                                       # next call succeeds immediately
    dl.download_batch(["AAA.NS", "DEAD.NS"], start="2026-11-02")
    assert attempts["n"] == 2                               # one call, DEAD skipped for 24 h


def test_batch_chunks_of_50(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(yahoo.yf, "download", lambda t, **kw: seen.append(len(t)) or pd.DataFrame())
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    YahooDownloader(unavailable_dir=tmp_path).download_batch([f"S{i}.NS" for i in range(120)], retries=1)
    assert seen == [50, 50, 20]


# ---- Settings -----------------------------------------------------------------

def test_settings_defaults_and_toml(tmp_path):
    assert Settings.from_toml(tmp_path / "absent.toml") == Settings()
    cfg = tmp_path / "config.toml"
    cfg.write_text('universe = "top1000"\ntarget_r = 3\nmin_price = 100\ndisabled_setups = ["wedge"]\n')
    s = Settings.from_toml(cfg)
    assert (s.universe, s.target_r, s.min_price, s.disabled_setups, s.max_hold) == (
        "top1000", 3.0, 100.0, ["wedge"], 20)
    cfg.write_text("targt_r = 3\n")
    with pytest.raises(ValueError, match="Unknown"):
        Settings.from_toml(cfg)


# ---- load_universe --------------------------------------------------------------

def test_load_universe():
    nifty500 = load_universe("nifty500")
    assert len(nifty500) > 490 and "RELIANCE" in nifty500
    assert not any(s.endswith(".NS") for s in nifty500)
    curated = load_universe("curated")
    assert "ACUTAAS" in curated and "ASMTEC.BO" in curated  # BSE keeps its suffix
    assert "INFY" in load_universe("nifty_it")
    assert len(load_universe("top1000")) == 1000


def test_load_universe_all_nse_eq_only(tmp_path):
    pd.DataFrame({"SYMBOL": ["AAA", "BBB", "CCC"], "SERIES": ["EQ", "BE", "EQ"]}).to_csv(
        tmp_path / "nse_equity_universe.csv", index=False)
    assert load_universe("all_nse", cache_dir=tmp_path) == ["AAA", "CCC"]
    with pytest.raises(ValueError):
        load_universe("nifty9000")
