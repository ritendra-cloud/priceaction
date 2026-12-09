"""Ichimoku cloud on daily bars, causal (default settings 9 / 26 / 52, displacement 26).

    tenkan  = (highest high + lowest low) / 2 over 9 bars
    kijun   = the same over 26 bars
    span_a  = (tenkan + kijun) / 2
    span_b  = (highest high + lowest low) / 2 over 52 bars

The cloud drawn over bar t is the spans computed on bar t - 26, so on bar t
it uses only bars up to t - 26 (nothing ahead). TradingView's built-in Ichimoku
plots the spans displacement - 1 = 25 bars ahead, so its cloud under a bar is
the spans of 25 bars before: one bar later than here. Per bar:

    cloud_top / cloud_bottom   max / min of span_a[t-26], span_b[t-26]
    cloud_green                span_a[t-26] > span_b[t-26]: the colour of the cloud UNDER bar t
    ahead_green                span_a[t] > span_b[t]: the colour of the cloud computed today,
                               drawn 26 bars ahead (the right edge of the chart). After a rally
                               younger than ~26 bars the cloud under price is still red while
                               the cloud ahead is already green.
    cloud_pos                  "above" (close > top), "below" (close < bottom),
                               "inside", or "" while the cloud is not formed yet
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TENKAN, KIJUN, SPAN_B, DISPLACEMENT = 9, 26, 52, 26


def _mid(high: pd.Series, low: pd.Series, n: int) -> pd.Series:
    return (high.rolling(n, min_periods=n).max() + low.rolling(n, min_periods=n).min()) / 2


def ichimoku(df: pd.DataFrame, tenkan: int = TENKAN, kijun: int = KIJUN, span_b: int = SPAN_B,
             displacement: int = DISPLACEMENT) -> pd.DataFrame:
    high, low, close = df["high"].astype(float), df["low"].astype(float), df["close"].astype(float)
    out = pd.DataFrame(index=df.index)
    out["tenkan"] = _mid(high, low, tenkan)
    out["kijun"] = _mid(high, low, kijun)
    out["span_a"] = (out["tenkan"] + out["kijun"]) / 2
    out["span_b"] = _mid(high, low, span_b)
    a = out["span_a"].shift(displacement)
    b = out["span_b"].shift(displacement)
    out["cloud_a"], out["cloud_b"] = a, b
    out["cloud_top"] = np.fmax(a, b).where(a.notna() & b.notna())
    out["cloud_bottom"] = np.fmin(a, b).where(a.notna() & b.notna())
    out["cloud_green"] = (a > b).to_numpy()
    out["ahead_green"] = (out["span_a"] > out["span_b"]).to_numpy()
    top, bottom, c = out["cloud_top"].to_numpy(), out["cloud_bottom"].to_numpy(), close.to_numpy()
    with np.errstate(invalid="ignore"):
        out["cloud_pos"] = np.where(np.isnan(top), "", np.where(c > top, "above", np.where(c < bottom, "below",
                                                                                            "inside")))
    return out
