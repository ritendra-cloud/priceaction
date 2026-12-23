"""Momentum study and `pa strength`: no look-ahead, hand-checkable portfolios, honest paper picks."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from pa_scanner import momentum_research as research
from pa_scanner import strength
from pa_scanner.data.calendar import is_nse_session
from pa_scanner.data.store import MASTER_INDEX

SESSIONS = pd.DatetimeIndex([d for d in pd.bdate_range("2024-01-01", "2026-03-31") if is_nse_session(d.date())],
                            name="date")
NAMES = [f"S{i:02d}.NS" for i in range(60)]


def frames(seed: int = 3) -> dict[str, pd.DataFrame]:
    rng, out = np.random.default_rng(seed), {}
    for i, name in enumerate([MASTER_INDEX, *NAMES]):
        close = 500 * np.exp(np.cumsum(rng.normal((i - 30) / 30000, 0.015, len(SESSIONS))))
        open_ = np.r_[500, close[:-1]]
        out[name] = pd.DataFrame({"open": open_, "high": np.maximum(open_, close), "low": np.minimum(open_, close),
                                  "close": close, "volume": 1e6}, index=SESSIONS)
    return out


class Store:
    def __init__(self, data, until=None):
        self.data = {k: v.loc[:until] for k, v in data.items()}

    def load(self, symbol, full=False):
        if symbol not in self.data:
            raise FileNotFoundError(symbol)
        return self.data[symbol]


@pytest.fixture(scope="module")
def data():
    return frames()


def small_panel(opens, closes) -> dict:
    index = SESSIONS[:len(closes["A"])]
    return {"open": pd.DataFrame(opens, index=index, dtype=float), "close": pd.DataFrame(closes, index=index, dtype=float)}


def test_equity_by_hand():
    panel = small_panel({"A": [10, 10, 11, 13], "B": [20, 20, 20, 20]}, {"A": [10, 11, 12, 15], "B": [20, 20, 20, 30]})
    days = [SESSIONS[0], SESSIONS[2]]
    run = research.equity("x", None, panel, days, picks={days[0]: ["A"], days[1]: ["B"]})
    c = research.COST
    first = (1 - c) * 13 / 10                       # A: bought at the open after day 0, sold at the open after day 2
    second = (1 - 2 * c) * 30 / 20                  # B: bought at that same open
    assert float((1 + run["ret"]).prod()) == pytest.approx(first * second)
    assert run.index.is_unique                      # the day after a month end belongs to one portfolio only
    assert run["traded"].tolist() == pytest.approx([1, 0, 2])


def test_equity_in_cash_earns_nothing():
    panel = small_panel({"A": [10, 10, 11, 12]}, {"A": [10, 11, 12, 12]})
    assert (research.equity("x", None, panel, [SESSIONS[0]], picks={})["ret"] == 0).all()


@pytest.mark.parametrize("name", ["ALL", *research.VARIANTS])
def test_picks_use_no_later_bar(data, name):
    day = pd.Timestamp("2025-10-31")
    full, cut = (research.load_panel(Store(data, until), NAMES) for until in (None, day))
    picks = research.select(name, research.features(full), full, day)
    assert picks == research.select(name, research.features(cut), cut, day)
    assert name != "M2" or len(picks) == research.TOP


def test_the_short_history_gives_the_same_picks(data):
    """`pa strength` loads HISTORY sessions only; the study used everything."""
    store = Store(data)
    full = research.load_panel(store, NAMES)
    panel, f = strength.load(store, NAMES)
    assert len(panel["close"]) == strength.HISTORY < len(full["close"])
    day = pd.Timestamp("2026-02-27")
    assert research.select("M2", f, panel, day) == research.select("M2", research.features(full), full, day)


def test_judge_needs_every_check():
    days = pd.bdate_range("2022-01-03", "2024-12-31")
    wave = np.where(np.arange(len(days)) % 2, 0.004, -0.004)
    runs = {k: pd.DataFrame({"ret": pd.Series(v, index=days)}) for k, v in {
        "ALL": 0.0005 + wave, "NIFTY": 0.0002 + wave, "good": 0.0010 + wave, "risky": 0.0010 + 5 * wave}.items()}
    assert research.judge("good", runs, "TEST")["passed"]
    risky = research.judge("risky", runs, "TEST")
    assert not risky["passed"] and "Sharpe above ALL" in risky["failed"]


def test_last_rebalance():
    index = SESSIONS
    last = lambda until: strength.last_rebalance(index[index <= until], dt.date(2026, 3, 31))      # noqa: E731
    assert last("2026-02-26") == pd.Timestamp("2026-01-30")          # February is not over
    assert last("2026-02-27") == pd.Timestamp("2026-02-27")          # its last session is in
    assert last("2026-03-10") == pd.Timestamp("2026-02-27")


def test_picks_are_saved_once_and_late_ones_do_not_count(data, tmp_path):
    path = tmp_path / strength.FILE
    assert "25 picks" in strength.save_due(Store(data, "2026-01-30"), NAMES, path, dt.date(2026, 1, 30))
    before = path.read_text()
    assert strength.save_due(Store(data, "2026-02-10"), NAMES, path, dt.date(2026, 2, 10)) is None
    assert path.read_text() == before
    assert "late" in strength.save_due(Store(data, "2026-03-20"), NAMES, path, dt.date(2026, 3, 20))
    picks = strength.read(path)
    assert set(picks["rebalance"]) == {"2026-01-30", "2026-02-27"}
    assert set(strength.counted(picks)["rebalance"]) == {"2026-01-30"}


def test_track_follows_the_saved_picks(data, tmp_path):
    path = tmp_path / strength.FILE
    path.write_text("rebalance,saved_on,portfolio,symbol\n2026-01-30,2026-01-30,M2,S01.NS\n"
                    "2026-01-30,2026-01-30,ALL,S01.NS\n2026-01-30,2026-01-30,ALL,S02.NS\n")
    assert strength.track(Store(data, "2026-01-30"), strength.read(path)) is None      # nothing traded yet
    got = strength.track(Store(data, "2026-02-20"), strength.read(path))
    start = SESSIONS.get_loc(pd.Timestamp("2026-01-30")) + 1
    growth = lambda s: data[s]["close"].loc["2026-02-20"] / data[s]["open"].iloc[start]         # noqa: E731
    cost = 1 - research.COST
    assert got["M2"] == pytest.approx(cost * growth("S01.NS") - 1)
    assert got["ALL"] == pytest.approx(cost * (growth("S01.NS") + growth("S02.NS")) / 2 - 1)
    assert got["NIFTY"] == pytest.approx(cost * growth(MASTER_INDEX) - 1)
    assert (got["months"], got["of"]) == (1, 1)
    assert got["since"] == SESSIONS[start].date()


def test_report_says_what_it_is(data, tmp_path):
    text = strength.report(Store(data, "2026-02-10"), NAMES, tmp_path / strength.FILE, dt.date(2026, 2, 10), {"S59"})
    assert "Not a signal" in text and "Starts with the next month end" in text
    assert (tmp_path / strength.FILE).exists()


def test_a_partial_update_saves_nothing_and_is_retried(data, tmp_path):
    path, day = tmp_path / strength.FILE, dt.date(2026, 1, 30)
    partial = Store(data, "2026-01-30")
    for name in NAMES[:50]:
        partial.data[name] = partial.data[name].iloc[:-1]
    assert "not saved yet" in strength.save_due(partial, NAMES, path, day)
    assert not path.exists()
    text = strength.report(partial, NAMES, path, day, set())
    assert "close of Thu 29 Jan 2026" in text and "not saved yet" in text        # and today's table waits too
    assert strength.save_due(Store(data, "2026-01-30"), NAMES, path, day).startswith("25 picks saved")


def test_an_interrupted_save_changes_nothing(data, tmp_path, monkeypatch):
    path, real = tmp_path / strength.FILE, research.select

    def interrupted(name, *args):
        if name == "ALL":
            raise KeyboardInterrupt
        return real(name, *args)
    monkeypatch.setattr(research, "select", interrupted)
    with pytest.raises(KeyboardInterrupt):
        strength.save_due(Store(data, "2026-01-30"), NAMES, path, dt.date(2026, 1, 30))
    assert not path.exists()


def test_half_a_month_or_a_cut_off_line_is_repaired(data, tmp_path):
    path = tmp_path / strength.FILE
    path.write_text("rebalance,saved_on,portfolio,symbol\n2026-01-30,2026-01-30,M2,S01.NS\n2026-01-30,2026")
    assert len(strength.read(path)) == 1
    assert strength.track(Store(data), strength.read(path)) is None
    strength.save_due(Store(data, "2026-02-02"), NAMES, path, dt.date(2026, 2, 2))
    rows = strength.read(path)
    assert (rows["portfolio"] == "M2").sum() == 25 and strength.saved_months(rows) == {"2026-01-30"}


HEAD = "rebalance,saved_on,portfolio,symbol\n"


def _month(day, names):
    return "".join(f"{day},{day},{p},{n}\n" for p in ("M2", "ALL") for n in names)


def test_a_pick_with_a_price_break_or_no_file_is_not_dropped(data, tmp_path):
    path = tmp_path / strength.FILE
    path.write_text(HEAD + _month("2026-02-27", NAMES[:4]))
    start = SESSIONS.get_loc(pd.Timestamp("2026-02-27")) + 1
    growth = lambda s: data[s]["close"].iloc[-1] / data[s]["open"].iloc[start]         # noqa: E731
    cost = 1 - research.COST
    store = Store(data)
    cut = store.data["S00.NS"].copy()
    at = start + 5
    cut.loc[cut.index[at:], ["open", "high", "low", "close"]] *= 0.4
    store.data["S00.NS"] = cut
    del store.data["S01.NS"]
    got = strength.track(store, strength.read(path))
    x = data["S00.NS"]
    kept = growth("S00.NS") * x["close"].iloc[at - 1] / x["open"].iloc[at]                  # the break day's gap is out
    assert got["M2"] == pytest.approx(cost * (kept + 1 + growth("S02.NS") + growth("S03.NS")) / 4 - 1)
    assert got["broken"] == ["S00.NS"] and got["gone"] == ["S01.NS"]
    text = strength.report(store, NAMES, path, dt.date(2026, 3, 31), set())
    assert "had a price break" in text and "counted as cash" in text


def test_a_missed_month_is_spent_in_cash_and_shown(data, tmp_path):
    path = tmp_path / strength.FILE
    path.write_text(HEAD + _month("2025-12-31", NAMES[:2]) + _month("2026-02-27", NAMES[:2]))
    got = strength.track(Store(data, "2026-03-20"), strength.read(path))
    assert (got["months"], got["of"]) == (2, 3)
    at = [SESSIONS.get_loc(pd.Timestamp(d)) for d in ("2025-12-31", "2026-01-30", "2026-02-27", "2026-03-20")]
    x, c = data[MASTER_INDEX], research.COST
    first = x["open"].iloc[at[1] + 1] / x["open"].iloc[at[0] + 1] * (1 - c) ** 2               # bought, sold
    last = x["close"].iloc[at[3]] / x["open"].iloc[at[2] + 1] * (1 - c)
    assert got["NIFTY"] == pytest.approx(first * last - 1)
    assert "2 of 3 months with picks" in strength.report(Store(data, "2026-03-20"), NAMES, path, dt.date(2026, 3, 20), set())
