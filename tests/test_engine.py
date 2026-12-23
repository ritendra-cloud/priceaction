"""Tests for the Al Brooks engine: bar types, bar counts, swings, setups, causality."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pa_scanner.engine import SETUPS, add_bar_features, add_context, bar_counts, find_signals, find_swings, prepare

TICK = 0.05


def frame(rows, start="2024-01-01") -> pd.DataFrame:
    """rows: (open, high, low, close) tuples -> OHLC contract frame."""
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], dtype=float)
    df["volume"] = 1000.0
    df.index = pd.bdate_range(start, periods=len(df), name="date")
    return df


def from_highs(highs) -> pd.DataFrame:
    """Bars with the given highs, lows 1 below, closing near the middle."""
    return frame([(h - 0.6, h, h - 1, h - 0.4) for h in highs])


def from_lows(lows) -> pd.DataFrame:
    return frame([(l + 0.6, l + 1, l, l + 0.4) for l in lows])


def synthetic(n: int = 600, seed: int = 7) -> pd.DataFrame:
    """Random walk with 50-bar up / flat / down regimes so every kind of setup appears."""
    rng = np.random.default_rng(seed)
    drift = np.repeat(rng.choice([-0.004, 0.0, 0.004], size=n // 50 + 1), 50)[:n]
    close = 100 * np.exp(np.cumsum(drift + rng.normal(0, 0.015, n)))
    open_ = close * np.exp(rng.normal(0, 0.008, n))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.008, n)))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.008, n)))
    df = pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": 1e5})
    df.index = pd.bdate_range("2020-01-01", periods=n, name="date")
    return df


# ---- bar types ----------------------------------------------------------------------

def test_bar_types_on_hand_made_bars():
    f = add_bar_features(frame([
        (10.0, 12.0, 10.0, 11.8),   # 0 bull trend bar, good bull signal bar
        (11.5, 11.9, 10.5, 11.45),  # 1 inside bar, doji
        (11.6, 12.5, 10.0, 10.2),   # 2 outside bar, bear trend + bear reversal + good bear signal
        (10.6, 11.0, 9.0, 10.8),    # 3 bull reversal (long lower tail), doji body, good bull signal
        (10.0, 10.0, 10.0, 10.0),   # 4 zero range
    ]))
    expect = {
        "bull_trend_bar":   [True, False, False, False, False],
        "bear_trend_bar":   [False, False, True, False, False],
        "doji":             [False, True, False, True, True],
        "inside":           [False, True, False, False, True],   # 4 sits inside bar 3
        "outside":          [False, False, True, False, False],
        "bull_reversal":    [False, False, False, True, False],
        "bear_reversal":    [False, False, True, False, False],
        "good_bull_signal": [True, False, False, True, False],
        "good_bear_signal": [False, False, True, False, False],
    }
    for column, values in expect.items():
        assert f[column].tolist() == values, column
    assert f["body_pct"].iloc[0] == pytest.approx(0.9)
    assert f["close_pos"].iloc[2] == pytest.approx(0.08)
    assert (f["body_pct"].iloc[4], f["close_pos"].iloc[4]) == (0.0, 0.5)


# ---- bar counting ---------------------------------------------------------------------

def test_h2_example_from_spec():
    highs = [10, 11, 12, 13, 15, 14, 14.5, 13.5, 13, 14.2, 16]
    next_h = bar_counts(from_highs(highs))["next_h"].tolist()
    assert next_h[5] == 1 and next_h[8] == 2 and next_h[10] == 0
    assert next_h == [0, 0, 0, 0, 0, 1, 0, 2, 2, 0, 0]


def test_l2_mirror():
    lows = [20, 19, 18, 17, 15, 16, 15.5, 16.5, 17, 15.8, 14]
    next_l = bar_counts(from_lows(lows))["next_l"].tolist()
    assert next_l == [0, 0, 0, 0, 0, 1, 0, 2, 2, 0, 0]


def test_leg_high_only_looks_back_20_bars():
    # An old high 25 bars back no longer anchors the count.
    highs = [30] + [10 + 0.1 * i for i in range(24)] + [12]
    f = bar_counts(from_highs(highs))
    assert f["next_h"].iloc[-1] == 1          # leg high is bar 24, not bar 0


# ---- swings and always-in ----------------------------------------------------------------

def test_swing_known_two_bars_later():
    f = add_context(add_bar_features(from_highs([1, 2, 3, 5, 3, 2, 1, 1.5])))
    assert f["swing_high_bar"].tolist() == [-1, -1, -1, -1, -1, 3, 3, 3]
    assert f["swing_high"].iloc[5] == 5
    assert find_swings(f["high"], f["low"])[0].as_list() == [(5, 3, 5.0)]
    assert not f.attrs                       # pandas copies attrs on every column read: keep it empty


def test_swing_needs_unique_max():
    f = add_context(add_bar_features(from_highs([1, 2, 5, 5, 2, 1, 0.5])))
    assert find_swings(f["high"], f["low"])[0].as_list() == []


def test_always_in_flips_and_holds():
    flat = [(10.0, 10.5, 9.5, 10.0)] * 22
    bulls = [(10.0, 11.0, 9.9, 10.9), (10.9, 12.0, 10.8, 11.9)]      # two bull trend bars, close > 20-bar high
    after = [(11.9, 12.0, 11.0, 11.5)] * 3
    f = add_context(add_bar_features(frame(flat + bulls + after)))
    assert f["always_in"].tolist() == [0] * 23 + [1] * 4


# ---- setups --------------------------------------------------------------------------------

def test_signal_prices_and_expiry():
    signals = pd.concat([find_signals(synthetic(seed=s)) for s in (1, 7, 42)])
    for _, s in signals.iterrows():
        assert s.bar >= 30
    df = synthetic(seed=7)
    sig = find_signals(df, tick=TICK)
    for _, s in sig.iterrows():
        bar = df.iloc[s.bar]
        if s.direction == 1:
            assert (s.entry, s.stop) == pytest.approx((bar.high + TICK, bar.low - TICK))
        else:
            assert (s.entry, s.stop) == pytest.approx((bar.low - TICK, bar.high + TICK))
        assert s.expiry == (3 if s.setup.startswith("ma_gap") else 1)
        assert s.date == df.index[s.bar]


def test_disabled_setups():
    df = synthetic(seed=7)
    sig = find_signals(df, disabled=["wedge_top", "wedge_bottom"])
    assert not sig.setup.isin(["wedge_top", "wedge_bottom"]).any()
    with pytest.raises(ValueError):
        find_signals(df, disabled=["no_such_setup"])


def test_h2_bull_fires_on_spec_pattern():
    # A steady uptrend, then a two-legged pullback to the EMA; the H2 signal
    # bar is a good bull bar whose low is near the EMA.
    rows = [(100 + 0.2 * i - 0.1, 100 + 0.2 * i + 0.3, 100 + 0.2 * i - 0.3, 100 + 0.2 * i + 0.1)
            for i in range(40)]                     # 0-39 uptrend, leg high = bar 39 (108.1)
    rows += [
        (107.9, 108.0, 107.0, 107.1),   # 40 pullback starts            next_h 1
        (107.1, 107.5, 106.6, 106.7),   # 41 lower high                 next_h 1
        (106.7, 107.7, 106.6, 107.6),   # 42 push up above 41 = High 1   next_h 0
        (107.6, 107.6, 106.4, 106.5),   # 43 second leg down            next_h 2
        (106.4, 107.4, 106.0, 107.3),   # 44 good bull bar near the EMA next_h 2 -> H2 buy
    ]
    f = prepare(frame(rows))
    assert f["next_h"].iloc[39:].tolist() == [0, 1, 1, 0, 2, 2]
    assert bool(f["bull_trend"].iloc[44])
    sig = find_signals(frame(rows))
    h2 = sig[sig.setup == "h2_bull"]
    assert h2.bar.tolist() == [44]
    assert (h2.entry.iloc[0], h2.stop.iloc[0]) == pytest.approx((107.45, 105.95))


# ---- no lookahead ------------------------------------------------------------------------

@pytest.mark.parametrize("seed", [1, 7, 42])
def test_no_lookahead(seed):
    full = synthetic(600, seed)
    short = full.iloc[:400]

    sig_short = find_signals(short)
    sig_full = find_signals(full)
    before = lambda s: s[s.bar < 399].reset_index(drop=True)   # noqa: E731
    pd.testing.assert_frame_equal(before(sig_short), before(sig_full))
    assert len(before(sig_short)) > 20

    # Every feature on the first 400 bars is identical too.
    features_short = prepare(short)
    features_full = prepare(full).iloc[:400]
    pd.testing.assert_frame_equal(features_short, features_full)


def test_synthetic_data_exercises_every_setup():
    seen = set()
    for seed in (1, 7, 42):
        seen |= set(find_signals(synthetic(600, seed)).setup)
    assert seen == set(SETUPS)
