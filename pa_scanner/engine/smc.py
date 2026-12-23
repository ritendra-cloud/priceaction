# Port of 'Smart Money Concepts [LuxAlgo]' (c) LuxAlgo,
# licensed CC BY-NC-SA 4.0, https://creativecommons.org/licenses/by-nc-sa/4.0/.
# Modified: ported to Python, made causal. Non-commercial use only.
"""Smart Money Concepts features on daily bars, CAUSAL: row i uses bars 0..i.

Follows the LuxAlgo Pine script with its defaults: swing size 50, internal
size 5, equal highs/lows size 3 with threshold 0.1 x ATR(200), order-block
filter "Atr", mitigation "High/Low", internal confluence filter off. Fair
value gaps and the MTF highs/lows are left out.

Where the script draws back in time, a pivot here exists only from the bar
where it is CONFIRMED: a pivot at bar p of size n is known at bar p + n.

    leg(size)   on bar i: high[i-size] > max(high[i-size+1..i]) -> BEARISH leg (0);
                elif low[i-size] < min(low[i-size+1..i]) -> BULLISH leg (1).
                A change to bullish confirms a pivot LOW at i-size, to bearish a
                pivot HIGH (known at bar i).
    structure   close crosses the pivot level (Pine ta.crossover: close[i] > level[i]
                and close[i-1] <= level[i-1]) and the pivot was not crossed yet:
                CHoCH if the trend bias was the other way, else BOS; the bias flips
                and an order block is stored. Internal structure counts only when
                the internal pivot level differs from the swing pivot level (Pine's
                extraCondition; while the swing pivot is still na, Pine's na
                comparison is false, so internal breaks wait for the first swing pivot).
    order block parsed high/low swap on bars with range >= 2 x ATR(200); bullish
                break: the bar with the MIN parsed low among pivot.barIndex..i-1;
                bearish: MAX parsed high. Removed when low < bottom (bullish) or
                high > top (bearish), checked on every bar including the one it
                was stored on (as in Pine). 100 per list, newest first.
    trailing    top / bottom reset to each new swing pivot high / low, then
                top = max(top, high), bottom = min(bottom, low) every bar.

Alerts: every currentAlerts flag the script sets is a per-bar event in
``smc_event`` (space-separated, empty on most bars):
    SWING_BOS_UP / SWING_BOS_DN / SWING_CHOCH_UP / SWING_CHOCH_DN, the same with
    INTERNAL_, SWING_BULL_OB_MITIGATED / SWING_BEAR_OB_MITIGATED / INTERNAL_..._MITIGATED
    (Pine: swing/internal Bullish/BearishOrderBlock, set when a block is removed),
    EQH / EQL (Pine: equalHighs / equalLows). Fair value gap alerts are left out
    with the gaps. On an EQH/EQL bar, eq_level / eq_prev_level / eq_prev_date give
    the new pivot, the earlier one and the earlier one's date.

Use ``smc_features(df)``; ``smc_events(df)`` lists the structure breaks,
pivots, equal highs/lows and order blocks for checking against a chart.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

BULLISH, BEARISH = 1, -1
BULLISH_LEG, BEARISH_LEG = 1, 0
MAX_ORDER_BLOCKS = 100
SWEEP_BARS = 5


def pine_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, length: int) -> np.ndarray:
    """ta.atr: RMA of the true range, seeded with the simple mean of the first ``length``
    values (na before that). The first bar's true range is high - low."""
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


def legs(high: np.ndarray, low: np.ndarray, size: int) -> np.ndarray:
    """leg(size) on every bar (0 = bearish leg, 1 = bullish leg; 0 before any change)."""
    n = len(high)
    hh = pd.Series(high).rolling(size, min_periods=size).max().to_numpy()
    ll = pd.Series(low).rolling(size, min_periods=size).min().to_numpy()
    out = np.zeros(n, dtype=int)
    current = BEARISH_LEG
    for i in range(size, n):
        if high[i - size] > hh[i]:
            current = BEARISH_LEG
        elif low[i - size] < ll[i]:
            current = BULLISH_LEG
        out[i] = current
    return out


@dataclass
class Pivot:
    current: float = np.nan
    last: float = np.nan
    bar: int = -1
    crossed: bool = False


