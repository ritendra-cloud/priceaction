"""Progress / Reporter output and DailyStore.update status counting."""

from __future__ import annotations

import io

import pandas as pd
import pytest

from pa_scanner.data import yahoo
from pa_scanner.data.store import DailyStore
from pa_scanner.data.yahoo import YahooDownloader
from pa_scanner.progress import Progress, Reporter, fmt_duration
from tests.test_store import SAT_DEC_5, FakeYahoo, make_frame, save, sessions


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Tty(io.StringIO):
    def isatty(self):
        return True


def test_fmt_duration():
    assert (fmt_duration(42), fmt_duration(596), fmt_duration(3780)) == ("42s", "9m 56s", "1h 03m")


def test_non_tty_prints_only_one_summary_line():
    stream, clock = io.StringIO(), Clock()
    with Progress(4, "Downloading", stream=stream, clock=clock) as bar:
        for status in ("ok", "cached", "skipped", "failed"):
            clock.now += 1
            bar.advance(1, status)
    text = stream.getvalue()
    assert text.count("\n") == 1 and "\r" not in text
    assert text == ("Downloading  [####################]  4/4  100%  ok 1  cached 1  skipped 1  failed 1"
                    "  0.8/s  done in 4s\n")


def test_quiet_on_a_tty_is_also_one_line():
    stream = Tty()
    with Progress(3, "Scanning", stream=stream, quiet=True) as bar:
        bar.advance(3)
    assert stream.getvalue().count("\n") == 1 and "\r" not in stream.getvalue()


def test_tty_redraws_one_line_at_most_10_per_second():
    stream, clock = Tty(), Clock()
    with Progress(2612, "Downloading", stream=stream, clock=clock) as bar:
        bar.advance(52, "cached")
        for _ in range(100):                     # 100 advances within 0.05 s: no redraws
            clock.now += 0.0005
            bar.advance(1, "ok")
        clock.now += 1.0
        assert "ETA --" in bar.line()            # first 3 seconds
        clock.now += 3.0
        bar.advance(1, "failed")
        assert "ETA" in bar.line() and "ETA --" not in bar.line()
    text = stream.getvalue()
    assert text.count("\r") == 3                 # start, one redraw after 4 s, final line
    assert text.endswith("\n") and text.count("\n") == 1
    assert "153/2,612" in text and "cached 52" in text and "failed 1" in text
    assert "done in 4s" in text


def test_eta_uses_the_rate_without_cached():
    clock = Clock()
    bar = Progress(1000, "x", stream=io.StringIO(), clock=clock).__enter__()
    bar.advance(500, "cached")
    clock.now += 10
    bar.advance(100, "ok")                       # 10/s on real work
    assert bar.eta() == "40s" and "10.0/s" in bar.line()


def test_ctrl_c_inside_a_bar():
    stream = io.StringIO()
    with pytest.raises(KeyboardInterrupt):
        with Progress(2612, "Downloading", stream=stream) as bar:
            bar.advance(1240)
            raise KeyboardInterrupt
    assert stream.getvalue().endswith("Stopped by user after 1,240/2,612\n") and bar.interrupted


def test_failures_report_and_file(tmp_path):
    stream = io.StringIO()
    rep = Reporter(stream=stream, out_dir=tmp_path)
    failed = {f"F{i:02d}.NS": "No Yahoo data" for i in range(25)}
    path = rep.failures(failed, {"OLD.NS": "No Yahoo data (marked 3h ago)"}, "2026-12-04")
    text = stream.getvalue()
    assert path == tmp_path / "failed_2026-12-04.txt"
    assert "Failed: 25 symbols (full list:" in text and "  +5 more" in text
    assert "F19" in text and "F20" not in text and ".NS" not in text
    saved = path.read_text()
    assert saved.count("FAILED") == 25 and "SKIPPED  OLD" in saved
    assert rep.failures({}, {}, "2026-12-04") is None


# ---- DailyStore.update status counts with a mocked downloader -------------------

class Recorder:
    def __init__(self):
        self.events: list[tuple[int, str]] = []

    def advance(self, n=1, status="ok"):
        self.events.append((n, status))

    def count(self, status):
        return sum(n for n, s in self.events if s == status)


