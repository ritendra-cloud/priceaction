"""NSE bhavcopy history for stocks Yahoo hardly covers (pa_scanner/data/nse_history.py,
DailyStore.add_bhavcopy_history, curated.nse_history): on a store in tmp_path, never the network."""

from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pandas as pd

from pa_scanner import curated
from pa_scanner.data import nse_history
from pa_scanner.data.store import PATCH_FILE, DailyStore

NOW = dt.datetime(2026, 12, 12, 6, 0, tzinfo=dt.timezone.utc)          # Sat: last session Fri 11 Dec


class FakeNSE:
    """Bhavcopies for ``published`` sessions, cached like NSEOfficialEODProvider (one parquet each)."""

    def __init__(self, folder, published: dict[dt.date, pd.DataFrame]):
        self.cache_dir = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.published, self.asked = published, []
        self.last_error = ""

    def load_session(self, day):
        self.asked.append(day)
        if day not in self.published:
            self.last_error = "404"
            return {}
        self.published[day].to_parquet(self.cache_dir / f"{day.isoformat()}.parquet", index=False)
        return {"x": 1}

    def get(self, identity, session):
        return None


def sheet(day, rows) -> pd.DataFrame:
    """One bhavcopy: rows = [(symbol, series, close)]."""
    return pd.DataFrame([{"symbol": s, "series": se, "session": day, "open": c, "high": c * 1.01,
                          "low": c * 0.99, "close": c, "volume": 1000.0, "prev_close": c}
                         for s, se, c in rows])


def make_store(tmp_path, days_published, rows_for):
    store = DailyStore(root=tmp_path / "hist", history_start="2017-01-01", clock=lambda: NOW)
    days = nse_history.recent_sessions(store, 300)
    published = {d: sheet(d, rows_for(i, d)) for i, d in enumerate(days) if i >= len(days) - days_published}
    store._nse_provider = FakeNSE(tmp_path / "nse_eod", published)
    return store, days


def yahoo(dates, closes) -> pd.DataFrame:
    idx = pd.DatetimeIndex(pd.to_datetime(dates), name="Date")
    c = np.asarray(closes, float)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1000.0}, index=idx)


def namo(i, d):
    return [("NAMOEWASTE", "SM", 200.0), ("OTHER", "EQ", 50.0)]


def test_bars_downloads_once_and_prefers_eq():
    import tempfile
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp())
    store, days = make_store(tmp, 10, lambda i, d: [("ABC", "SM", 10.0), ("ABC", "EQ", 11.0), ("XYZ", "EQ", 5.0)])
    provider = store.nse_provider
    found, counts = nse_history.bars(provider, ["ABC"], days[-12:])
    assert counts == {"cached": 0, "downloaded": 10, "failed": 2}         # 2 older sessions not published
    assert list(found) == ["ABC"] and len(found["ABC"]) == 10
    assert (found["ABC"]["Close"] == 11.0).all()                          # EQ before SM
    provider.asked.clear()
    _, counts = nse_history.bars(provider, ["ABC"], days[-12:])
    assert counts["cached"] == 10 and sorted(provider.asked) == days[-12:-10]   # cached ones not fetched again
    _, counts = nse_history.bars(provider, ["ABC"], days[-12:], download=False)
    assert counts["downloaded"] == 0 and sorted(provider.asked) == days[-12:-10]


