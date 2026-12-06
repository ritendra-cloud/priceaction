"""Down and up trendlines from confirmed swing pivots, causal.

A swing high is a bar whose high is above the PIVOT_LENGTH (5) bars on each
side; it is known only PIVOT_LENGTH bars later. On each bar:

  down trendline: the line through the last two KNOWN swing highs when the
    second is lower than the first, extended to this bar.
    trendline_break_up = the first close above that line (once per line; a
    new swing high gives a new line).
  up trendline (mirror): through the last two known swing lows when the
    second is higher; trendline_break_down = the first close below it.

Columns: dl_p1_bar, dl_p1, dl_p2_bar, dl_p2, dl_value, trendline_break_up
and ul_p1_bar, ul_p1, ul_p2_bar, ul_p2, ul_value, trendline_break_down
(bar numbers are positions in the frame, -1 / NaN when there is no line).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from pa_scanner.engine.bars import _pivots

PIVOT_LENGTH = 5


def _lines(x: np.ndarray, c: np.ndarray, k: int, falling: bool) -> dict[str, np.ndarray]:
    """Lines through the last two confirmed pivots of x (pivots of -low for the up line)."""
    n = len(x)
    piv = _pivots(x, k)
    p1b, p2b = np.full(n, -1), np.full(n, -1)
    p1, p2, value = np.full(n, np.nan), np.full(n, np.nan), np.full(n, np.nan)
    brk = np.zeros(n, dtype=bool)
    known, broken_line = 0, -1
    for i in range(n):
        while known < len(piv.confirmed_at) and piv.confirmed_at[known] <= i:
            known += 1
        if known < 2:
            continue
        a, b = known - 2, known - 1
        ya, yb = piv.price[a], piv.price[b]
        if not yb < ya:                         # x is high (falling) or -low (rising lows)
            continue
        ba, bb = int(piv.pivot_bar[a]), int(piv.pivot_bar[b])
        v = yb + (yb - ya) / (bb - ba) * (i - bb)
        p1b[i], p2b[i], p1[i], p2[i], value[i] = ba, bb, ya, yb, v
        if broken_line != b and c[i] > v:
            brk[i] = True
            broken_line = b
    sign = 1.0 if falling else -1.0
    return {"p1_bar": p1b, "p1": sign * p1, "p2_bar": p2b, "p2": sign * p2, "value": sign * value, "break": brk}


def trendlines(df: pd.DataFrame, k: int = PIVOT_LENGTH) -> pd.DataFrame:
    h, l, c = (df[col].to_numpy(dtype=float) for col in ("high", "low", "close"))
    down = _lines(h, c, k, falling=True)
    up = _lines(-l, -c, k, falling=False)
    out = pd.DataFrame(index=df.index)
    for prefix, d in (("dl_", down), ("ul_", up)):
        for name in ("p1_bar", "p1", "p2_bar", "p2", "value"):
            out[prefix + name] = d[name]
    out["trendline_break_up"] = down["break"]
    out["trendline_break_down"] = up["break"]
    return out
