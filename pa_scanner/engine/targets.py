"""Profit targets T1 / T2 / T3 for a signal.

risk = |entry - stop|. For a long (shorts mirror):
    T1 = entry + 1R
    T2 = entry + 2R              (the backtest's default target)
    T3 = measured move by setup type:
      trend pullbacks (h2_bull, h1_strong, db_bull_flag, ma_gap_bull):
          leg_high     = highest high of the 20 bars before the signal bar
          leg_start    = lowest low of the 20 bars before leg_high
          pullback_low = lowest low from leg_high to the signal bar
          T3 = pullback_low + (leg_high - leg_start)          basis "MM leg"
      reversals: wedge_bottom -> "start of wedge", failed_bo_long -> "range top":
          T3 = highest high of the 20 bars before the signal bar
      if T3 is not beyond T2: T3 = entry + 3R                 basis "3R"
All targets are rounded to the nearest tick (0.05). Only bars up to the
signal bar are used.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TICK = 0.05
LOOKBACK = 20

TREND_LONG = {"h2_bull", "h1_strong", "db_bull_flag", "ma_gap_bull"}
TREND_SHORT = {"l2_bear", "l1_strong", "dt_bear_flag", "ma_gap_bear"}
REVERSAL_BASIS = {
    "wedge_bottom": "start of wedge", "wedge_top": "start of wedge",
    "failed_bo_long": "range top", "failed_bo_short": "range bottom",
}


def round_tick(price: float, tick: float = TICK) -> float:
    return round(round(price / tick) * tick, 2)


def _latest_argmax(values: np.ndarray) -> int:
    return len(values) - 1 - int(np.argmax(values[::-1]))


def _measured_move(high: np.ndarray, low: np.ndarray, i: int, direction: int) -> float | None:
    """Measured-move T3 for a trend pullback on signal bar i (None if too little history)."""
    start = max(0, i - LOOKBACK)
    if i - start < 2:
        return None
    if direction < 0:  # mirror: work on negated prices, then flip back
        high, low = -low, -high
    leg_high_at = start + _latest_argmax(high[start:i])
    leg_high = high[leg_high_at]
    before = low[max(0, leg_high_at - LOOKBACK):leg_high_at]
    if len(before) == 0:
        return None
    leg_start = before.min()
    pullback_low = low[leg_high_at:i + 1].min()
    target = pullback_low + (leg_high - leg_start)
    return target if direction > 0 else -target


def compute_targets(df: pd.DataFrame, signal, tick: float = TICK) -> dict:
    """T1, T2, T3 and t3_basis for one signal (a find_signals row or Signal).

    ``df`` is the OHLC frame the signal was found on (lower-case columns).
    """
    i = int(signal.bar)
    direction = int(signal.direction)
    entry, stop = float(signal.entry), float(signal.stop)
    risk = abs(entry - stop)
    t1 = entry + direction * risk
    t2 = entry + direction * 2 * risk

    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    t3, basis = None, None
    if signal.setup in TREND_LONG | TREND_SHORT:
        t3, basis = _measured_move(high, low, i, direction), "MM leg"
    elif signal.setup in REVERSAL_BASIS:
        window = slice(max(0, i - LOOKBACK), i)
        if i > 0:
            t3 = high[window].max() if direction > 0 else low[window].min()
        basis = REVERSAL_BASIS[signal.setup]
    if t3 is None or (t3 - t2) * direction <= 0:
        t3, basis = entry + direction * 3 * risk, "3R"
    return {
        "t1": round_tick(t1, tick), "t2": round_tick(t2, tick),
        "t3": round_tick(t3, tick), "t3_basis": basis,
    }
