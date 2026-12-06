"""Ratings PA + SMC + OB (each 0-10, TOTAL 0-30) and the smc_ob entry type.

Fixed point rules, nothing fitted. Every value on bar i uses bars 0..i only.
Not proven to predict returns: see output/rating_research.md.

Features (``stock_features``): LuxAlgo SMC (engine/smc.py, swing size 50 =
the script default, internal 5), wugamlo order blocks (engine/order_blocks.py,
periods 5) and the research context filters F1-F6 (pa_scanner.research).
"trend structure" = the LuxAlgo swing bias.

For a LONG (shorts mirror: bearish for bullish, premium for discount, highs
for lows, below for above); R = |entry - stop|, T1 = entry + 1R, T2 = entry + 2R.

PA (Brooks), cap 10
  +4 a Brooks setup fires; +2 if 2 or more Brooks setups fire on the same stock
  and side; +1 per context filter passed (at most 4).
SMC, cap 10
  +3 structure up (``structure_ok``): the LATEST internal structure event is
     bullish (CHoCH up or BOS up) and either happened in the last 20 bars
     (``turning``: "turning up") or the swing bias is bullish too. A bullish
     swing bias whose latest internal event is BOS/CHoCH down scores 0.
     (Until 2026-12-06: swing bias bullish, or an internal CHoCH up in the
     last 10 bars, whatever the latest internal event was.)
  +3 close in the discount half (zone_pos <= 0.5), +1 more inside the narrow
     discount band; 0 in the premium half;
  +2 bullish liquidity sweep (EQL or swing low swept and reclaimed, last 5 bars);
  +2 the trailing swing high (the high a long runs into) is above T1.
OB, 0..10
  +4 close inside, or within 0.5 ATR(14) above, an unmitigated bullish OB
     (the nearest LuxAlgo swing, LuxAlgo internal or wugamlo block; the
     closest one counts, the tag names it);
  +2 that block is fresh (0-1 touches);
  +2 it was created by a break: every LuxAlgo block is (it is stored on a
     BOS/CHoCH); a wugamlo block counts if a swing or internal BOS/CHoCH up
     happened between its OB candle and the bar it became known;
  +2 no unmitigated bearish OB overlaps entry..T2 (room to the target),
  -3 instead if one overlaps entry..T1. Only the nearest block of each source
     is checked.

smc_ob_long (``smc_ob_signals``): structure up (``structure_ok``, as above), close in the discount half, the bar's low taps one of the nearest
unmitigated bullish OBs (low <= its top), and the bar closes up (close > open).
Entry: buy stop one tick above the high; stop: one tick below the OB bottom;
T1 / T2 = 1R / 2R; T3 = the nearest of the trailing swing high and the nearest
bearish OB bottoms above the entry if it is beyond T2, else 3R. Order valid 1 bar.

E4 (``ob_stop``): for a Brooks long whose signal bar's low sits inside a bullish
OB, the stop goes one tick below that OB's bottom (the lowest one if several).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from pa_scanner import research
from pa_scanner.engine.order_blocks import order_block_features
from pa_scanner.engine.smc import smc_features

SWING_SIZE = 50
INTERNAL_SIZE = 5
WUGAMLO_PERIODS = 5
CHOCH_RECENT = 10                # kept for older code paths; the rules use TURN_BARS
TURN_BARS = 20                   # "turning up": latest internal event up, at most 20 bars ago
NEAR_OB_ATR = 0.5
SMC_OB = {1: "smc_ob_long", -1: "smc_ob_short"}
SOURCES = (("LuxAlgo swing", "swing_{side}_ob_"), ("LuxAlgo internal", "internal_{side}_ob_"),
           ("wugamlo", "w_{side}_ob_"))
BUCKETS = ((0, 10, "0-10"), (11, 15, "11-15"), (16, 20, "16-20"), (21, 30, "21-30"))


def bucket(total) -> str:
    if total is None or pd.isna(total):
        return ""
    for lo, hi, name in BUCKETS:
        if lo <= total <= hi:
            return name
    return ""


def _away(price: float, direction: int, tick: float = 0.05) -> float:
    steps = price / tick
    steps = math.ceil(steps - 1e-6) if direction > 0 else math.floor(steps + 1e-6)
    return round(steps * tick, 2)


# ---- features ---------------------------------------------------------------------------

def stock_features(prepared: pd.DataFrame, ctx: pd.DataFrame | None = None) -> tuple[dict, dict]:
    """(feature arrays by column, research filter flags) for one stock's prepared frame."""
    smc = smc_features(prepared, swing_size=SWING_SIZE, internal_size=INTERNAL_SIZE)
    wug = order_block_features(prepared, periods=WUGAMLO_PERIODS).add_prefix("w_")
    feats = pd.concat([smc, wug], axis=1)
    idx = np.arange(len(feats))
    for name, suffix in (("last_up_break", "_UP"), ("last_down_break", "_DN")):
        hit = (smc["swing_event"].str.endswith(suffix) | smc["internal_event"].str.endswith(suffix)).to_numpy()
        feats[name] = pd.Series(np.where(hit, idx, np.nan)).ffill().to_numpy()
    for col in ("open", "high", "low", "close"):
        feats[col] = prepared[col].to_numpy(float)
    flags = research.compute_filters(prepared, ctx) if ctx is not None else None
    return {c: feats[c].to_numpy() for c in feats.columns}, flags


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x)) or pd.isna(x)