@dataclass
class OrderBlock:
    top: float
    bottom: float
    bias: int
    ob_bar: int            # the bar whose high/low make the block
    known_bar: int         # the bar of the break that created it
    touches: int = 0
    in_zone: bool = False  # previous bar's range overlapped the block (for touches)


@dataclass
class _Structure:
    size: int
    leg: np.ndarray
    high: Pivot = field(default_factory=Pivot)
    low: Pivot = field(default_factory=Pivot)


def _event_name(tag: str, up: bool) -> str:
    return f"{tag}_{'UP' if up else 'DN'}"


def _nearest(blocks: list[OrderBlock], bias: int, close: float) -> OrderBlock | None:
    best, best_d = None, np.inf
    for ob in blocks:
        if ob.bias != bias:
            continue
        d = 0.0 if ob.bottom <= close <= ob.top else min(abs(close - ob.top), abs(close - ob.bottom))
        if d < best_d:
            best, best_d = ob, d
    return best


def _run(df: pd.DataFrame, swing_size: int, internal_size: int, eq_size: int, eq_threshold: float,
         atr_length: int) -> tuple[pd.DataFrame, list[dict]]:
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    n = len(df)
    atr200 = pine_atr(h, l, c, atr_length)
    atr14 = pine_atr(h, l, c, 14)
    with np.errstate(invalid="ignore"):
        high_vol = (h - l) >= 2 * atr200              # False while ATR(200) is na
    parsed_high = np.where(high_vol, l, h)
    parsed_low = np.where(high_vol, h, l)

    swing = _Structure(swing_size, legs(h, l, swing_size))
    internal = _Structure(internal_size, legs(h, l, internal_size))
    equal = _Structure(eq_size, legs(h, l, eq_size))
    # plain floats from here on: reading one value of a numpy array costs several times more
    h, l, c, atr200, atr14 = (x.tolist() for x in (h, l, c, atr200, atr14))
    trend = {"swing": 0, "internal": 0}
    blocks: dict[str, list[OrderBlock]] = {"swing": [], "internal": []}
    prev_level = {("swing", "high"): np.nan, ("swing", "low"): np.nan,
                  ("internal", "high"): np.nan, ("internal", "low"): np.nan}
    top = bottom = np.nan
    eqh = eqh_prev = eql = eql_prev = np.nan
    eqh_bar = eql_bar = -1
    last_event = {"swing": "", "internal": ""}
    last_event_bar = {"swing": -1, "internal": -1}
    events: list[dict] = []
    rows: list[dict] = []
    sweep_low_levels: list[tuple[float, float]] = []   # per bar: (latest EQL, swing low) as of that bar
    sweep_high_levels: list[tuple[float, float]] = []

    for i in range(n):
        alerts: list[str] = []                 # currentAlerts of this bar
        eq_info = (np.nan, np.nan, -1)         # (level, earlier level, earlier pivot bar)
        # ---- pivots (getCurrentStructure: swing, internal, equal highs/lows) ----
        for name, st in (("swing", swing), ("internal", internal), ("equal", equal)):
            if i == 0:
                continue
            change = st.leg[i] - st.leg[i - 1]
            if change == 0:
                continue
            p_bar = i - st.size
            if change == 1:                                       # pivot LOW
                p, level = st.low, l[p_bar]
                if name == "equal" and not np.isnan(p.current) and not np.isnan(atr200[i]) \
                        and abs(p.current - level) < eq_threshold * atr200[i]:
                    eql_prev, eql, eql_bar = p.current, level, i
                    alerts.append("EQL")
                    eq_info = (level, p.current, p.bar)
                    events.append(dict(kind="EQL", bar=i, pivot_bar=p_bar, level=level, other=p.current))
                p.last, p.current, p.crossed, p.bar = p.current, level, False, p_bar
                if name == "swing":
                    bottom = level
                    events.append(dict(kind="LL" if level < p.last else "HL", bar=i, pivot_bar=p_bar, level=level))
            else:                                                 # pivot HIGH
                p, level = st.high, h[p_bar]
                if name == "equal" and not np.isnan(p.current) and not np.isnan(atr200[i]) \
                        and abs(p.current - level) < eq_threshold * atr200[i]:
                    eqh_prev, eqh, eqh_bar = p.current, level, i
                    alerts.append("EQH")
                    eq_info = (level, p.current, p.bar)
                    events.append(dict(kind="EQH", bar=i, pivot_bar=p_bar, level=level, other=p.current))
                p.last, p.current, p.crossed, p.bar = p.current, level, False, p_bar
                if name == "swing":
                    top = level
                    events.append(dict(kind="HH" if level > p.last else "LH", bar=i, pivot_bar=p_bar, level=level))

        # ---- structure (displayStructure: internal first, then swing) ----
        now = {"swing": "", "internal": ""}
        for name, st in (("internal", internal), ("swing", swing)):
            for kind in ("high", "low"):
                p = st.high if kind == "high" else st.low
                if name == "internal":
                    ref = swing.high if kind == "high" else swing.low
                    extra = not np.isnan(p.current) and not np.isnan(ref.current) and p.current != ref.current
                else:
                    extra = True
                before = prev_level[(name, kind)]
                if i == 0 or np.isnan(p.current) or np.isnan(before) or p.crossed or not extra:
                    continue
                up = kind == "high"
                crossed = (c[i] > p.current and c[i - 1] <= before) if up else (c[i] < p.current and c[i - 1] >= before)
                if not crossed:
                    continue
                tag = "CHOCH" if trend[name] == (BEARISH if up else BULLISH) else "BOS"
                p.crossed = True
                trend[name] = BULLISH if up else BEARISH
                event = _event_name(tag, up)
                now[name], last_event[name], last_event_bar[name] = event, event, i
                alerts.append(f"{name.upper()}_{event}")
                window = slice(p.bar, i)
                if up:
                    k = p.bar + int(np.argmin(parsed_low[window]))
                else:
                    k = p.bar + int(np.argmax(parsed_high[window]))
                ob = OrderBlock(parsed_high[k], parsed_low[k], BULLISH if up else BEARISH, k, i)
                ob.in_zone = bool(l[i] <= ob.top and h[i] >= ob.bottom)
                if len(blocks[name]) >= MAX_ORDER_BLOCKS:
                    blocks[name].pop()
                blocks[name].insert(0, ob)
                events.append(dict(kind=f"{name}_{event}", bar=i, pivot_bar=p.bar, level=p.current,
                                   ob_bar=k, ob_top=ob.top, ob_bottom=ob.bottom))
        for name in ("swing", "internal"):
            st = swing if name == "swing" else internal
            prev_level[(name, "high")], prev_level[(name, "low")] = st.high.current, st.low.current

        # ---- order blocks: touches (ours), then mitigation (deleteOrderBlocks) ----
        for name in ("internal", "swing"):
            keep = []
            for ob in blocks[name]:
                if ob.known_bar < i:
                    overlap = bool(l[i] <= ob.top and h[i] >= ob.bottom)
                    if overlap and not ob.in_zone:
                        ob.touches += 1
                    ob.in_zone = overlap
                if (ob.bias == BEARISH and h[i] > ob.top) or (ob.bias == BULLISH and l[i] < ob.bottom):
                    alert = f"{name.upper()}_{'BULL' if ob.bias == BULLISH else 'BEAR'}_OB_MITIGATED"
                    if alert not in alerts:            # Pine sets one flag per kind and bar
                        alerts.append(alert)
                    events.append(dict(kind=f"{name}_ob_mitigated", bar=i, ob_bar=ob.ob_bar,
                                       ob_top=ob.top, ob_bottom=ob.bottom, bias=ob.bias))
                    continue
                keep.append(ob)
            blocks[name] = keep

        # ---- trailing extremes ----
        if not np.isnan(top):
            top = max(top, h[i])
        if not np.isnan(bottom):
            bottom = min(bottom, l[i])

        # ---- liquidity sweeps (OUR addition, not in the LuxAlgo script) ----
        # A low in the last 5 bars went below the latest EQL or swing low (as known on
        # that bar) and the current close is back above that level. Mirror for highs.
        sweep_low_levels.append((eql, swing.low.current))
        sweep_high_levels.append((eqh, swing.high.current))
        sweep_low = sweep_high = False
        for j in range(max(0, i - SWEEP_BARS + 1), i + 1):
            for level in sweep_low_levels[j]:
                if not np.isnan(level) and l[j] < level and c[i] > level:
                    sweep_low = True
            for level in sweep_high_levels[j]:
                if not np.isnan(level) and h[j] > level and c[i] < level:
                    sweep_high = True

        # ---- row ----
        row = {
            "swing_bias": trend["swing"], "internal_bias": trend["internal"],
            "swing_event": now["swing"], "internal_event": now["internal"],
            "last_swing_event": last_event["swing"],
            "bars_since_swing_event": i - last_event_bar["swing"] if last_event_bar["swing"] >= 0 else np.nan,
            "last_internal_event": last_event["internal"],
            "bars_since_internal_event": i - last_event_bar["internal"] if last_event_bar["internal"] >= 0 else np.nan,
            "trailing_top": top, "trailing_bottom": bottom,
            # the latest confirmed pivot levels (ours: for provisional stops and targets)
            "swing_high_level": swing.high.current, "swing_low_level": swing.low.current,
            "internal_high_level": internal.high.current, "internal_low_level": internal.low.current,
            "top_strength": "" if np.isnan(top) else ("strong" if trend["swing"] == BEARISH else "weak"),
            "bottom_strength": "" if np.isnan(bottom) else ("strong" if trend["swing"] == BULLISH else "weak"),
            "smc_event": " ".join(alerts),
            "eq_level": eq_info[0], "eq_prev_level": eq_info[1],
            "eq_prev_date": df.index[eq_info[2]] if eq_info[2] >= 0 else pd.NaT,
            "eqh": eqh, "eqh_prev": eqh_prev, "eql": eql, "eql_prev": eql_prev,
            "bars_since_eqh": i - eqh_bar if eqh_bar >= 0 else np.nan,
            "bars_since_eql": i - eql_bar if eql_bar >= 0 else np.nan,
            "liquidity_sweep_low": sweep_low, "liquidity_sweep_high": sweep_high,
        }
        zone, pos = "none", np.nan
        if not np.isnan(top) and not np.isnan(bottom) and top > bottom:
            pos = (c[i] - bottom) / (top - bottom)
            if 0.95 * top + 0.05 * bottom <= c[i] <= top:
                zone = "premium"
            elif 0.475 * top + 0.525 * bottom <= c[i] <= 0.525 * top + 0.475 * bottom:
                zone = "equilibrium"
            elif bottom <= c[i] <= 0.95 * bottom + 0.05 * top:
                zone = "discount"
        row.update(zone=zone, zone_pos=pos,
                   zone_half="" if np.isnan(pos) else ("premium" if pos > 0.5 else "discount"))
        for name in ("swing", "internal"):
            for side, bias in (("bull", BULLISH), ("bear", BEARISH)):
                ob = _nearest(blocks[name], bias, c[i])
                prefix = f"{name}_{side}_ob_"
                if ob is None:
                    row.update({prefix + k: np.nan for k in ("top", "bottom", "age", "touches", "distance_atr")})
                    row[prefix + "inside_now"] = False
                    continue
                inside = ob.bottom <= c[i] <= ob.top
                dist = 0.0 if inside else min(abs(c[i] - ob.top), abs(c[i] - ob.bottom))
                row.update({prefix + "top": ob.top, prefix + "bottom": ob.bottom, prefix + "age": i - ob.known_bar,
                            prefix + "touches": ob.touches, prefix + "inside_now": inside,
                            prefix + "distance_atr": dist / atr14[i] if atr14[i] > 0 else np.nan})
        rows.append(row)

    dates = df.index
    for e in events:
        for key in ("bar", "pivot_bar", "ob_bar"):
            if key in e:
                e[key.replace("bar", "date")] = dates[e[key]]
    return pd.DataFrame(rows, index=df.index), events


def smc_features(df: pd.DataFrame, swing_size: int = 50, internal_size: int = 5, eq_size: int = 3,
                 eq_threshold: float = 0.1, atr_length: int = 200) -> pd.DataFrame:
    """One row per bar of ``df`` (lower-case OHLC columns); see the module docstring.
    Biases: 1 bullish, -1 bearish, 0 none yet."""
    return _run(df, swing_size, internal_size, eq_size, eq_threshold, atr_length)[0]


def smc_events(df: pd.DataFrame, swing_size: int = 50, internal_size: int = 5, eq_size: int = 3,
               eq_threshold: float = 0.1, atr_length: int = 200) -> pd.DataFrame:
    """Every pivot (HH/LH/HL/LL), EQH/EQL, structure break with its order block, and
    order-block mitigation, with the bar it became known (``date``)."""
    return pd.DataFrame(_run(df, swing_size, internal_size, eq_size, eq_threshold, atr_length)[1])
