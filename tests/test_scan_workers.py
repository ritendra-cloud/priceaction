"""The scan gives the same results in worker processes as in this one."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pandas.testing as pdt

from pa_scanner import scanner, zones
from pa_scanner.config import FOOTPRINT_DEFAULTS, Settings
from pa_scanner.data.calendar import latest_completed_session
from pa_scanner.data.store import DailyStore


def _store(tmp_path, stocks=8):
    now = dt.datetime.now(dt.timezone.utc)
    end = latest_completed_session(now)
    (tmp_path / "equities").mkdir()
    (tmp_path / "benchmark").mkdir()
    for i in range(stocks + 1):
        rng = np.random.default_rng(i)
        close = 200 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, 420)))
        open_ = np.r_[200, close[:-1]] * np.exp(rng.normal(0, 0.005, 420))
        frame = pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * 1.01,
                              "Low": np.minimum(open_, close) * 0.99, "Close": close, "Volume": 5e6},
                             index=pd.bdate_range(end=end, periods=420, name="Date"))
        name = "benchmark/^NSEI" if i == stocks else f"equities/S{i}.NS"
        frame.to_parquet(tmp_path / f"{name}.parquet")
    return DailyStore(root=tmp_path, clock=lambda: now)


def test_workers_give_the_same_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "MIN_PARALLEL", 2)
    monkeypatch.setattr(scanner, "listing_dates", dict)
    store = _store(tmp_path)
    symbols = [*(f"S{i}" for i in range(8)), "NOFILE"]

    def go(jobs):
        return zones.collect(Settings(disabled_setups=[]), symbols=symbols, update=False, store=store, backtest=True,
                             early_cfg=dict(FOOTPRINT_DEFAULTS), always=["S1", "S2"], jobs=jobs, lookback=5)
    (rows1, one), (rows2, two) = go(1), go(2)
    assert one.attrs["scanned"] == 8 and one.attrs["skipped"] == {"no_data": 1}
    assert len(one) and set(one.attrs["curated_events"]) == {"S1", "S2"}
    for key in ("scanned", "skipped", "eligible", "skipped_rows", "data_as_of", "stale_symbols"):
        assert one.attrs[key] == two.attrs[key], key
    assert repr(one.attrs["early"]) == repr(two.attrs["early"])
    assert repr(one.attrs["curated_events"]) == repr(two.attrs["curated_events"])
    for a, b in ((one, two), (rows1, rows2)):
        a.attrs = b.attrs = {}
        pdt.assert_frame_equal(a, b)


def test_worker_count():
    assert scanner.worker_count(3) == 3
    assert 1 <= scanner.worker_count() <= 8


def test_a_dead_worker_pool_is_finished_in_this_process(tmp_path, monkeypatch, caplog):
    class Pool:
        def __init__(self, *args, **kw): pass
        def shutdown(self, **kw): pass

        def map(self, fn, work, chunksize):
            yield from work[:3]
            raise scanner.BrokenProcessPool("killed")
    monkeypatch.setattr(scanner, "ProcessPoolExecutor", Pool)
    monkeypatch.setattr(scanner, "_one_stock", lambda job, store, *item: item)
    monkeypatch.setattr(scanner, "MIN_PARALLEL", 2)
    work = [(i,) for i in range(10)]
    assert list(scanner._each_stock(None, _store(tmp_path, 1), work, 4)) == work
    assert "other 7 stocks" in caplog.text


def test_workers_leave_ctrl_c_to_the_parent(tmp_path):
    import signal
    from types import SimpleNamespace
    old = signal.getsignal(signal.SIGINT)
    try:
        scanner._start_worker(SimpleNamespace(on_stock=None), tmp_path, "2017-01-01", dt.datetime.now(dt.timezone.utc))
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    finally:
        signal.signal(signal.SIGINT, old)
        scanner._WORKER.clear()


def test_ctrl_c_is_off_only_while_workers_start():
    import signal
    before = signal.getsignal(signal.SIGINT)
    with scanner._no_ctrl_c():
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    assert signal.getsignal(signal.SIGINT) is before
