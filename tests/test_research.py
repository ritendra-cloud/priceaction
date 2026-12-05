"""Research filters must be causal; E3 stop and the selection rule."""

import numpy as np
import pandas as pd

from pa_scanner.engine.bars import prepare
from pa_scanner.research import compute_filters, filter_sets, pick_candidates, swing_stop
from tests.test_scanner import walk


def ctx_for(p):
    return pd.DataFrame({"idx_close": p["close"], "idx_ema": p["ema"], "idx_always_in": p["always_in"],
                         "idx_ret60": p["close"] / p["close"].shift(60) - 1})


def test_filters_use_no_future_bars():
    df = walk(400, seed=7, start="2020-01-01")
    full = prepare(df)
    flags_full = compute_filters(full, ctx_for(full))
    for cut in (120, 250, 399):
        part = prepare(df.iloc[:cut + 1])
        flags_part = compute_filters(part, ctx_for(part))
        for name in flags_full:
            for side in (0, 1):
                assert flags_full[name][side][cut] == flags_part[name][side][cut], (name, side, cut)


def test_swing_stop_is_beyond_the_pullback_extreme():
    high = np.array([10, 11, 12, 15, 14, 13, 12.5, 13.0])
    low = np.array([9, 10, 11, 14, 12, 11, 11.5, 12.0])
    assert swing_stop(high, low, 7, +1) == 11 - 0.05            # lowest low since the 15 high
    h2, l2 = 30 - low, 30 - high                                # mirrored prices
    assert abs(swing_stop(h2, l2, 7, -1) - (30 - 11 + 0.05)) < 1e-9


def test_filter_sets_and_selection_prefers_fewer_filters():
    assert len(filter_sets("h2_bull")) == 9 and len(filter_sets("wedge_top")) == 8
    train = pd.DataFrame([
        dict(setup="h2_bull", exit="E2", filters="none", n_filters=0, trades=900, avg_r=0.01, pf=1.0, excess=0.0),
        dict(setup="h2_bull", exit="E2", filters="F1", n_filters=1, trades=400, avg_r=0.12, pf=1.2, excess=0.09),
        dict(setup="h2_bull", exit="E2", filters="F1+F2+F4", n_filters=3, trades=260, avg_r=0.13, pf=1.25, excess=0.10),
        dict(setup="l2_bear", exit="E1", filters="F2", n_filters=1, trades=200, avg_r=0.20, pf=1.5, excess=0.2),
    ])
    picks = pick_candidates(train)
    assert list(picks.filters) == ["F1"]                        # within 0.02 of the best, fewer filters;
                                                                # l2_bear has too few TRAIN trades