def test_update_counts_cached_ok_skipped_failed(tmp_path, monkeypatch):
    full = sessions("2026-10-01", "2026-12-04")
    truth = {"AAA.NS": make_frame(full, 100), "BBB.NS": make_frame(full, 200),
             "CCC.NS": make_frame(full, 300), "DDD.NS": make_frame(full, 400)}
    fake = FakeYahoo(truth)
    monkeypatch.setattr(yahoo.yf, "download", fake)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    downloader = YahooDownloader(unavailable_dir=tmp_path / "unavail")
    downloader._mark_unavailable("OLD.NS", "No Yahoo data")          # fresh marker -> skipped
    store = DailyStore(root=tmp_path / "hist", history_start="2026-10-01", downloader=downloader,
                       clock=lambda: SAT_DEC_5, chunk_size=2)
    save(store, "AAA.NS", truth["AAA.NS"])                            # up to date -> cached
    save(store, "BBB.NS", truth["BBB.NS"])                            # cached
    save(store, "CCC.NS", truth["CCC.NS"].loc[:"2026-11-27"])         # behind -> ok
    # DDD: no file -> full download, ok; DEAD: no Yahoo data -> failed; OLD: skipped

    rec = Recorder()
    summary = store.update(["AAA", "BBB", "CCC", "DDD", "DEAD", "OLD"], progress=rec)
    assert (rec.count("cached"), rec.count("ok"), rec.count("skipped"), rec.count("failed")) == (2, 2, 1, 1)
    assert sum(n for n, _ in rec.events) == 6                          # every symbol counted once
    assert summary["cached"] == 2 and list(summary["failed_reasons"]) == ["DEAD.NS"]
    assert list(summary["skipped"]) == ["OLD.NS"] and "marked" in summary["skipped"]["OLD.NS"]
    assert all("AAA.NS" not in tickers and "BBB.NS" not in tickers for tickers, _ in fake.calls)

    # --refresh downloads the cached ones again
    fake.calls.clear()
    rec = Recorder()
    store.update(["AAA", "BBB"], progress=rec, refresh=True)
    assert rec.count("cached") == 0 and rec.count("ok") == 2
    assert sorted(t for tickers, _ in fake.calls for t in tickers) == ["AAA.NS", "BBB.NS"]


