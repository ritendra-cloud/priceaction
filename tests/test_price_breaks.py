"""Price breaks (demergers and other unadjusted gaps): detection, the cut, the skip reason."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from pa_scanner import ratings
from pa_scanner.config import Settings
from pa_scanner.data.calendar import latest_completed_session, previous_nse_session
from pa_scanner.data.store import META_FILE, DailyStore, after_break, price_breaks
from pa_scanner.engine.bars import prepare
from pa_scanner.scanner import skip_check


def sessions(n):
    day = latest_completed_session()
    days = [day]
    while len(days) < n:
        day = previous_nse_session(day)
        days.append(day)
    return pd.DatetimeIndex(sorted(days), name="date")


def series(n=600, gap_at=400, gap=-0.70, seed=1):
    rng = np.random.default_rng(seed)
    close = 300 * np.exp(np.cumsum(rng.normal(0.0005, 0.015, n)))
    close[gap_at:] *= 1 + gap                                   # the demerger: a new price level
    open_ = close * np.exp(rng.normal(0, 0.005, n))
    open_[gap_at] = close[gap_at - 1] * (1 + gap)              # opens at the new level
    high = np.maximum(open_, close) * 1.01
    low = np.minimum(open_, close) * 0.99
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": 1e6},
                        index=sessions(n))


def test_detector_thresholds():
    df = series().rename(columns=str.lower)
    found = price_breaks(df)
    assert len(found) == 1 and found[0]["date"] == df.index[400].date().isoformat()
    assert found[0]["gap_pct"] == -70.0
    assert price_breaks(series(gap=-0.30).rename(columns=str.lower)) == []          # a bad day, not a break
    assert len(price_breaks(series(gap=0.60).rename(columns=str.lower))) == 1       # e.g. unadjusted reverse split


def test_store_and_features_use_only_bars_after_the_break(tmp_path):
    (tmp_path / "equities").mkdir()
    raw = series()
    raw.to_parquet(tmp_path / "equities" / "DEMERGE.NS.parquet")
    store = DailyStore(root=tmp_path)
    full = store.load("DEMERGE", full=True)
    cut = store.load("DEMERGE")
    assert len(full) == 600 and len(cut) == 200 and cut.index[0] == full.index[400]
    assert cut.attrs["price_break"] == full.index[400].date().isoformat() and cut.attrs["bars_before_break"] == 400
    # the features see only the post-break bars: identical to computing on that slice alone
    F, _ = ratings.stock_features(prepare(cut))
    G, _ = ratings.stock_features(prepare(full.iloc[400:]))
    assert len(F["close"]) == 200 and F["close"][0] == full["close"].iloc[400]
    for col in ("trailing_top", "trailing_bottom", "w_bull_ob_top", "internal_bull_ob_top"):
        assert np.allclose(np.asarray(F[col], float), np.asarray(G[col], float), equal_nan=True)
    # recorded in the meta file
    rows = store.price_break_report(["DEMERGE"])
    assert rows[0]["gap_pct"] == -70.0 and rows[0]["bars_after"] == 200
    meta = json.loads((tmp_path / META_FILE).read_text())
    assert meta["DEMERGE.NS"]["price_breaks"][0]["gap_pct"] == -70.0
    # too little history left: skipped with the corporate action as the reason
    reason, value, detail = skip_check(cut, Settings(disabled_setups=[], min_price=1, min_avg_turnover_cr=0),
                                       latest_completed_session())
    assert reason == "corporate_action" and value == 200
    assert detail.startswith(f"corporate action on {cut.attrs['price_break']} (-70% gap), history too short")


def test_no_break_leaves_the_frame_alone():
    df = series(gap=0.0).rename(columns=str.lower)
    out = after_break(df)
    assert out is df and "price_break" not in out.attrs
