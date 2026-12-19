"""WATCH PLAN: levels for a watch-list stock with no signal today. NOT a setup.

Section 0b of `pa` (a [[lists]] entry with show = "all") shows every stock every day with
levels. A stock with a real signal (SETUP / TRIGGER / WATCH / PULLBACK) shows that signal's
levels, one with a ZONE or EVENT its provisional levels (pa_scanner/provisional.py); every
other stock gets this plan. It is chosen by where the price is: long side only, from the
last completed bar, every price on the tick (entries rounded up, stops down).

PB, pullback buy (a buy LIMIT, filled only if the low comes down to it), when the close is
at or above the 20 EMA. The support is the highest of these below the close:
    bull OB top        the nearest bullish order block (LuxAlgo internal or wugamlo)
                       SL under: the OB bottom
    20 EMA             SL under: 20 EMA - 1 ATR(14)
    discount-zone top  the trailing range bottom + 5% of the range (the SMC discount zone)
                       SL under: the range low
    broken high        the pivot high the last structure break up (swing or internal BOS /
                       CHoCH up) closed above: old resistance, now support
                       SL under: the highest confirmed pivot low (internal or swing) below it
    entry = support + tick; SL = the level under it - tick.
BRK, breakout buy (a buy STOP), when the close is below the 20 EMA (or no support fits):
    entry = max(highest high of the last 5 bars, 20 EMA) + tick;
    SL = lowest low of the last 10 bars - tick.
Targets: T1 = 1R, T2 = 2R; T3 = the nearest of the swing high, the internal high and the
range high (trailing top) above T2, else 3R; then at most [levels] max_t3_r x R ("T3 capped").

Check: pa_scanner/levels.check_levels (order "limit" for PB: the close may be any distance
above the entry, up to max_to_entry_pct). A plan that fails keeps its numbers, with
``invalid`` = the reason (section 0b shows them flagged, e.g. "SL wide 14%"; never in
TODAY'S FOCUS, never journalled). Flags: "plan" first, then "T3 capped", "wide SL".
`pa` shows the prices with a "p"; the journal logs a valid plan as kind "plan", setup
plan_pb / plan_brk (pa_scanner/journal.py), apart from every other statistic.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from pa_scanner import levels as checks
from pa_scanner.provisional import _num, down, near, up
from pa_scanner.terminal import fmt_inr

KIND = "plan"                     # journal kind
PB, BRK = "PB", "BRK"
SETUPS = {PB: "plan_pb", BRK: "plan_brk"}     # journal setup; plan_pb is a buy limit
LIMIT_SETUPS = ("plan_pb",)
NAMES = {PB: "pullback buy, buy LIMIT", BRK: "breakout buy, buy STOP"}
FLAG = "plan"
BRK_HIGH_BARS = 5
BRK_LOW_BARS = 10
DISCOUNT_TOP = 0.05               # the SMC discount zone: the bottom 5% of the trailing range
OB_SOURCES = (("internal_bull_ob_", "LuxAlgo internal"), ("w_bull_ob_", "wugamlo"))


def _p(x: float) -> str:
    return fmt_inr(x, 2)


def _at(x: float, rounded: float) -> str:
    """'702.30' or, off the tick, '702.30 (702.35 on the tick)'."""
    return _p(x) if abs(x - rounded) < 0.005 else f"{_p(x)} ({_p(rounded)} on the tick)"


def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def _last_up_break(F: dict, i: int, dates) -> tuple[float, str]:
    """(the pivot high the last structure break up closed above, e.g. "internal BOS up
    12 Jan"), or (nan, "")."""
    for b in range(i, -1, -1):
        for name in ("swing", "internal"):
            column = F.get(f"{name}_event")
            ev = "" if column is None or len(column) <= b else str(column[b] or "")
            if ev.endswith("_UP"):
                day = pd.Timestamp(dates[b])
                return (_num(F, f"{name}_high_level", b),
                        f"{name} {ev.replace('CHOCH', 'CHoCH').replace('_UP', ' up')} {day.day} {day:%b}")
    return float("nan"), ""


def _supports(prepared: pd.DataFrame, F: dict, i: int, close: float, ema: float, atr: float
              ) -> list[tuple[float, str, float, str]]:
    """Every support below the close: (level, its name, the level under it for the SL, its
    name); a name holds "{}" where the price goes."""
    out = []
    for prefix, source in OB_SOURCES:
        top, bottom = _num(F, prefix + "top", i), _num(F, prefix + "bottom", i)
        if _ok(top) and _ok(bottom) and bottom < top < close:
            out.append((top, f"bull OB top {{}} ({source})", bottom, "OB bottom {}"))
    if _ok(ema) and _ok(atr) and atr > 0 and ema < close:
        out.append((ema, "20 EMA {}", ema - atr, "20 EMA - 1 ATR(14) {}"))
    top, bottom = _num(F, "trailing_top", i), _num(F, "trailing_bottom", i)
    if _ok(top) and _ok(bottom) and top > bottom:
        level = bottom + DISCOUNT_TOP * (top - bottom)
        if level < close:
            out.append((level, "discount-zone top {}", bottom, "range low {}"))
    broken, label = _last_up_break(F, i, prepared.index)
    if _ok(broken) and broken < close:
        lows = [x for x in (_num(F, "internal_low_level", i), _num(F, "swing_low_level", i)) if _ok(x) and x < broken]
        if _ok(bottom) and bottom < broken:
            lows.append(bottom)
        if lows:
            out.append((broken, f"broken high {{}} ({label})", max(lows), "pivot low {}"))
    return out


def _targets(F: dict, i: int, entry: float, sl: float, tick: float) -> tuple[float, float, float, str]:
    risk = entry - sl
    t1, t2 = near(entry + risk, tick), near(entry + 2 * risk, tick)
    found = [(x, name) for x, name in ((_num(F, "swing_high_level", i), "swing high"),
                                       (_num(F, "internal_high_level", i), "internal high"),
                                       (_num(F, "trailing_top", i), "range high")) if _ok(x) and x > t2]
    if found:
        x, name = min(found)
        return t1, t2, near(x, tick), f"{name} {_p(x)}"
    return t1, t2, near(entry + 3 * risk, tick), "3R"


def plan(prepared: pd.DataFrame, F: dict, tick: float = 0.05, cfg: dict | None = None) -> dict | None:
    """The watch plan on the last bar (rules: module docstring), or None without the bars:
    {"kind" PB / BRK, "order" limit / stop, "close", "entry", "sl", "sl_pct", "t1", "t2", "t3",
    "t3_basis", "flags", "how", "invalid" ("" or the check's reason)}."""
    cfg = checks._cfg(cfg)
    i = len(prepared) - 1
    if i + 1 < BRK_LOW_BARS or "ema" not in prepared:
        return None
    high, low = prepared["high"].to_numpy(float), prepared["low"].to_numpy(float)
    close = float(prepared["close"].iat[i])
    ema = float(prepared["ema"].iat[i])
    atr = float(prepared["atr"].iat[i]) if "atr" in prepared else float("nan")
    if not _ok(close) or not _ok(ema) or close <= 0:
        return None
    how = []
    kind = None
    if close >= ema:
        found = []
        for level, name, under, under_name in _supports(prepared, F, i, close, ema, atr):
            entry = round(up(level, tick) + tick, 2)
            sl = round(down(under, tick) - tick, 2)
            if entry < close and sl < entry:
                found.append((level, entry, sl, name, under, under_name))
        if found:
            found.sort(key=lambda x: -x[0])
            level, entry, sl, name, under, under_name = found[0]
            kind = PB
            how += [f"PB ({NAMES[PB]}): close {_p(close)} >= 20 EMA {_p(ema)}; the highest support below the close",
                    f"entry {_p(entry)} = {name.format(_at(level, up(level, tick)))} + tick",
                    f"SL {_p(sl)} = {under_name.format(_at(under, down(under, tick)))} - tick"]
            if len(found) > 1:
                how.append("other supports below: " + ", ".join(x[3].format(_p(x[0])) for x in found[1:]))
        else:
            how.append(f"close {_p(close)} >= 20 EMA {_p(ema)} but no support below the close fits: breakout plan")
    if kind is None:
        kind = BRK
        top = float(np.max(high[i - BRK_HIGH_BARS + 1:i + 1]))
        floor_ = float(np.min(low[i - BRK_LOW_BARS + 1:i + 1]))
        level, name = (top, f"{BRK_HIGH_BARS}-bar high") if top >= ema else (ema, "20 EMA")
        entry = round(up(level, tick) + tick, 2)
        sl = round(down(floor_, tick) - tick, 2)
        if not close >= ema:
            how.append(f"BRK ({NAMES[BRK]}): close {_p(close)} < 20 EMA {_p(ema)}")
        else:
            how.append(f"BRK ({NAMES[BRK]})")
        how += [f"entry {_p(entry)} = {name} {_at(level, up(level, tick))} + tick",
                f"SL {_p(sl)} = {BRK_LOW_BARS}-bar low {_at(floor_, down(floor_, tick))} - tick"]
        if not sl < entry:
            return None
    t1, t2, t3, basis = _targets(F, i, entry, sl, tick)
    t3, capped = checks.cap_t3("BUY", entry, sl, t3, cfg)
    if capped:
        basis = f"{basis}, capped at {cfg['max_t3_r']:g}R"
    how.append(f"T1 {_p(t1)} = 1R, T2 {_p(t2)} = 2R, T3 {_p(t3)} = {basis}")
    order = "limit" if kind == PB else "stop"
    ok, reason = checks.check_levels("BUY", close, entry, sl, t1, t2, t3, cfg, order=order)
    sl_pct = (entry - sl) / entry * 100
    flags = [FLAG] + ([checks.T3_CAPPED] if capped else [])
    if ok and sl_pct > cfg["wide_sl_pct"]:
        flags.append(checks.WIDE_SL)
    return {"kind": kind, "order": order, "close": close, "entry": entry, "sl": sl, "sl_pct": sl_pct,
            "t1": t1, "t2": t2, "t3": t3, "t3_basis": basis, "flags": flags, "how": how,
            "invalid": "" if ok else reason}


def report_lines(p: dict | None) -> list[str]:
    """`pa stock`: the plan and how each level was derived."""
    if not p:
        return []
    bad = (f"  NOT VALID: {checks.fail_flag(p['invalid'], p['entry'], p['sl'], p['close'])} "
           "(shown flagged in 0b, not in focus, not journalled)") if p.get("invalid") else ""
    out = ['Watch plan (not a setup: a level to watch; section 0b of pa, journal kind "plan"):',
           f"  {p['kind']:<6}entry {_p(p['entry'])}p, SL {_p(p['sl'])} ({p['sl_pct']:.1f}%), T1 {_p(p['t1'])}, "
           f"T2 {_p(p['t2'])}, T3 {_p(p['t3'])}, flags: {', '.join(p['flags'])}{bad}"]
    return out + [f"        {line}" for line in p["how"]]
