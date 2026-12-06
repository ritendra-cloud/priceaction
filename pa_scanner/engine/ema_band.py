# Port of 'Multi-Timeframe Trend Analysis [BigBeluga]' (c) BigBeluga, MPL 2.0,
# https://mozilla.org/MPL/2.0/. Modified: ported to Python.
#
# This file is licensed under the Mozilla Public License 2.0 (it stays MPL 2.0
# inside this project).
"""The EMA band of BigBeluga's Multi-Timeframe Trend Analysis, on daily bars.

As the script plots it: EMAs of the close with lengths (20, 30, 40, 50, 60).
Each EMA is "up" (green) when it is above its own value two bars earlier,
else "down" (purple). Per bar:

    band_top / band_bottom   max / min of the EMAs
    up_count                 EMAs that are up (0..5)
    band_state               "green" (all up), "purple" (none up), else "mixed"
    turns_up / turns_down    EMAs that changed colour on this bar (the
                             script's arrows)
    ema_<L>, ema_<L>_up, ema_<L>_turn (+1 turned up, -1 turned down, 0)

The video doubles the lengths (40, 60, 80, 100, 120): EMA_SETS["40-120"].

The script's table shows the same EMA colours on other timeframes (by default
1 to 5 hours). Our data is daily and Yahoo keeps only about two years of
hourly bars, so ``mtf_grid`` uses 1D, 2D, 1W, 2W and 1M bars built from the
daily store instead. It is causal: on each day the current 2-day bar, week or
month is taken as it stands at that day's close. ``mtf_up_count`` (0..25) is
shown on cards for context; no rule uses it.

EMAs follow Pine's ta.ema recursion: alpha = 2 / (length + 1), seeded with the
first close. Every value on bar i uses bars 0..i only.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

LENGTHS = (20, 30, 40, 50, 60)
DOUBLED = (40, 60, 80, 100, 120)
EMA_SETS = {"20-60": LENGTHS, "40-120": DOUBLED}
COLOR_LAG = 2                      # ema > ema[2] -> up
TIMEFRAMES = ("1D", "2D", "1W", "2W", "1M")


def lengths_for(ema_set: str) -> tuple[int, ...]:
    try:
        return EMA_SETS[ema_set]
    except KeyError:
        raise ValueError(f"Unknown EMA set {ema_set!r}; choose one of {sorted(EMA_SETS)}") from None


def ema(values, length: int) -> np.ndarray:
    """Pine ta.ema: alpha = 2/(length+1), first value = first input."""
    return pd.Series(np.asarray(values, dtype=float)).ewm(span=length, adjust=False).mean().to_numpy()


def ema_band(close, lengths: tuple[int, ...] = LENGTHS) -> pd.DataFrame:
    """Band columns (module docstring) on the index of ``close``."""
    index = close.index if isinstance(close, pd.Series) else pd.RangeIndex(len(close))
    c = np.asarray(close, dtype=float)
    out = {}
    ups, turns = [], []
    for length in lengths:
        e = ema(c, length)
        before = np.r_[np.full(COLOR_LAG, np.nan), e[:-COLOR_LAG]] if len(e) > COLOR_LAG else np.full(len(e), np.nan)
        with np.errstate(invalid="ignore"):
            up = e > before                                  # NaN (first 2 bars) -> down
        prev_up = np.r_[up[:1], up[:-1]]
        turn = np.where(up & ~prev_up, 1, np.where(~up & prev_up, -1, 0))
        turn[:COLOR_LAG + 1] = 0
        out[f"ema_{length}"], out[f"ema_{length}_up"], out[f"ema_{length}_turn"] = e, up, turn
        ups.append(up)
        turns.append(turn)
    stack = np.vstack([out[f"ema_{L}"] for L in lengths])
    up_count = np.sum(ups, axis=0).astype(int)
    frame = pd.DataFrame(out, index=index)
    frame["band_top"] = stack.max(axis=0)
    frame["band_bottom"] = stack.min(axis=0)
    frame["up_count"] = up_count
    frame["band_state"] = np.where(up_count == len(lengths), "green", np.where(up_count == 0, "purple", "mixed"))
    frame["turns_up"] = np.sum(np.array(turns) == 1, axis=0)
    frame["turns_down"] = np.sum(np.array(turns) == -1, axis=0)
    return frame


# ---- multi-timeframe table ---------------------------------------------------------------------

def _groups(index: pd.DatetimeIndex, timeframe: str) -> np.ndarray:
    """A non-decreasing period number per daily bar."""
    n = len(index)
    if timeframe == "1D":
        return np.arange(n)
    if timeframe == "2D":
        return np.arange(n) // 2
    days = (index.normalize() - pd.Timestamp("1970-01-05")).days.to_numpy()   # 1970-01-05 is a Monday
    if timeframe == "1W":
        return days // 7
    if timeframe == "2W":
        return days // 14
    if timeframe == "1M":
        return (index.year * 12 + index.month).to_numpy()
    raise ValueError(f"Unknown timeframe {timeframe!r}")


def _tf_up(close: np.ndarray, group: np.ndarray, length: int) -> np.ndarray:
    """Per day: is the timeframe EMA up (ema now > ema two timeframe bars earlier)?

    The current period's close is today's close, so its EMA is
    alpha * close_today + (1 - alpha) * EMA(previous completed period).
    """
    n = len(close)
    if n == 0:
        return np.zeros(0, dtype=bool)
    labels, first = np.unique(group, return_index=True)
    k = np.searchsorted(labels, group)                       # period number of each day
    last = np.r_[first[1:] - 1, n - 1]
    done = ema(close[last], length)                          # EMA at each period's final close
    alpha = 2.0 / (length + 1)
    prev = np.where(k >= 1, done[np.maximum(k - 1, 0)], np.nan)
    now = np.where(k >= 1, alpha * close + (1 - alpha) * prev, close)
    two_back = np.where(k >= 2, done[np.maximum(k - 2, 0)], np.nan)
    with np.errstate(invalid="ignore"):
        return now > two_back


def mtf_grid(frame: pd.DataFrame, lengths: tuple[int, ...] = LENGTHS) -> dict[str, np.ndarray]:
    """{"<tf>_<L>": bool array per daily bar} for TIMEFRAMES x lengths, plus "mtf_up_count"."""
    close = frame["close"].to_numpy(dtype=float)
    index = pd.DatetimeIndex(frame.index)
    grid: dict[str, np.ndarray] = {}
    for tf in TIMEFRAMES:
        group = _groups(index, tf)
        for length in lengths:
            grid[f"{tf}_{length}"] = _tf_up(close, group, length)
    grid["mtf_up_count"] = np.sum([v for v in grid.values()], axis=0).astype(int) if grid else np.zeros(len(close))
    return grid
