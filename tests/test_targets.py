"""compute_targets on hand-made bars: one long, one mirrored short."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from pa_scanner.engine.targets import compute_targets, round_tick


def long_frame() -> pd.DataFrame:
    """Range 95-96 with a dip to 90 (bar 12), a leg up to 120 (bar 30), a pullback to 108 (bar 35)."""
    n = 41
    low = np.full(n, 95.0)
    high = np.full(n, 96.0)
    low[12] = 90.0
    high[30:41], low[30:41] = 113.0, 110.0
    high[30] = 120.0
    low[35] = 108.0
    high[40], low[40] = 112.0, 109.0          # signal bar
    idx = pd.date_range("2024-01-01", periods=n, freq="B", name="date")
    close = (high + low) / 2
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close, "volume": 1e6}, index=idx)


def short_frame() -> pd.DataFrame:
    f = long_frame()
    return pd.DataFrame({"open": 300 - f.open, "high": 300 - f.low, "low": 300 - f.high,
                         "close": 300 - f.close, "volume": f.volume}, index=f.index)


def sig(setup, direction, entry, stop, bar=40):
    return SimpleNamespace(bar=bar, setup=setup, direction=direction, entry=entry, stop=stop)


def test_long_trend_pullback_measured_move():
    # leg 90 -> 120 (30 points) added to the pullback low 108 = 138
    t = compute_targets(long_frame(), sig("h2_bull", +1, 112.05, 108.95))
    assert t == {"t1": 115.15, "t2": 118.25, "t3": 138.0, "t3_basis": "MM leg"}


def test_long_reversal_and_3r_fallback():
    f = long_frame()
    assert compute_targets(f, sig("wedge_bottom", +1, 112.05, 108.95))["t3"] == 120.0
    assert compute_targets(f, sig("wedge_bottom", +1, 112.05, 108.95))["t3_basis"] == "start of wedge"
    # wide stop: T2 = 128.25 is beyond the range top 120, so T3 falls back to 3R
    t = compute_targets(f, sig("failed_bo_long", +1, 112.05, 103.95))
    assert t == {"t1": 120.15, "t2": 128.25, "t3": 136.35, "t3_basis": "3R"}


def test_short_mirrors_long():
    t = compute_targets(short_frame(), sig("dt_bear_flag", -1, 187.95, 191.05))
    assert t == {"t1": 184.85, "t2": 181.75, "t3": 162.0, "t3_basis": "MM leg"}
    t = compute_targets(short_frame(), sig("failed_bo_short", -1, 187.95, 191.05))
    assert t["t3"] == 180.0 and t["t3_basis"] == "range bottom"


def test_targets_ignore_later_bars():
    f = long_frame()
    later = pd.concat([f, f.iloc[[-1]].assign(high=500.0, low=1.0).set_axis([f.index[-1] + pd.offsets.BDay()])])
    assert compute_targets(later, sig("h2_bull", +1, 112.05, 108.95)) == \
        compute_targets(f, sig("h2_bull", +1, 112.05, 108.95))


@pytest.mark.parametrize("price, expected", [(100.024, 100.0), (100.026, 100.05), (2915.07, 2915.05)])
def test_round_tick(price, expected):
    assert round_tick(price) == expected
