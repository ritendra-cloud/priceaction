"""Bar features, market context, swings and H/L bar counts.

Input is an OHLC contract frame (pa_scanner.data.ohlc): float columns
open, high, low, close, volume and a "date" index. Every function returns a
new frame with extra columns and never looks at bars after the current one.
"""

from __future__ import annotations

from typing import NamedTuple

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

EMA_PERIOD = 20
EMA_SLOPE_BARS = 5
ATR_PERIOD = 14
TREND_LOOKBACK = 20
TREND_FRACTION = 0.7
SPIKE_LOOKBACK = 5
SPIKE_MIN_BARS = 3
ALWAYS_IN_LOOKBACK = 20
SWING_STRENGTH = 2          # bars each side of a pivot
LEG_LOOKBACK = 20           # bars searched for the leg high / low in bar counting


# ---- bar features ---------------------------------------------------------------

def add_bar_features(df: pd.DataFrame) -> pd.DataFrame:
    """Per-bar shape: range, body_pct, close_pos and the bar-type flags.

    A zero-range bar gets body_pct 0 and close_pos 0.5 (a doji, never a
    trend, reversal or signal bar).
    """
    out = df.copy()
    o, h, l, c = (out[col].to_numpy(dtype=float) for col in ("open", "high", "low", "close"))
    rng = h - l
    has_range = rng > 0
    safe = np.where(has_range, rng, 1.0)
    body_pct = np.where(has_range, np.abs(c - o) / safe, 0.0)
    close_pos = np.where(has_range, (c - l) / safe, 0.5)

    prev_h = np.concatenate([[np.nan], h[:-1]])
    prev_l = np.concatenate([[np.nan], l[:-1]])
    lower_tail = np.minimum(o, c) - l
    upper_tail = h - np.maximum(o, c)

    out["range"] = rng
    out["body_pct"] = body_pct
    out["close_pos"] = close_pos
    out["bull_trend_bar"] = (c > o) & (body_pct >= 0.5)
    out["bear_trend_bar"] = (c < o) & (body_pct >= 0.5)
    out["doji"] = body_pct < 0.25
    out["inside"] = (h <= prev_h) & (l >= prev_l)          # NaN compares False on bar 0
    out["outside"] = (h > prev_h) & (l < prev_l)
    out["bull_reversal"] = has_range & (close_pos >= 0.6) & (c >= o) & (lower_tail >= 0.3 * rng)
    out["bear_reversal"] = has_range & (close_pos <= 0.4) & (c <= o) & (upper_tail >= 0.3 * rng)
    out["good_bull_signal"] = (c > o) & (close_pos >= 0.5)
    out["good_bear_signal"] = (c < o) & (close_pos <= 0.5)
    return out


# ---- swings ---------------------------------------------------------------------

class Swings(NamedTuple):
    """Confirmed pivots, oldest first. A pivot at bar p is known at bar p + 2."""

    confirmed_at: np.ndarray   # int
    pivot_bar: np.ndarray      # int
    price: np.ndarray          # float

    def as_list(self) -> list[tuple[int, int, float]]:
        return list(zip(self.confirmed_at.tolist(), self.pivot_bar.tolist(), self.price.tolist()))


def _pivots(x: np.ndarray, k: int = SWING_STRENGTH) -> Swings:
    """Bars whose value is strictly greater than the k bars on each side."""
    n = len(x)
    if n < 2 * k + 1:
        empty = np.array([], dtype=int)
        return Swings(empty, empty, np.array([], dtype=float))
    windows = sliding_window_view(x, 2 * k + 1)          # row j covers bars j..j+2k, centre j+k
    centre = windows[:, k]
    others = np.delete(windows, k, axis=1)
    is_pivot = centre > others.max(axis=1)
    pivot_bar = np.flatnonzero(is_pivot) + k
    return Swings(pivot_bar + k, pivot_bar, x[pivot_bar])


def find_swings(high: np.ndarray, low: np.ndarray) -> tuple[Swings, Swings]:
    """(swing highs, swing lows). Lows are pivots of -low; prices are real lows."""
    highs = _pivots(np.asarray(high, dtype=float))
    lows_neg = _pivots(-np.asarray(low, dtype=float))
    lows = Swings(lows_neg.confirmed_at, lows_neg.pivot_bar, -lows_neg.price)
    return highs, lows


