"""Tests for the conservative daily-bar backtest."""

from __future__ import annotations

import math

import pandas as pd
import pytest

from pa_scanner.engine import find_signals, simulate, summarize

# Signal on bar 0: buy stop 10.05, protective stop 8.95 (bar 0 is 9.00-10.00).
SIGNAL_BAR = (9.5, 10.0, 9.0, 9.8)


def bars(*rows) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float)
    df["volume"] = 1000.0
    df.index = pd.bdate_range("2024-01-01", periods=len(df), name="date")
    return df


def signal(direction=1, entry=10.05, stop=8.95, expiry=1, bar=0, setup="test") -> pd.DataFrame:
    return pd.DataFrame([{"bar": bar, "setup": setup, "direction": direction,
                          "entry": entry, "stop": stop, "expiry": expiry}])


def one(df, sig, **kw) -> pd.Series:
    kw.setdefault("cost_pct", 0.0)
    trades = simulate(df, sig, **kw)
    assert len(trades) == 1
    return trades.iloc[0]


# ---- the three required cases ---------------------------------------------------

def test_long_hits_1r_target():
    df = bars(SIGNAL_BAR,
              (9.9, 10.5, 9.6, 10.3),     # fills at 10.05, no stop, target 11.15 not reached
              (10.4, 11.3, 10.2, 11.0))   # touches 11.15
    t = one(df, signal(), target_r=1)
    assert (t.entry, t.risk, t.target) == pytest.approx((10.05, 1.10, 11.15))
    assert (t.exit_reason, t.exit, t.bars) == ("target", pytest.approx(11.15), 1)
    assert t.r == pytest.approx(1.0)

    with_cost = one(df, signal(), target_r=1, cost_pct=0.1)          # 0.1% of 10.05 per round trip
    assert with_cost.r == pytest.approx((1.10 - 0.01005) / 1.10)
    assert with_cost.pct == pytest.approx((1.10 - 0.01005) / 10.05 * 100)


def test_gap_open_fills_at_the_open():
    df = bars(SIGNAL_BAR,
              (10.50, 10.80, 10.40, 10.70),   # opens above 10.05 -> fill 10.50
              (10.70, 10.90, 10.60, 10.80))
    t = one(df, signal(), target_r=2, max_hold=1)
    assert t.entry == pytest.approx(10.50)
    assert t.risk == pytest.approx(10.50 - 8.95)
    assert t.target == pytest.approx(10.50 + 2 * 1.55)
    assert (t.exit_reason, t.exit) == ("max_hold", pytest.approx(10.80))


def test_bar_touching_stop_and_target_is_minus_1r():
    df = bars(SIGNAL_BAR,
              (9.9, 10.3, 9.6, 10.1),      # fill 10.05
              (10.1, 11.5, 8.5, 10.0))     # touches target 11.15 AND stop 8.95
    t = one(df, signal(), target_r=1)
    assert (t.exit_reason, t.exit) == ("stop", pytest.approx(8.95))
    assert t.r == pytest.approx(-1.0)


# ---- other rules ---------------------------------------------------------------------

def test_gap_through_stop_exits_at_open_worse_than_1r():
    df = bars(SIGNAL_BAR, (9.9, 10.3, 9.6, 10.1), (8.0, 8.4, 7.8, 8.2))
    t = one(df, signal())
    assert (t.exit_reason, t.exit) == ("gap_stop", pytest.approx(8.0))
    assert t.r == pytest.approx((8.0 - 10.05) / 1.10)


def test_gap_through_target_exits_at_open():
    df = bars(SIGNAL_BAR, (9.9, 10.3, 9.6, 10.1), (12.0, 12.5, 11.9, 12.2))
    t = one(df, signal(), target_r=1)
    assert (t.exit_reason, t.exit) == ("gap_target", pytest.approx(12.0))


def test_entry_bar_target_needs_close_beyond():
    touched_only = bars(SIGNAL_BAR, (9.9, 11.5, 9.6, 10.5), (10.5, 10.6, 10.4, 10.5))
    t = one(touched_only, signal(), target_r=1, max_hold=1)
    assert t.exit_reason == "max_hold"                      # high hit 11.15 but close did not

    closed_beyond = bars(SIGNAL_BAR, (9.9, 11.5, 9.6, 11.3), (11.3, 11.4, 11.2, 11.3))
    t = one(closed_beyond, signal(), target_r=1)
    assert (t.exit_reason, t.bars, t.exit) == ("target", 0, pytest.approx(11.15))


def test_entry_bar_stop_counts():
    df = bars(SIGNAL_BAR, (9.9, 10.3, 8.7, 10.2), (10.2, 10.3, 10.1, 10.2))
    t = one(df, signal())
    assert (t.exit_reason, t.bars, t.r) == ("stop", 0, pytest.approx(-1.0))