def event_direction(event) -> int:
    """'CHOCH_UP' / 'BOS_UP' -> 1, '..._DN' -> -1, else 0."""
    event = str(event or "")
    return 1 if event.endswith("_UP") else -1 if event.endswith("_DN") else 0


def turning(last_internal_event, bars_since, direction: int) -> bool:
    """The latest internal structure event is in ``direction`` and at most TURN_BARS old."""
    return (event_direction(last_internal_event) == direction and not _nan(bars_since)
            and bars_since <= TURN_BARS)


def structure_ok(swing_bias, last_internal_event, bars_since, direction: int) -> bool:
    """Structure with ``direction``: turning that way, or the swing bias agrees and the latest
    internal event is not against it (it is the same way, however old)."""
    if event_direction(last_internal_event) != direction:
        return False
    return turning(last_internal_event, bars_since, direction) or swing_bias == direction


def structure_mask(F: dict, direction: int) -> np.ndarray:
    """structure_ok on every bar."""
    ev = np.array([event_direction(e) for e in F["last_internal_event"]])
    since = np.nan_to_num(np.asarray(F["bars_since_internal_event"], dtype=float), nan=1e9)
    return (ev == direction) & ((since <= TURN_BARS) | (np.asarray(F["swing_bias"]) == direction))


def _blocks(F: dict, i: int, side: str):
    """The nearest block of each source on ``side`` ('bull' / 'bear') at bar i."""
    for order, (name, pattern) in enumerate(SOURCES):
        p = pattern.format(side=side)
        top, bottom = F[p + "top"][i], F[p + "bottom"][i]
        if _nan(top) or _nan(bottom):
            continue
        yield order, name, p, float(top), float(bottom)


# ---- ratings ----------------------------------------------------------------------------

def rate(F: dict, i: int, direction: int, entry: float, stop: float, fires: bool = False,
         confluence: int = 0, n_filters: int = 0) -> dict:
    """PA, SMC, OB, TOTAL and the tag list for one signal on bar i (rules: module docstring)."""
    long = direction > 0
    side, other = ("bull", "bear") if long else ("bear", "bull")
    risk = abs(entry - stop)
    t1, t2 = entry + direction * risk, entry + 2 * direction * risk
    tags: list[str] = []

    pa = 0
    if fires:
        pa += 4
        tags.append("Brooks setup")
    if confluence >= 2:
        pa += 2
        tags.append(f"confluence {confluence}")
    k = min(int(n_filters or 0), 4)
    pa += k
    if k:
        tags.append(f"{k} filter{'s' if k > 1 else ''}")
    pa = min(pa, 10)

    smc = 0
    up_down = "up" if long else "down"
    since = F["bars_since_internal_event"][i]
    internal = F["last_internal_event"][i]
    if structure_ok(F["swing_bias"][i], internal, since, direction):
        smc += 3
        if turning(internal, since, direction):
            kind = "CHoCH" if str(internal).startswith("CHOCH") else "BOS"
            tags.append(f"internal {kind} {up_down} {int(since)} bars ago")
        else:
            event = str(F["last_swing_event"][i]).replace("CHOCH", "CHoCH").replace("_UP", " up").replace("_DN", " down")
            tags.append(f"swing {event}" if event else f"swing trend {up_down}")
    elif F["swing_bias"][i] == direction:
        tags.append(f"swing {up_down} but internal {'down' if long else 'up'}")
    want = "discount" if long else "premium"
    if F["zone_half"][i] == want:
        smc += 3
        if F["zone"][i] == want:
            smc += 1
            tags.append(f"{want} band")
        else:
            tags.append(want)
    elif F["zone_half"][i]:
        tags.append("premium" if long else "discount")
    if F["liquidity_sweep_low" if long else "liquidity_sweep_high"][i]:
        smc += 2
        tags.append(f"{'low' if long else 'high'} swept")
    extreme = F["trailing_top" if long else "trailing_bottom"][i]
    if not _nan(extreme) and (extreme - t1) * direction > 0:
        smc += 2
        tags.append(f"swing {'high' if long else 'low'} beyond T1")
    smc = min(smc, 10)

    ob = 0
    best = None
    for order, name, p, top, bottom in _blocks(F, i, side):
        d = F[p + "distance_atr"][i]
        if _nan(d) or d > NEAR_OB_ATR:
            continue
        if best is None or (d, order) < (best[0], best[1]):
            best = (float(d), order, name, p)
    if best is not None:
        d, _, name, p = best
        ob += 4
        fresh = (F[p + "touches"][i] or 0) <= 1
        if name.startswith("LuxAlgo"):
            displaced = True
        else:
            known = i - int(F[p + "age"][i])
            last_break = F["last_up_break" if long else "last_down_break"][known]
            displaced = not _nan(last_break) and last_break >= known - (WUGAMLO_PERIODS + 1)
        ob += 2 * fresh + 2 * displaced
        where = "in" if d == 0 else f"{d:.1f} ATR {'above' if long else 'below'}"
        tags.append(f"{where} {'fresh ' if fresh else ''}{side} OB ({name}{', from break' if displaced else ''})")
    before_t1 = before_t2 = False
    for _, name, p, top, bottom in _blocks(F, i, other):
        if long:
            before_t2 |= bottom < t2 and top > entry
            before_t1 |= bottom < t1 and top > entry
        else:
            before_t2 |= top > t2 and bottom < entry
            before_t1 |= top > t1 and bottom < entry
    if before_t1:
        ob -= 3
        tags.append(f"{other} OB before T1")
    elif before_t2:
        tags.append(f"{other} OB before T2")
    else:
        ob += 2
        tags.append("room to T2")
    ob = max(0, min(ob, 10))
    return {"pa": pa, "smc": smc, "ob": ob, "total": pa + smc + ob, "tags": " | ".join(tags)}