def test_add_fills_missing_dates_marks_them_and_keeps_yahoo_from_replacing_the_file(tmp_path):
    store, days = make_store(tmp_path, 100, namo)
    ticker = "NAMOEWASTE-SM.NS"
    last2 = [days[-8], days[-1]]
    store._save(ticker, yahoo(last2, [200.4, 199.8]))        # what Yahoo gave: 2 bars
    store._record(meta := store.load_meta(), ticker, "yahoo", store._read_raw(ticker), 2)
    store._save_meta(meta)
    found, _ = nse_history.bars(store.nse_provider, ["NAMOEWASTE"], days)
    added, text = store.add_bhavcopy_history(ticker, found["NAMOEWASTE"])
    assert added == 98 and text == f"98 NSE bhavcopy bars added ({days[-100]} to {days[-2]})"
    assert len(store.load(ticker)) == 100
    patches = json.loads((store.root / PATCH_FILE).read_text())[ticker]
    assert len(patches) == 98 and days[-1].isoformat() not in patches          # Yahoo's own bars are not patches
    meta = store.load_meta()[ticker]
    assert meta["source"] == "nse_eod" and meta["full_history_from"] == "2017-01-01"
    plan = store.plan([ticker])
    assert ticker not in plan.full + plan.backfill + plan.redownload           # no full Yahoo download
    old = store._read_raw(ticker)
    merged = store._merge_save(ticker, old, yahoo([days[-1]], [200.2]), store._load_patches(), store.load_meta())
    assert len(merged) == 100                                                  # a Yahoo update keeps them
    assert store.add_bhavcopy_history(ticker, found["NAMOEWASTE"]) == (0, "nothing missing")


def test_refused_when_the_stored_closes_differ(tmp_path):
    store, days = make_store(tmp_path, 30, namo)
    ticker = "NAMOEWASTE-SM.NS"
    store._save(ticker, yahoo(days[-3:], [100.0, 100.0, 100.0]))               # adjusted 1:2 elsewhere
    found, _ = nse_history.bars(store.nse_provider, ["NAMOEWASTE"], days)
    added, text = store.add_bhavcopy_history(ticker, found["NAMOEWASTE"])
    assert added == 0 and text.startswith("not added: median close difference")
    assert len(store._read_raw(ticker)) == 3


def write_list(tmp_path, text) -> list:
    path = tmp_path / "curated.csv"
    path.write_text(text)
    return curated.read_list(path)


def test_resolve_backfills_an_sme_stock_and_makes_it_scannable(tmp_path):
    store, days = make_store(tmp_path, 120, namo)
    store._save("NAMOEWASTE-SM.NS", yahoo([days[-1]], [200.1]))
    nse_history.fetch(store.nse_provider, days)                  # cached (download=False: no Yahoo either)
    entries = write_list(tmp_path, "Symbol,Name,Series\nNAMOEWASTE-SM.NS,Namo eWaste,SM\nHAL,HAL,\n")
    resolved = curated.resolve(entries, store, download=False, series={})
    namo_ = next(r for r in resolved if r.entry.name == "NAMOEWASTE")
    assert namo_.ticker == "NAMOEWASTE-SM.NS" and namo_.status == "ok" and namo_.bars == 120
    assert namo_.nse_rows == 119 and namo_.history.startswith("119 NSE bhavcopy bars added")
    assert "1 with NSE bhavcopy history" in curated.summary(resolved)
    hal = next(r for r in resolved if r.entry.name == "HAL")
    assert hal.history == "" and hal.nse_rows == 0                          # not in the bhavcopy: untouched
    assert namo_.as_dict()["nse_rows"] == 119
    again = curated.resolve(entries, store, download=False, series={})          # next run: nothing to add
    assert again[0].nse_rows == 119 and again[0].history == "nothing missing"
    assert "1 with NSE bhavcopy history" in curated.summary(again)


def test_too_new_on_nse_too_stays_too_new(tmp_path):
    store, days = make_store(tmp_path, 20, namo)
    store._save("NAMOEWASTE-SM.NS", yahoo([days[-1]], [200.0]))
    nse_history.fetch(store.nse_provider, days)
    entries = write_list(tmp_path, "Symbol,Name,Series\nNAMOEWASTE-SM.NS,Namo eWaste,SM\n")
    res = curated.resolve(entries, store, download=False, series={})[0]
    assert res.status == "too new" and res.bars == 20


def test_offline_store_does_nothing(tmp_path):
    store = DailyStore(root=tmp_path / "hist", clock=lambda: NOW)          # conftest: offline NSE stub
    entries = write_list(tmp_path, "Symbol,Name,Series\nNAMOEWASTE-SM.NS,Namo eWaste,SM\n")
    res = curated.resolve(entries, store, download=False, series={})[0]
    assert res.status == "not found" and res.history == ""
