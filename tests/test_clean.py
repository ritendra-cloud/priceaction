"""The bar-cleaning rule, the session master, the calendar check and the BSE splice."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from pa_scanner.data.bse import splice_bse
from pa_scanner.data.calendar import calendar_vs_index, is_nse_session
from pa_scanner.data.store import DailyStore, clean_bars
from pa_scanner.scanner import skip_check
from tests.test_store import SAT_DEC_5, save

BUDGET_SAT = pd.Timestamp("2025-02-01")
HOLIDAY = pd.Timestamp("2025-02-26")                                   # Mahashivratri, NSE holiday


def bars(dates, flat_on=(), zero_vol_on=()):
    idx = pd.DatetimeIndex(pd.to_datetime(dates))
    n = len(idx)
    close = 100 + np.arange(n, dtype=float)
    f = pd.DataFrame({"Open": close - 1, "High": close + 1, "Low": close - 2, "Close": close,
                      "Volume": np.full(n, 1e5)}, index=idx)
    for d in flat_on:
        f.loc[pd.Timestamp(d), ["Open", "High", "Low", "Close", "Volume"]] = [99.0, 99.0, 99.0, 99.0, 0.0]
    for d in zero_vol_on:
        f.loc[pd.Timestamp(d), "Volume"] = 0.0
    return f


def index_dates():
    """^NSEI-like sessions Jan-Mar 2025: weekdays minus holidays, plus Budget Saturday."""
    days = pd.bdate_range("2025-01-01", "2025-03-28")
    return [d for d in days if is_nse_session(d.date())] + [BUDGET_SAT]


def test_holiday_and_flat_zero_volume_bars_are_dropped():
    sessions = frozenset(pd.DatetimeIndex(index_dates()))
    dates = sorted(sessions | {HOLIDAY})
    frame = bars(dates, flat_on=["2025-03-04"], zero_vol_on=["2025-03-05"])
    frame.loc[HOLIDAY, ["Open", "High", "Low", "Close", "Volume"]] = [99.0, 99.0, 99.0, 99.0, 0.0]
    out, report = clean_bars(frame, sessions, first_valid=min(sessions))
    assert HOLIDAY not in out.index and pd.Timestamp("2025-03-04") not in out.index
    assert pd.Timestamp("2025-03-05") in out.index                       # zero volume but a real range: kept
    assert BUDGET_SAT in out.index                                       # special session kept
    assert report == {"non_session": 1, "flat_zero_volume": 1, "zero_volume_kept": 1}


def test_bars_before_the_master_calendar_are_not_judged():
    sessions = frozenset(pd.DatetimeIndex(index_dates()))
    frame = bars(["2016-12-31", "2025-01-02"])                           # a Saturday before the index starts
    out, report = clean_bars(frame, sessions, first_valid=min(sessions))
    assert len(out) == 2 and report["non_session"] == 0


def test_store_uses_nsei_as_master_and_cleans_on_load_and_save(tmp_path):
    store = DailyStore(root=tmp_path / "hist", clock=lambda: dt.datetime(2025, 3, 29, 12, tzinfo=dt.timezone.utc))
    nsei = bars(index_dates())
    save(store, "^NSEI", nsei)                                           # file written directly (raw)
    stock = bars(sorted(set(index_dates()) | {HOLIDAY}), flat_on=["2025-03-04"])
    save(store, "ABC.NS", stock)

    assert BUDGET_SAT in store.load("^NSEI").index                       # the index itself is never cut
    loaded = store.load("ABC")
    assert HOLIDAY not in loaded.index and BUDGET_SAT in loaded.index
    assert pd.Timestamp("2025-03-04") not in loaded.index
    assert store.clean_reports["ABC.NS"] == {"non_session": 1, "flat_zero_volume": 1, "zero_volume_kept": 0}

    store._save("ABC.NS", stock)                                          # every save goes through the rule
    assert HOLIDAY not in pd.read_parquet(store.path("ABC")).index


def test_clean_all_rewrites_files_and_keeps_a_backup(tmp_path):
    store = DailyStore(root=tmp_path / "hist", clock=lambda: SAT_DEC_5)
    save(store, "^NSEI", bars(index_dates()))
    save(store, "ABC.NS", bars(sorted(set(index_dates()) | {HOLIDAY}), flat_on=["2025-03-04"]))
    report = store.clean_all()
    assert (report["files"], report["changed"], report["non_session"], report["flat_zero_volume"]) == (2, 1, 1, 1)
    assert HOLIDAY not in pd.read_parquet(store.path("ABC")).index
    backup = sorted(tmp_path.glob("hist_backup_*"))
    assert len(backup) == 1 and HOLIDAY in pd.read_parquet(backup[0] / "equities" / "ABC.NS.parquet").index
    assert store.load_meta()["ABC.NS"]["clean"]["flat_zero_volume"] == 1
    assert store.clean_all()["changed"] == 0                             # idempotent, backup not copied again


def test_calendar_vs_index():
    idx = index_dates()
    assert calendar_vs_index(idx) == {"holiday_but_traded": [], "no_bar_but_session": []}
    r = calendar_vs_index([d for d in idx if d != pd.Timestamp("2025-03-03")] + [HOLIDAY])
    assert r == {"holiday_but_traded": [HOLIDAY.date()], "no_bar_but_session": [dt.date(2025, 3, 3)]}


# ---- BSE splice ---------------------------------------------------------------------

def contract(dates, base=100.0):
    idx = pd.DatetimeIndex(pd.to_datetime(dates), name="date")
    close = base + np.arange(len(idx), dtype=float)
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close,
                         "volume": 1e5}, index=idx)


def test_splice_prepends_bse_bars():
    days = pd.bdate_range("2026-01-01", periods=40)
    bse = contract(days)
    nse = contract(days[30:], base=130.0)                                # same closes as BSE on overlap
    out, message = splice_bse(nse, bse)
    assert len(out) == 40 and out.attrs["bse_rows"] == 30 and out.index.is_unique
    assert "30 BSE bars" in message
    pd.testing.assert_frame_equal(out.iloc[30:], nse, check_freq=False)  # NSE rows untouched


def test_splice_refused_when_closes_differ():
    days = pd.bdate_range("2026-01-01", periods=40)
    bse = contract(days)
    nse = contract(days[30:], base=130.0 * 1.02)                         # 2% apart
    out, message = splice_bse(nse, bse)
    assert out is None and "median BSE/NSE close difference 1.9%" in message


def test_splice_tolerates_one_odd_day():
    days = pd.bdate_range("2026-01-01", periods=40)
    bse = contract(days)
    nse = contract(days[30:], base=130.0)
    nse.loc[days[31], "close"] *= 1.05                                   # one day 5% apart, median 0%
    out, _ = splice_bse(nse, bse)
    assert out is not None and out.attrs["bse_rows"] == 30


def test_splice_nothing_earlier_and_turnover_uses_nse_only():
    days = pd.bdate_range("2026-01-01", periods=40)
    out, message = splice_bse(contract(days), contract(days))
    assert out is None and "no BSE bars before" in message
    from tests.test_scanner import settings
    s = settings(min_bars=30, min_price=10, min_avg_turnover_cr=5)
    nse = contract(days[30:], base=130.0)                                # 10 NSE bars, 1.3 cr turnover
    assert skip_check(nse, s, days[-1].date())[0] == "too_few_bars"
    assert skip_check(nse, s, days[-1].date(), bars=40)[0] == "low_turnover"   # spliced length passes
