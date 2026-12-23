"""Journal rows after Yahoo re-adjusts a stock's history, after a demerger, and while open."""

from __future__ import annotations

import pandas as pd
import pytest

from pa_scanner import journal
from pa_scanner.data.store import after_break
from tests.test_journal import SIGNAL_BAR, bars, entry_row

RUN = [SIGNAL_BAR, (99, 101, 98.5, 100.5), (100.5, 103, 100, 102), (102, 104, 101, 103)]


def split(df, factor):
    out = df.copy()
    out[["open", "high", "low", "close"]] /= factor
    return out


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_a_later_split_does_not_change_the_outcome(side):
    levels = {} if side == "BUY" else dict(entry="98.45", stop="103.50", t1="93.40", t2="88.35", t3="83.30")
    row = entry_row(side=side, close="99.00", **levels)
    if side == "SELL":
        row["expiry"] = "3"
    df = bars([SIGNAL_BAR, (99, 101, 98, 100.5), (100.5, 103, 100, 102), (102, 103, 101, 102.5)])
    assert journal.resolve(row, split(df, 5)) == journal.resolve(row, df)
    assert journal.resolve(row, df)["status"] == "open"


def test_open_trades_are_marked_to_the_last_close():
    out = journal.resolve(entry_row(close="99.00"), bars(RUN))
    assert out["status"] == "open" and "r_scaled" not in out
    assert float(out["r_now"]) == pytest.approx((3 - 0.1) / 5, abs=1e-4)          # 103 against a fill of 100


def test_part_of_the_position_out_at_t1_counts_in_r_now():
    out = journal.resolve(entry_row(), bars([*RUN, (103, 106, 102, 104)]))
    assert float(out["r_now"]) == pytest.approx(((5 + 4 + 4) / 3 - 0.1) / 5, abs=1e-4)


def test_r_now_equals_r_scaled_once_closed():
    out = journal.resolve(entry_row(), bars([SIGNAL_BAR, (99, 101, 98.5, 100.5), (100, 101, 94, 95)]))
    assert out["status"] == "closed" and out["r_now"] == out["r_scaled"]


def test_a_demerger_ends_the_trade_at_the_last_close_before_it():
    full = bars([*RUN, *[(50, 51, 48, 49)] * 5])

    class Store:
        def load(self, symbol, full_=False, **kw):
            return full if kw.get("full") else after_break(full)
    row = entry_row(close="99.00")
    use, ended = journal.bars_for(row, Store(), Store().load("ABC"))
    assert ended and use.index[-1] == full.index[3]
    out = journal.resolve(row, use, ended=ended)
    assert out["status"] == "closed" and float(out["r_scaled"]) == pytest.approx((3 - 0.1) / 5, abs=1e-4)
    # a row logged after the break uses the bars after it
    later = entry_row(signal_date=full.index[5].date().isoformat())
    assert journal.bars_for(later, Store(), Store().load("ABC"))[1] is False


def test_an_order_still_waiting_at_a_demerger_expires():
    use = bars([SIGNAL_BAR, (98, 99, 97, 98)])
    assert journal.resolve(entry_row(expiry="5"), use, ended=True) == {"status": "expired"}


def test_too_early_needs_trades_and_calendar_days():
    assert journal.too_early(346, ["2026-12-04", "2026-12-23"])
    assert journal.too_early(50, ["2026-09-01", "2026-12-23"])
    assert not journal.too_early(346, ["2026-09-01", "2026-12-23"])


def test_a_small_rounding_difference_is_left_alone():
    df = bars(RUN)
    assert journal.align(entry_row(close="99.00"), df) is df
    assert journal.align(entry_row(close="99.004"), df) is df
    assert isinstance(journal.align(entry_row(close="101.00"), df), pd.DataFrame)


def test_a_fresh_break_does_not_close_the_trade_yet():
    """Yahoo sometimes adjusts a split a few days late: closing at once could never be undone."""
    full = bars([*RUN, (50, 51, 48, 49)])

    class Store:
        def load(self, symbol, full=False):
            return bars([*RUN, (50, 51, 48, 49)]) if full else after_break(bars([*RUN, (50, 51, 48, 49)]))
    row = entry_row(close="99.00")
    use, ended = journal.bars_for(row, Store(), Store().load("ABC"))
    assert not ended and use.index[-1] == full.index[3]
    assert journal.resolve(row, use, ended=ended)["status"] == "open"


def test_the_logged_close_belongs_to_the_data_date():
    """A signal from an earlier bar is logged with the last bar's close: no split, no scaling."""
    df = bars(RUN)
    row = entry_row(close="100.50", data_date=df.index[1].date().isoformat())
    assert journal.align(row, df) is df


def test_the_report_values_open_rows_on_the_given_store(tmp_path):
    path = tmp_path / "j.csv"
    row = {**dict.fromkeys(journal.COLUMNS, ""), **entry_row(close="99.00"), "status": "open", "r_now": "0.1"}
    journal._rewrite([row], path)
    before = path.read_bytes()

    class Store:
        def load(self, symbol, full=False):
            return bars(RUN)
    assert journal.frame(path)["r_now"].iloc[0] == 0.1
    assert journal.frame(path, Store())["r_now"].iloc[0] == pytest.approx((3 - 0.1) / 5, abs=1e-4)
    assert path.read_bytes() == before


def test_adding_rows_after_a_cut_off_file_loses_none(tmp_path):
    path = tmp_path / "j.csv"
    rows = [{**dict.fromkeys(journal.COLUMNS, ""), **entry_row(), "symbol": s} for s in ("AAA", "BBB", "CCC")]
    journal._append(rows[:2], path)
    path.write_bytes(path.read_bytes()[:-20])
    journal._append(rows[2:], path)
    assert [r["symbol"] for r in journal.read(path)] == ["AAA", "BBB", "CCC"]