def _last_known(swings: Swings, n: int, values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per bar: position and price of the latest pivot confirmed at or before that bar."""
    marker = np.full(n, -1)
    marker[swings.confirmed_at[swings.confirmed_at < n]] = swings.pivot_bar[swings.confirmed_at < n]
    position = np.maximum.accumulate(marker)
    price = np.where(position >= 0, values[np.maximum(position, 0)], np.nan)
    return position, price


# ---- context --------------------------------------------------------------------

def _consecutive(flag: np.ndarray) -> np.ndarray:
    """Length of the run of True values ending at each bar."""
    counts = np.zeros(len(flag), dtype=int)
    run = 0
    for i, value in enumerate(flag):
        run = run + 1 if value else 0
        counts[i] = run
    return counts


def add_context(df: pd.DataFrame) -> pd.DataFrame:
    """EMA, ATR, trend state, MA-gap counts, spikes, always-in and swings.

    Needs the columns from add_bar_features. ATR is Wilder's (alpha 1/14).
    Swing lists are also stored in ``attrs["swing_highs"]`` / ``["swing_lows"]``
    as (confirmed_at, pivot_bar, price).
    """
    out = df if "bull_trend_bar" in df else add_bar_features(df)
    out = out.copy()
    h, l, c = (out[col].to_numpy(dtype=float) for col in ("high", "low", "close"))
    n = len(out)

    ema = out["close"].ewm(span=EMA_PERIOD, adjust=False).mean()
    out["ema"] = ema
    out["ema_slope"] = ema - ema.shift(EMA_SLOPE_BARS)
    prev_c = out["close"].shift(1)
    true_range = pd.concat(
        [out["high"] - out["low"], (out["high"] - prev_c).abs(), (out["low"] - prev_c).abs()], axis=1,
    ).max(axis=1)
    out["atr"] = true_range.ewm(alpha=1 / ATR_PERIOD, adjust=False, min_periods=ATR_PERIOD).mean()

    above = (out["close"] > ema).astype(float)
    below = (out["close"] < ema).astype(float)
    share_above = above.rolling(TREND_LOOKBACK, min_periods=TREND_LOOKBACK).mean()
    share_below = below.rolling(TREND_LOOKBACK, min_periods=TREND_LOOKBACK).mean()
    out["bull_trend"] = (share_above >= TREND_FRACTION) & (out["ema_slope"] > 0)
    out["bear_trend"] = (share_below >= TREND_FRACTION) & (out["ema_slope"] < 0)
    out["trading_range"] = ~(out["bull_trend"] | out["bear_trend"])

    ema_np = ema.to_numpy()
    out["bars_above_ema"] = _consecutive(l > ema_np)
    out["bars_below_ema"] = _consecutive(h < ema_np)

    bull_tb = out["bull_trend_bar"].astype(float)
    bear_tb = out["bear_trend_bar"].astype(float)
    out["bull_spike"] = bull_tb.rolling(SPIKE_LOOKBACK, min_periods=SPIKE_LOOKBACK).sum() >= SPIKE_MIN_BARS
    out["bear_spike"] = bear_tb.rolling(SPIKE_LOOKBACK, min_periods=SPIKE_LOOKBACK).sum() >= SPIKE_MIN_BARS

    # Always-in direction: flips on two consecutive trend bars closing beyond
    # the prior 20-bar extreme, otherwise keeps its value.
    prior_hh = out["high"].shift(1).rolling(ALWAYS_IN_LOOKBACK, min_periods=ALWAYS_IN_LOOKBACK).max().to_numpy()
    prior_ll = out["low"].shift(1).rolling(ALWAYS_IN_LOOKBACK, min_periods=ALWAYS_IN_LOOKBACK).min().to_numpy()
    btb = out["bull_trend_bar"].to_numpy()
    sbt = out["bear_trend_bar"].to_numpy()
    always_in = np.zeros(n, dtype=int)
    state = 0
    for i in range(1, n):
        if btb[i] and btb[i - 1] and c[i] > prior_hh[i]:
            state = 1
        elif sbt[i] and sbt[i - 1] and c[i] < prior_ll[i]:
            state = -1
        always_in[i] = state
    out["always_in"] = always_in

    swing_highs, swing_lows = find_swings(h, l)
    out["swing_high_bar"], out["swing_high"] = _last_known(swing_highs, n, h)
    out["swing_low_bar"], out["swing_low"] = _last_known(swing_lows, n, l)
    out.attrs["swing_highs"] = swing_highs.as_list()
    out.attrs["swing_lows"] = swing_lows.as_list()
    return out


# ---- bar counting ---------------------------------------------------------------

def _latest_argmax(x: np.ndarray, window: int) -> np.ndarray:
    """Per bar i: position of the highest value in x[i-window+1 .. i], latest on ties."""
    n = len(x)
    padded = np.concatenate([np.full(window - 1, -np.inf), x])
    windows = sliding_window_view(padded, window)        # row i ends at bar i
    from_end = np.argmax(windows[:, ::-1], axis=1)       # first max in reverse = latest
    return np.arange(n) - from_end


def _next_count(x: np.ndarray, window: int = LEG_LOOKBACK) -> np.ndarray:
    """next_h for highs (pass -low for next_l).

    push[k]: x[k] > x[k-1] while x[k-1] was not > x[k-2] (a new push up).
    next[i] = 1 + pushes in (j, i], where j is the latest highest bar of the
    last ``window`` bars, if j < i and x[i] is not above x[i-1]; else 0.
    """
    n = len(x)
    if n == 0:
        return np.zeros(0, dtype=int)
    up = np.zeros(n, dtype=bool)
    up[1:] = x[1:] > x[:-1]
    was_up = np.concatenate([[False], up[:-1]])
    push = up & ~was_up
    cum = np.cumsum(push)
    j = _latest_argmax(x, window)
    counts = 1 + cum - cum[j]
    return np.where((j < np.arange(n)) & ~up, counts, 0).astype(int)


def bar_counts(df: pd.DataFrame) -> pd.DataFrame:
    """Add next_h / next_l: a stop beyond bar i would complete High/Low ``next``."""
    out = df.copy()
    out["next_h"] = _next_count(out["high"].to_numpy(dtype=float))
    out["next_l"] = _next_count(-out["low"].to_numpy(dtype=float))
    return out


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """add_bar_features + add_context + bar_counts."""
    return bar_counts(add_context(add_bar_features(df)))