# ---- smc_ob signals ------------------------------------------------------------------------

def smc_ob_signals(F: dict, dates: pd.Index, tick: float = 0.05, require_trigger: bool = True) -> pd.DataFrame:
    """smc_ob_long / smc_ob_short signals on every bar (rules: module docstring).
    ``require_trigger=False`` drops the bull/bear close (the same-condition control)."""
    o, h, l, c = F["open"], F["high"], F["low"], F["close"]
    half = F["zone_half"]
    rows = []
    for direction in (1, -1):
        long = direction > 0
        side = "bull" if long else "bear"
        trend = structure_mask(F, direction)
        zone = half == ("discount" if long else "premium")
        bar_ok = (c > o) if long else (c < o)
        cand = np.flatnonzero(trend & zone & (bar_ok if require_trigger else True))
        for i in cand:
            tapped = None
            for order, name, p, top, bottom in _blocks(F, i, side):
                hit = l[i] <= top if long else h[i] >= bottom
                if hit:
                    d = F[p + "distance_atr"][i]
                    key = (0.0 if _nan(d) else float(d), order)
                    if tapped is None or key < tapped[0]:
                        tapped = (key, name, top, bottom)
            if tapped is None:
                continue
            _, name, top, bottom = tapped
            if long:
                entry, stop = _away(h[i] + tick, 1, tick), _away(bottom - tick, -1, tick)
            else:
                entry, stop = _away(l[i] - tick, -1, tick), _away(top + tick, 1, tick)
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            t2 = entry + 2 * direction * risk
            levels = []
            extreme = F["trailing_top" if long else "trailing_bottom"][i]
            if not _nan(extreme):
                levels.append((float(extreme), "swing high" if long else "swing low"))
            for _, _, p, otop, obottom in _blocks(F, i, "bear" if long else "bull"):
                levels.append((obottom if long else otop, "bear OB" if long else "bull OB"))
            ahead = [(lv, b) for lv, b in levels if (lv - entry) * direction > 0]
            t3, basis = entry + 3 * direction * risk, "3R"
            if ahead:
                lv, b = min(ahead, key=lambda x: abs(x[0] - entry))
                if (lv - t2) * direction > 0:
                    t3, basis = lv, b
            rows.append(dict(bar=int(i), date=dates[i], setup=SMC_OB[direction], direction=direction,
                             entry=entry, stop=stop, expiry=1, t3=round(round(t3 / tick) * tick, 2),
                             t3_basis=basis, ob_source=name))
    cols = ["bar", "date", "setup", "direction", "entry", "stop", "expiry", "t3", "t3_basis", "ob_source"]
    return pd.DataFrame(rows, columns=cols).sort_values(["bar", "setup"], kind="stable").reset_index(drop=True)


def ob_stop(F: dict, i: int, direction: int, tick: float = 0.05) -> float:
    """E4 stop: one tick beyond the OB the signal bar's low (high for shorts) sits in; NaN if none."""
    long = direction > 0
    price = F["low" if long else "high"][i]
    inside = [(bottom if long else top) for _, _, _, top, bottom in _blocks(F, i, "bull" if long else "bear")
              if bottom <= price <= top]
    if not inside:
        return float("nan")
    return _away(min(inside) - tick, -1, tick) if long else _away(max(inside) + tick, 1, tick)
