# Port of 'Order Block Finder' (c) wugamlo,
# licensed MPL 2.0, https://mozilla.org/MPL/2.0/.
# Modified: ported to Python, made causal.
#
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, You can
# obtain one at https://mozilla.org/MPL/2.0/. This file stays under MPL 2.0.
"""wugamlo order blocks on daily bars, CAUSAL: row i uses bars 0..i.

Defaults as in the script: periods=5, threshold=0.0, usewicks=False.

On bar i with ob = i - (periods + 1):
  bullish OB: close[ob] < open[ob], every bar i-periods .. i-1 closed above its
    open, and |close[ob] - close[i-1]| / close[ob] * 100 >= threshold.
    Zone: open[ob] (high[ob] with usewicks) down to low[ob]; mid = average.
  bearish OB: the mirror; zone open[ob] (low[ob] with usewicks) up to high[ob].
As in the Pine code, the current bar i is NOT part of the pattern (it checks
bars [1..periods] and the OB at [periods+1]). TradingView draws the label on
the OB candle (offset -ob_period); here the OB is known only at bar i, i.e.
periods + 1 bars after the OB candle, never earlier.

The script never removes order blocks. OUR rules (not in the script):
  mitigation: a bullish OB is mitigated when a close goes below its low, a
    bearish OB when a close goes above its high (checked from the bar after it
    became known);
  touches: entries into the zone after the OB is known, i.e. bars whose range
    overlaps the zone when the previous bar's range did not.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

BULL, BEAR = 1, -1


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, length: int = 14) -> np.ndarray:
    """Wilder ATR (RMA of the true range, seeded with the mean of the first ``length``)."""
    n = len(high)
    tr = high - low
    if n > 1:
        prev = close[:-1]
        tr[1:] = np.maximum.reduce([high[1:] - low[1:], np.abs(high[1:] - prev), np.abs(low[1:] - prev)])
    out = np.full(n, np.nan)
    if n >= length:
        out[length - 1] = tr[:length].mean()
        for k in range(length, n):
            out[k] = (out[k - 1] * (length - 1) + tr[k]) / length
    return out


def _run(df: pd.DataFrame, periods: int, threshold: float, usewicks: bool):
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    n = len(df)
    atr = _atr(h, l, c)
    up = (c > o).astype(int)
    down = (c < o).astype(int)
    o, h, l, c, atr = (x.tolist() for x in (o, h, l, c, atr))       # plain floats: faster one by one
    active: list[dict] = []
    found: list[dict] = []
    rows = []
    for i in range(n):
        events = []
        # existing blocks: mitigation, then taps (ours)
        keep = []
        for ob in active:
            overlap = bool(l[i] <= ob["top"] and h[i] >= ob["bottom"])
            if (ob["bias"] == BULL and c[i] < ob["bottom"]) or (ob["bias"] == BEAR and c[i] > ob["top"]):
                events.append("MITIGATED_BULL" if ob["bias"] == BULL else "MITIGATED_BEAR")
                ob["mitigated_bar"] = i
                continue
            if overlap and not ob["in_zone"]:
                ob["touches"] += 1
                events.append("TAP_BULL_OB" if ob["bias"] == BULL else "TAP_BEAR_OB")
            ob["in_zone"] = overlap
            keep.append(ob)
        active = keep

        # new blocks known on this bar
        k = i - (periods + 1)
        if k >= 0:
            run = slice(i - periods, i)
            move = abs(c[k] - c[i - 1]) / c[k] * 100
            if move >= threshold:
                if c[k] < o[k] and up[run].sum() == periods:
                    top = h[k] if usewicks else o[k]
                    events.append("NEW_BULL_OB")
                    active.append(_block(BULL, top, l[k], k, i, l, h))
                if c[k] > o[k] and down[run].sum() == periods:
                    bottom = l[k] if usewicks else o[k]
                    events.append("NEW_BEAR_OB")
                    active.append(_block(BEAR, h[k], bottom, k, i, l, h))
            for ob in active:
                if ob["known_bar"] == i:
                    found.append(ob)

        row = {"ob_event": " ".join(events)}
        for side, bias in (("bull", BULL), ("bear", BEAR)):
            prefix = f"{side}_ob_"
            pool = [ob for ob in active if ob["bias"] == bias
                    and (ob["bottom"] <= c[i] if bias == BULL else ob["top"] >= c[i])]
            best = min(pool, key=lambda ob: _distance(ob, c[i]), default=None)
            if best is None:
                row.update({prefix + x: np.nan for x in ("top", "bottom", "mid", "age", "touches", "distance_atr")})
                row[prefix + "inside_now"] = False
                continue
            d = _distance(best, c[i])
            row.update({prefix + "top": best["top"], prefix + "bottom": best["bottom"],
                        prefix + "mid": (best["top"] + best["bottom"]) / 2, prefix + "age": i - best["known_bar"],
                        prefix + "touches": best["touches"], prefix + "inside_now": d == 0,
                        prefix + "distance_atr": d / atr[i] if atr[i] > 0 else np.nan})
        rows.append(row)
    return pd.DataFrame(rows, index=df.index), found


def _block(bias, top, bottom, ob_bar, known_bar, low, high) -> dict:
    return {"bias": bias, "top": float(top), "bottom": float(bottom), "ob_bar": ob_bar, "known_bar": known_bar,
            "touches": 0, "in_zone": bool(low[known_bar] <= top and high[known_bar] >= bottom),
            "mitigated_bar": None}


def _distance(ob: dict, close: float) -> float:
    if ob["bottom"] <= close <= ob["top"]:
        return 0.0
    return min(abs(close - ob["top"]), abs(close - ob["bottom"]))


def order_block_features(df: pd.DataFrame, periods: int = 5, threshold: float = 0.0,
                         usewicks: bool = False) -> pd.DataFrame:
    """One row per bar: the nearest unmitigated bullish OB at/below the close and bearish
    OB at/above it (top, bottom, mid, age since known, touches, inside_now,
    distance_atr in ATR(14)), and ``ob_event`` (space-separated: NEW_BULL_OB,
    NEW_BEAR_OB, TAP_BULL_OB, TAP_BEAR_OB, MITIGATED_BULL, MITIGATED_BEAR)."""
    return _run(df, periods, threshold, usewicks)[0]


def order_blocks(df: pd.DataFrame, periods: int = 5, threshold: float = 0.0,
                 usewicks: bool = False) -> pd.DataFrame:
    """Every order block found: OB candle date, date known, zone, mitigation date (or NaT)."""
    found = _run(df, periods, threshold, usewicks)[1]
    dates = df.index
    return pd.DataFrame([{
        "bias": "bullish" if ob["bias"] == BULL else "bearish",
        "ob_date": dates[ob["ob_bar"]], "known_date": dates[ob["known_bar"]],
        "top": ob["top"], "bottom": ob["bottom"], "touches": ob["touches"],
        "mitigated_date": dates[ob["mitigated_bar"]] if ob["mitigated_bar"] is not None else pd.NaT,
    } for ob in found], columns=["bias", "ob_date", "known_date", "top", "bottom", "touches", "mitigated_date"])