def test_update_keeps_saved_chunks_on_ctrl_c(tmp_path, monkeypatch):
    full = sessions("2026-10-01", "2026-12-04")
    truth = {f"S{i}.NS": make_frame(full, 100 + i) for i in range(4)}
    fake = FakeYahoo(truth)
    calls = {"n": 0}

    def download(tickers, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return fake(tickers, **kw)
    monkeypatch.setattr(yahoo.yf, "download", download)
    store = DailyStore(root=tmp_path / "hist", history_start="2026-10-01",
                       downloader=YahooDownloader(unavailable_dir=tmp_path / "u"),
                       clock=lambda: SAT_DEC_5, chunk_size=2)
    with pytest.raises(KeyboardInterrupt):
        store.update([f"S{i}" for i in range(4)])
    assert sorted(store.symbols()) == ["S0.NS", "S1.NS"]                  # first chunk saved
    assert store.last_summary["interrupted"] and store.last_summary["full_downloads"] == 2
    assert isinstance(store.load("S0"), pd.DataFrame)


# ---- source records (data_store_meta.json) --------------------------------------

def test_every_save_records_its_source(tmp_path, monkeypatch):
    import json
    full = sessions("2026-10-01", "2026-12-04")
    truth = {"AAA.NS": make_frame(full, 100), "BBB.NS": make_frame(full, 200)}
    monkeypatch.setattr(yahoo.yf, "download", FakeYahoo(truth))
    store = DailyStore(root=tmp_path / "hist", history_start="2026-10-01",
                       downloader=YahooDownloader(unavailable_dir=tmp_path / "u"), clock=lambda: SAT_DEC_5)
    save(store, "AAA.NS", truth["AAA.NS"].loc[:"2026-11-27"])       # 5 rows behind
    save(store, "OLD.NS", truth["BBB.NS"])                           # never saved by the store: legacy
    store.update(["AAA", "BBB"])
    meta = json.loads((store.root / "data_store_meta.json").read_text())
    assert meta["AAA.NS"]["source"] == "yahoo" and meta["AAA.NS"]["rows_added"] == 5
    assert meta["BBB.NS"]["rows_added"] == len(full) and meta["BBB.NS"]["last_bar_date"] == "2026-12-04"
    assert meta["AAA.NS"]["last_downloaded_at"].endswith("+05:30")
    assert store.sources(["AAA", "BBB", "OLD", "MISSING"]) == {"yahoo": 2, "legacy": 1}


def test_header_provider_sources_and_stale_warning():
    from pa_scanner.terminal import render
    from tests.test_terminal import frame
    df = frame([])
    df.attrs.update(provider="yahoo", update={"downloaded": 1933, "cached": 496, "failed": 0, "skipped": 0},
                    sources={"legacy": 52, "yahoo": 2540, "nse_eod": 20}, with_data=2612, stale=100)
    text = render(df, "all_nse", color=True)
    assert "Provider      : yahoo (1,933 downloaded, 496 cached, 0 failed, 0 skipped)" in text
    assert "Data source   : yahoo 2,540, nse_eod 20, legacy 52" in text
    assert "WARNING" not in text                                      # 3.8% stale
    df.attrs.update(stale=200, provider="offline", data_as_of="2026-12-04")
    text = render(df, "all_nse", color=True)
    assert "\033[33mWARNING: 200 of 2,612 stored symbols (7.7%) end before Fri 4 Dec 2026" in text
    assert "\033[33mOFFLINE: no downloads, using stored data as of Fri 4 Dec 2026" in text
    assert "Provider" not in text


# ---- completeness rule: last date current is not enough ------------------------

def _store_with(tmp_path, monkeypatch, truth, history_start="2026-10-01"):
    fake = FakeYahoo(truth)
    monkeypatch.setattr(yahoo.yf, "download", fake)
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    store = DailyStore(root=tmp_path / "hist", history_start=history_start,
                       downloader=YahooDownloader(unavailable_dir=tmp_path / "u"), clock=lambda: SAT_DEC_5)
    return store, fake


def test_current_file_with_26_rows_is_backfilled(tmp_path, monkeypatch):
    import datetime as dt
    full = sessions("2026-06-01", "2026-12-04")                        # ~130 sessions on Yahoo
    truth = {"OLDCO.NS": make_frame(full, 100), "NEWCO.NS": make_frame(full[-26:], 50)}
    store, fake = _store_with(tmp_path, monkeypatch, truth, history_start="2026-06-01")
    save(store, "OLDCO.NS", truth["OLDCO.NS"].iloc[-26:])               # last date current, only 26 rows
    save(store, "NEWCO.NS", truth["NEWCO.NS"])                          # 26 rows, but listed 26 sessions ago
    listed = {"OLDCO.NS": dt.date(2010, 1, 1), "NEWCO.NS": full[-26].date() - dt.timedelta(days=2)}

    plan = store.plan(["OLDCO", "NEWCO"], listing_dates=listed)
    assert plan.backfill == ["OLDCO.NS"] and plan.cached == ["NEWCO.NS"]
    rec = Recorder()
    summary = store.update(["OLDCO", "NEWCO"], progress=rec, listing_dates=listed)
    assert rec.count("backfilled") == 1 and rec.count("cached") == 1
    assert summary["backfilled"] == ["OLDCO.NS"]
    assert len(store.load("OLDCO")) == len(full) and fake.calls == [(["OLDCO.NS"], "2026-06-01")]

    fake.calls.clear()                                                  # now complete: cached
    assert store.plan(["OLDCO", "NEWCO"], listing_dates=listed).cached == ["OLDCO.NS", "NEWCO.NS"]


def test_backfill_is_not_repeated_when_yahoo_has_nothing_earlier(tmp_path, monkeypatch):
    import datetime as dt
    full = sessions("2026-08-18", "2026-12-04")                        # Yahoo .NS starts 18 Aug
    truth = {"BSEMOVE.NS": make_frame(full, 80)}
    store, fake = _store_with(tmp_path, monkeypatch, truth, history_start="2026-01-01")
    save(store, "BSEMOVE.NS", truth["BSEMOVE.NS"])
    listed = {"BSEMOVE.NS": dt.date(2026, 4, 20)}                       # NSE listing 4 months earlier
    assert store.plan(["BSEMOVE"], listing_dates=listed).backfill == ["BSEMOVE.NS"]
    store.update(["BSEMOVE"], listing_dates=listed)                     # full download: same 18 Aug start
    plan = store.plan(["BSEMOVE"], listing_dates=listed)
    assert plan.backfill == [] and plan.cached == ["BSEMOVE.NS"]       # full_history_from recorded


def test_required_first_is_listing_plus_5_sessions():
    import datetime as dt
    store = DailyStore(history_start="2017-01-01")
    assert store.required_first(None) == dt.date(2017, 1, 6)            # Sun 1 Jan + 5 sessions
    assert store.required_first(dt.date(2010, 5, 5)) == dt.date(2017, 1, 6)
    assert store.required_first(dt.date(2026, 11, 27)) == dt.date(2026, 12, 4)   # Fri + 5 sessions