def test_expiry_and_unfilled_orders():
    quiet = (9.5, 9.9, 9.2, 9.6)
    trigger = (9.6, 10.2, 9.5, 10.1)
    df = bars(SIGNAL_BAR, quiet, quiet, trigger, trigger)
    assert simulate(df, signal(expiry=1)).empty                   # expired after bar 1
    t = one(df, signal(expiry=3))
    assert t.entry_bar == 3


def test_fill_beyond_stop_is_skipped():
    # A malformed signal whose stop is above the long entry can never be traded.
    df = bars(SIGNAL_BAR, (9.9, 10.3, 9.6, 10.1), (10.1, 10.2, 10.0, 10.1))
    assert simulate(df, signal(stop=10.5)).empty


def test_short_mirror():
    df = bars(SIGNAL_BAR,
              (9.1, 9.2, 8.9, 9.0),        # sell stop 8.95 fills
              (8.9, 9.0, 7.7, 7.8))        # target 8.95 - 1.10 = 7.85 touched
    t = one(df, signal(direction=-1, entry=8.95, stop=10.05), target_r=1)
    assert (t.entry, t.target, t.exit_reason, t.r) == (
        pytest.approx(8.95), pytest.approx(7.85), "target", pytest.approx(1.0))


def test_open_trade_at_end_of_data():
    df = bars(SIGNAL_BAR, (9.9, 10.3, 9.6, 10.1), (10.1, 10.2, 10.0, 10.15))
    t = one(df, signal(), max_hold=20)
    assert t.exit_reason == "open"
    assert summarize(simulate(df, signal(), cost_pct=0)).loc["ALL", "trades"] == 0


def test_summarize():
    trades = pd.DataFrame({
        "setup": ["a", "a", "b"], "r": [2.0, -1.0, -1.0], "pct": [4.0, -2.0, -1.0],
        "bars": [3, 1, 2], "exit_reason": ["target", "stop", "stop"],
    })
    s = summarize(trades)
    assert list(s.index) == ["a", "b", "ALL"]
    assert s.loc["a"].to_dict() == pytest.approx({
        "trades": 2, "win_rate": 0.5, "avg_r": 0.5, "total_r": 1.0,
        "profit_factor": 2.0, "avg_pct": 1.0, "avg_bars": 2.0})
    assert s.loc["ALL", "profit_factor"] == pytest.approx(1.0)
    assert math.isnan(s.loc["b", "profit_factor"]) is False and s.loc["b", "profit_factor"] == 0.0


def test_runs_on_engine_signals():
    import numpy as np

    rng = np.random.default_rng(3)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, 500)))
    df = pd.DataFrame({"open": close * 0.998, "high": close * 1.01, "low": close * 0.99,
                       "close": close, "volume": 1e5},
                      index=pd.bdate_range("2020-01-01", periods=500, name="date"))
    trades = simulate(df, find_signals(df), target_r=2, cost_pct=0)
    assert len(trades) > 0
    assert (trades["entry_bar"] > trades["signal_bar"]).all()
    by = trades.groupby("exit_reason")["r"]
    assert np.allclose(trades.loc[trades.exit_reason == "stop", "r"], -1.0)
    assert np.allclose(trades.loc[trades.exit_reason == "target", "r"], 2.0)
    assert (trades.loc[trades.exit_reason == "gap_stop", "r"] <= -1.0).all()
    assert by.size().sum() == len(trades)


def test_fixed_target_price_per_signal():
    import numpy as np
    import pandas as pd
    from pa_scanner.engine.backtest import simulate
    idx = pd.bdate_range("2026-01-05", periods=6, name="date")
    df = pd.DataFrame({"open": [100, 100, 101, 103, 104, 105.0], "high": [101, 101, 102, 104, 105, 106.0],
                       "low": [99, 99, 100, 102, 103, 104.0], "close": [100, 100.5, 101.5, 103.5, 104.5, 105.5],
                       "volume": 1e5}, index=idx)
    base = dict(bar=1, setup="x", direction=1, entry=101.05, stop=98.95, expiry=1)
    fixed = simulate(df, pd.DataFrame([{**base, "target_price": 103.5}]), target_r=2, cost_pct=0)
    assert fixed.exit_reason[0] == "target" and fixed.exit[0] == 103.5 and fixed.exit_date[0] == idx[3]
    default = simulate(df, pd.DataFrame([{**base, "target_price": np.nan}]), target_r=2, cost_pct=0)
    assert default.target[0] == simulate(df, pd.DataFrame([base]), target_r=2, cost_pct=0).target[0]
    behind = simulate(df, pd.DataFrame([{**base, "target_price": 100.0}]), target_r=2, cost_pct=0)
    assert behind.target[0] == default.target[0]                       # not beyond the fill: R target
