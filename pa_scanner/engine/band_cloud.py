"""Band + cloud breakout, then pullback ("band_cloud_pullback_long"; short = mirror).

Uses the EMA band (engine/ema_band.py), the Ichimoku cloud (engine/ichimoku.py)
and trendlines (engine/trendline.py). For a LONG, on daily bars:

a) BREAKOUT on bar b: close > band_top and close > cloud_top, and on none of
   the previous 5 bars was the close above both. The band must turn green
   (all EMAs up) on one of bars b..b+3, otherwise the breakout is dropped.
b) PULLBACK: within the 15 bars after b, at least one bar makes a lower low
   than the bar before it. A close below the lower of band_bottom and
   cloud_top (a failed breakout) cancels the setup.
c) ENTRY: the first High 1 or High 2 bar of that pullback (bars.next_h in
   {1, 2}) that is a good bull signal bar (close above its open, in its upper
   half), once the band has turned green. Buy stop one tick above its high,
   valid 1 session. If it does not trigger, the next H1/H2 signal bar in the
   window replaces it; once an order triggers the setup is done.
d) STOP: one tick below the pullback low, the lowest low of bars b+1..signal
   bar. No signal if the stop is more than 8% below the entry (``wide=True``,
   the daily view: such a signal is returned with rule_ok False, and it does
   not change the state of the setup, so the rule's own signals are the same).
e) TARGETS: T1 = 1R, T2 = 2R, T3 = measured move of the breakout leg:
   pullback low + (highest high from b-20 to the signal bar - lowest low of
   the 20 bars before b), if beyond T2; else 3R. (Research also tries exit X:
   hold until a close below band_bottom.)
f) TAGS: "trendline break" when a down trendline break happened between b-10
   and the signal bar ("no trendline break" otherwise), "EMA 20-60" (the set).
   ``trendline_required=True`` emits only signals with the break.

A new breakout replaces a running one. Every value on bar i uses bars 0..i.
``require_trigger=False`` gives the research control: every bar of a running
pullback (band green, a lower low seen, not cancelled) is a signal, without
the H1/H2 / signal-bar condition, and fills do not end the window.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from pa_scanner.engine.ema_band import EMA_SETS, ema_band, lengths_for, mtf_grid
from pa_scanner.engine.ichimoku import ichimoku
from pa_scanner.engine.trendline import trendlines

SETUP = {1: "band_cloud_pullback_long", -1: "band_cloud_pullback_short"}
QUIET_BARS = 5               # no close beyond both on the 5 bars before the breakout
GREEN_BARS = 3               # band must turn green within b..b+3
WINDOW = 15                  # pullback entries within 15 bars after b
MAX_STOP_PCT = 8.0
LEG_LOOKBACK = 20
TRENDLINE_BEFORE = 10        # trendline break between b-10 and the signal bar
COLUMNS = ["bar", "date", "setup", "direction", "entry", "stop", "expiry", "t3", "t3_basis",
           "breakout_bar", "bar_count", "trendline", "ema_set", "rule_ok"]


def _away(price: float, direction: int, tick: float) -> float:
    steps = price / tick
    steps = math.ceil(steps - 1e-6) if direction > 0 else math.floor(steps + 1e-6)
    return round(steps * tick, 2)


def features(p: pd.DataFrame, ema_set: str = "20-60", mtf: bool = True) -> pd.DataFrame:
    """Band, cloud, trendline (and MTF) columns on the index of a prepared frame."""
    lengths = lengths_for(ema_set)
    parts = [ema_band(p["close"], lengths), ichimoku(p), trendlines(p)]
    out = pd.concat(parts, axis=1)
    out.attrs["ema_set"], out.attrs["lengths"] = ema_set, lengths
    if mtf:
        grid = mtf_grid(p, lengths)
        out["mtf_up_count"] = grid.pop("mtf_up_count")
        out.attrs["mtf"] = grid
    return out


def _side(p: pd.DataFrame, f: pd.DataFrame, direction: int) -> dict[str, np.ndarray]:
    """Arrays seen from the long side (shorts: prices negated, so the long rules apply)."""
    n_ema = len(f.attrs.get("lengths") or [c for c in f if c.startswith("ema_") and c.count("_") == 1])
    g = lambda col: p[col].to_numpy(dtype=float)              # noqa: E731
    if direction > 0:
        return dict(h=g("high"), l=g("low"), c=g("close"), band_top=f["band_top"].to_numpy(float),
                    band_bottom=f["band_bottom"].to_numpy(float), cloud_top=f["cloud_top"].to_numpy(float),
                    green=f["up_count"].to_numpy(int) == n_ema, count=p["next_h"].to_numpy(int),
                    good=p["good_bull_signal"].to_numpy(bool), tl=f["trendline_break_up"].to_numpy(bool))
    return dict(h=-g("low"), l=-g("high"), c=-g("close"), band_top=-f["band_bottom"].to_numpy(float),
                band_bottom=-f["band_top"].to_numpy(float), cloud_top=-f["cloud_bottom"].to_numpy(float),
                green=f["up_count"].to_numpy(int) == 0, count=p["next_l"].to_numpy(int),
                good=p["good_bear_signal"].to_numpy(bool), tl=f["trendline_break_down"].to_numpy(bool))


def _scan(a: dict, direction: int, tick: float, trendline_required: bool, require_trigger: bool,
          start: int, wide: bool = False) -> list[dict]:
    h, l, c = a["h"], a["l"], a["c"]
    n = len(c)
    with np.errstate(invalid="ignore"):
        beyond = (c > a["band_top"]) & (c > a["cloud_top"])
        floor = np.fmin(a["band_bottom"], a["cloud_top"])
    rows: list[dict] = []
    state = None
    for i in range(n):
        if state is not None:
            if i - state["b"] > WINDOW:
                state = None
            elif require_trigger and state["pending"] is not None and h[i] >= state["pending"]:
                state = None                                  # the order triggered: setup done
        if i >= QUIET_BARS and beyond[i] and not beyond[i - QUIET_BARS:i].any():
            state = {"b": i, "green": i if a["green"][i] else None, "pullback": False, "pending": None}
            continue
        if state is None:
            continue
        b = state["b"]
        state["pending"] = None
        if not c[i] >= floor[i]:                              # closed back inside: failed breakout
            state = None
            continue
        if state["green"] is None:
            if i <= b + GREEN_BARS and a["green"][i]:
                state["green"] = i
            elif i >= b + GREEN_BARS:
                state = None
                continue
        if l[i] < l[i - 1]:
            state["pullback"] = True
        if state["green"] is None or not state["pullback"] or i < start:
            continue
        if require_trigger and not (a["count"][i] in (1, 2) and a["good"][i]):
            continue
        trend_break = bool(a["tl"][max(0, b - TRENDLINE_BEFORE):i + 1].any())
        if trendline_required and not trend_break:
            continue
        pullback_low = l[b + 1:i + 1].min()
        entry, stop = h[i] + tick, pullback_low - tick
        risk = entry - stop
        real_entry = entry if direction > 0 else -entry
        rule_ok = risk > 0 and risk / abs(real_entry) * 100 <= MAX_STOP_PCT
        if not rule_ok and not (wide and risk > 0):
            continue
        leg_high = h[max(0, b - LEG_LOOKBACK):i + 1].max()
        leg_low = l[max(0, b - LEG_LOOKBACK):b].min() if b > 0 else l[0]
        t3, basis = pullback_low + (leg_high - leg_low), "MM breakout leg"
        if t3 <= entry + 2 * risk:
            t3, basis = entry + 3 * risk, "3R"
        rows.append(dict(bar=i, entry=entry, stop=stop, t3=t3, t3_basis=basis, breakout_bar=b,
                         bar_count=int(a["count"][i]), trendline=trend_break, rule_ok=rule_ok))
        if rule_ok:
            state["pending"] = entry                          # a wide (shown only) signal changes nothing
    if direction < 0:
        for r in rows:
            r["entry"], r["stop"], r["t3"] = -r["entry"], -r["stop"], -r["t3"]
    for r in rows:
        r["entry"] = _away(r["entry"], direction, tick)
        r["stop"] = _away(r["stop"], -direction, tick)
        r["t3"] = round(round(r["t3"] / tick) * tick, 2)
    return rows


def signals(p: pd.DataFrame, f: pd.DataFrame | None = None, tick: float = 0.05, ema_set: str = "20-60",
            trendline_required: bool = False, require_trigger: bool = True, directions=(1, -1),
            start: int = 30, wide: bool = False) -> pd.DataFrame:
    """band_cloud_pullback_long / _short signals of a prepared frame (rules: module docstring).
    ``f`` = features(p, ema_set); computed if not given. ``wide``: also the signals whose stop
    is too far, with rule_ok False (display only)."""
    f = features(p, ema_set, mtf=False) if f is None else f
    ema_set = f.attrs.get("ema_set", ema_set)
    rows = []
    for d in directions:
        for r in _scan(_side(p, f, d), d, tick, trendline_required, require_trigger, start, wide):
            rows.append(dict(r, date=p.index[r["bar"]], setup=SETUP[d], direction=d, expiry=1, ema_set=ema_set))
    out = pd.DataFrame(rows, columns=COLUMNS)
    return out.sort_values(["bar", "setup"], kind="stable").reset_index(drop=True)


def tags(row, f: pd.DataFrame, last_bar: int) -> list[str]:
    """Card / journal tags of one band_cloud signal (``row`` has bar, direction, breakout_bar,
    bar_count, trendline, ema_set)."""
    long = int(row.direction) > 0
    ago = last_bar - int(row.breakout_bar)
    out = [f"band breakout {ago} bars ago", f"{'High' if long else 'Low'} {int(row.bar_count)}",
           "trendline break" if bool(row.trendline) else "no trendline break", f"EMA {row.ema_set}"]
    return out + context_tags(f, int(row.bar), long)


def context_tags(f: pd.DataFrame, i: int, long: bool) -> list[str]:
    """'band green', 'above cloud', 'cloud green', 'MTF 18/25' at bar i."""
    out = [f"band {f['band_state'].iat[i]}"]
    if f["cloud_pos"].iat[i]:
        out.append(f"{f['cloud_pos'].iat[i]} cloud")
        out.append(f"cloud {'green' if bool(f['cloud_green'].iat[i]) else 'red'}")
    if "mtf_up_count" in f:
        out.append(f"MTF {int(f['mtf_up_count'].iat[i])}/{5 * len(f.attrs['lengths'])}")
    return out


def trend_columns(f: pd.DataFrame, i: int) -> dict:
    """The candidate columns behind the card's Trend line, at bar i."""
    n = len(f.attrs["lengths"])
    return {"band_up": int(f["up_count"].iat[i]), "band_n": n, "cloud_pos": str(f["cloud_pos"].iat[i]),
            "cloud_green": bool(f["cloud_green"].iat[i]), "cloud_ahead_green": bool(f["ahead_green"].iat[i]),
            "mtf_up": int(f["mtf_up_count"].iat[i]) if "mtf_up_count" in f else -1, "mtf_n": 5 * n}


__all__ = ["EMA_SETS", "SETUP", "features", "signals", "tags", "context_tags", "trend_columns"]
