"""`pa dips`: the rule, hand-checked order outcomes, and a paper test that cannot be filled in afterwards."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from pa_scanner import dips
from pa_scanner.data.calendar import IST, is_nse_session
from pa_scanner.data.store import MASTER_INDEX

SESSIONS = pd.DatetimeIndex([d for d in pd.bdate_range("2024-06-03", "2026-03-31") if is_nse_session(d.date())], name="date")
NAMES = [f"S{i:02d}.NS" for i in range(40)]
DAY = pd.Timestamp("2026-03-10")


class Store:
    def __init__(self, data, until=None):
        self.data = {k: v.loc[:until] for k, v in data.items()}

    def load(self, symbol, full=False):
        if symbol not in self.data:
            raise FileNotFoundError(symbol)
        return self.data[symbol]


@pytest.fixture(scope="module")
def data():
    """40 stocks, S39 strongest; S36-S39 fall three days in a row up to DAY."""
    rng, out, at = np.random.default_rng(2), {}, SESSIONS.get_loc(DAY)
    for i, name in enumerate([MASTER_INDEX, *NAMES]):
        change = rng.normal(0.006 + 0.0002 * (i - 36) if i >= 37 else 0.0, 0.01, len(SESSIONS))
        change[at - 8:at + 1] = 0.004
        if i >= 37:
            change[at - 2:at + 1] = -0.03
        close = 200 * np.exp(np.cumsum(change))
        open_ = np.r_[200, close[:-1]]
        out[name] = pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.004,
                                  "low": np.minimum(open_, close) * 0.996, "close": close, "volume": 1e6}, index=SESSIONS)
    return out


def at(hour, day=DAY):
    return dt.datetime.combine(day.date(), dt.time(hour), IST)


def test_the_rule_finds_the_dips_and_uses_no_later_bar(data):
    full, cut = dips.load(Store(data), NAMES), dips.load(Store(data, DAY), NAMES)
    found = dips.orders(cut, DAY)
    assert set(found.index) == set(NAMES[36:])
    assert found["strength"].is_monotonic_decreasing
    pd.testing.assert_frame_equal(dips.orders(full, DAY), found)
    r = found.iloc[0]
    assert r["limit"] == pytest.approx(r["close"] - 0.5 * r["atr"])
    assert r["target"] == pytest.approx(r["limit"] * 1.05) and r["stop"] == pytest.approx(r["limit"] - 3 * r["atr"])


def one(*bars):
    """A signal with close 100 and ATR 4 (limit 98, stop 86, target 102.9), then ``bars`` (o, h, l, c)."""
    index = SESSIONS[:len(bars) + 1]
    rows = [(100, 101, 99, 100), *bars]
    p = {k: pd.DataFrame({"A": [float(r[i]) for r in rows]}, index=index) for i, k in enumerate(dips.FIELDS)}
    p["atr"] = pd.DataFrame({"A": 4.0}, index=index)
    state, net, _ = dips.outcomes(p, index[0], ["A"]).loc["A"]
    return state, net


FLAT = (98, 99, 97, 98)


@pytest.mark.parametrize("bars,state,result", [
    ([], "waiting", None),
    ([(100, 101, 97.95, 100)], "not filled", None),                         # only touched: 0.1% below is asked for
    ([(100, 104, 97, 99)], "open", 99 / 98),                                # that day's high may be before the fill
    ([(97, 103, 96, 102)], "target", 1.05),                                 # filled at the open, at 97
    ([FLAT, (98, 103, 97, 102)], "target", 1.05),
    ([FLAT, (106, 107, 105, 106)], "target", 106 / 98),                     # opens above the target
    ([FLAT, (98, 103, 85, 90)], "stop", 86 / 98),                           # both in one bar: the stop
    ([FLAT, (80, 82, 79, 81)], "stop", 80 / 98),                            # opens below the stop
    ([(90, 90, 90, 90), (81, 81, 81, 81), (75, 80, 74, 79)], "stop", 75 / 90),          # locked down twice: no way out
    ([FLAT, FLAT, FLAT, FLAT, (90, 90, 90, 90), (92, 95, 91, 94)], "time", 92 / 98),    # locked on day 5
    ([FLAT, FLAT, FLAT, FLAT, (98, 99, 97, 97.5), (120, 121, 119, 120)], "time", 97.5 / 98),
])
def test_outcomes_by_hand(bars, state, result):
    got, net = one(*bars)
    assert got == state
    assert np.isnan(net) if result is None else net == pytest.approx(result - 1 - dips.COST)


def test_orders_are_saved_once_and_only_count_before_the_open(data, tmp_path):
    path = tmp_path / dips.FILE
    text = dips.report(Store(data, DAY), NAMES, path, {"S39"}, now=at(19))
    assert "not for real money" in text and "FALLING" in text and "S39*" in text and "Limit orders for Wed 11 Mar" in text
    before = path.read_bytes()
    dips.report(Store(data, DAY), NAMES, path, now=at(20))
    assert path.read_bytes() == before
    assert dips.on_time("2026-03-10", "2026-03-10T19:00") and dips.on_time("2026-03-10", "2026-03-11T09:14")
    assert not dips.on_time("2026-03-10", "2026-03-11T09:15")
    rows = dips.read(path)
    p = dips.load(Store(data), NAMES, "2026-03-10")
    assert len(dips.score(p, rows)) == 4
    assert dips.score(p, rows.assign(saved_at="2026-03-12T10:00")).empty


def test_controls_are_the_other_stocks(data):
    p = dips.load(Store(data), NAMES, "2026-03-10")
    p["atr"].loc[DAY] = p["close"].loc[DAY] * 0.02                       # one volatility group
    got = dips.outcomes(p, DAY, NAMES)["net"]
    others = got.drop(NAMES[36:]).mean()
    assert dips.controls(p, DAY)[NAMES[38]] == pytest.approx(others)


def test_half_updated_prices_show_and_save_nothing(data, tmp_path):
    store = Store(data, DAY)
    for name in NAMES[:20]:
        store.data[name] = store.data[name].iloc[:-1]
    assert "not in yet" in dips.report(store, NAMES, tmp_path / dips.FILE, now=at(19))
    assert not (tmp_path / dips.FILE).exists()


def test_an_order_whose_stock_disappears_is_reported(data, tmp_path):
    path = tmp_path / dips.FILE
    dips.report(Store(data, DAY), NAMES, path, now=at(19))
    left = Store(data)
    del left.data[NAMES[39]]
    assert "1 orders have no stored prices" in dips.report(left, NAMES, path, now=at(19, SESSIONS[-1]))


def test_saved_prices_are_scored_not_todays_rule(data, tmp_path, monkeypatch):
    path = tmp_path / dips.FILE
    dips.report(Store(data, DAY), NAMES, path, now=at(19))
    rows = dips.read(path)
    before = dips.score(dips.load(Store(data), NAMES, "2026-03-10"), rows)["net"]
    monkeypatch.setattr(dips, "TARGET", 0.01)
    p = dips.load(Store(data), NAMES, "2026-03-10")
    pd.testing.assert_series_equal(dips.score(p, rows)["net"], before)
    half = {k: v.assign(**{c: v[c] / 2 for c in dips.FIELDS}, volume=v["volume"] * 2) for k, v in data.items()}      # a 1:2 split since
    after = dips.score(dips.load(Store(half), NAMES, "2026-03-10"), rows)["net"]
    assert np.allclose(after, before, atol=2e-3, equal_nan=True)


def test_a_stock_in_free_fall_is_left_out_with_the_reason(data, tmp_path):
    store = Store(data, DAY)
    x = store.data[NAMES[39]] = store.data[NAMES[39]].copy()
    x.loc[x.index[-1], ["open", "high", "low", "close"]] = x["close"].iloc[-2] * 0.8
    y = store.data[NAMES[38]] = store.data[NAMES[38]].copy()
    y.loc[y.index[-1], ["high", "low", "close"]] = [y["close"].iloc[-2], y["close"].iloc[-2] * 0.86, y["close"].iloc[-2] * 0.87]
    text = dips.report(store, NAMES, tmp_path / dips.FILE, now=at(19))
    assert "S39 locked at its lower limit" in text and "S38 fell 13% in one day" in text
    assert set(dips.read(tmp_path / dips.FILE)["symbol"]) == {NAMES[36], NAMES[37]}


def test_old_prices_and_late_runs(data, tmp_path):
    path = tmp_path / dips.FILE
    old = dips.report(Store(data, DAY), NAMES, path, now=at(16, SESSIONS[SESSIONS.get_loc(DAY) + 1]))
    assert "Run `pa` first" in old and "BUY LIMIT" not in old
    late = dips.report(Store(data, DAY), NAMES, path, now=at(12, SESSIONS[SESSIONS.get_loc(DAY) + 1]))
    assert "BUY LIMIT" in late and "would not count" in late and not path.exists()


def test_a_file_changed_by_hand_is_named_and_left_alone(data, tmp_path):
    path = tmp_path / dips.FILE
    dips.report(Store(data, DAY), NAMES, path, now=at(19))
    path.write_text(path.read_text().replace("2026-03-10,", "10/03/26,"))
    before = path.read_bytes()
    assert "was changed" in dips.report(Store(data, DAY), NAMES, path, now=at(19)) and path.read_bytes() == before


def test_quantity_risks_what_the_config_allows(data):
    text = dips.report(Store(data, DAY), NAMES, "/nonexistent/x.csv", now=at(12, SESSIONS[SESSIONS.get_loc(DAY) + 1]),
                       capital=1_000_000)
    line = next(x for x in text.splitlines() if x.startswith("1 "))
    assert "Rs " in line and max(map(len, text.splitlines())) <= 150


def test_prices_are_on_the_price_step(data):
    index = SESSIONS[:25]
    for step, base in ((0.05, 354.6), (0.1, 1250.3), (0.01, 98.37), (5.0, 41235.0)):
        p = {k: pd.DataFrame({"A": base + step * np.arange(25) * (i + 1)}, index=index) for i, k in enumerate(dips.FIELDS)}
        assert dips.tick(p, "A") == step


def test_an_open_stock_is_not_listed_again(data):
    p = dips.load(Store(data, DAY), NAMES)
    assert NAMES[39] not in dips.listed(p, DAY, {NAMES[39]}).index and len(dips.listed(p, DAY)) == 4


def test_the_pass_mark():
    days = pd.bdate_range("2026-01-01", periods=80).strftime("%Y-%m-%d")
    rng = np.random.default_rng(1)
    rows = pd.DataFrame({"signal_date": np.repeat(days, 3), "net": rng.normal(0.02, 0.02, 240), "control": 0.0})
    assert "PASSED" in dips.verdict(rows) and "FAILED" in dips.verdict(rows.assign(net=rows["net"] - 0.03))
    assert "FAILED" in dips.verdict(rows.assign(control=rows["net"])) and "Too early" in dips.verdict(rows[:150])
