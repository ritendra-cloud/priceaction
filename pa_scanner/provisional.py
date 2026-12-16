"""PROVISIONAL levels for ZONE and EVENT rows (sections 0 and 4): not validated setups.

A discount zone turning up (ZONE) or a new event on the last bar (EVENT, from
pa_scanner/curated.py events) has no entry or stop of its own. These rules give one, long
side, causal (from the last completed bar), every price on the tick (entries rounded up,
stops down). They are shown with a "p" (ENTRY 1,235p, SCORE 14p), flagged "provisional",
and logged in the journal as kind "provisional", apart from every other statistic.

EVENT (the signal bar is the event's bar; today for every event of section 0):
    tapped bull OB   entry = today's high + tick;            SL = that OB's bottom - tick
    CHoCH / BOS up   entry = the event bar's high + tick (today's if higher);
      internal       SL = the internal pivot low the break started from - tick
      swing          SL = the higher of the most recent INTERNAL swing low and the lowest
                     low of the last 10 bars, of those below the close, - tick (the start
                     of a swing leg can be far away: DATAPATTNS gave SL 2,126 at 58%)
    band green       entry = today's high + tick;
                     SL = min(band bottom, lowest low of the last 5 bars) - tick
    cloud breakout   entry = the breakout bar's high + tick (today's if higher);
                     SL = min(cloud top, the breakout bar's low) - tick
    EQL / low swept  entry = the sweep bar's high + tick;     SL = the sweep bar's low - tick
    Several events: the one with the tightest SL (smallest SL%) among those whose levels
    pass the check below, the others go to REASON.
ZONE:
    entry = highest high of the last 3 bars + tick (wait for the turn);
    SL = max(range bottom (trailing swing low), lowest low of the last 10 bars) - tick,
    the higher (tighter) of the two that is below the entry.
All:
    entry = max(the rule's entry, today's high + tick): an old bar's high (a sweep 5 bars
    ago) is never the entry (MANAKSIA "low swept": entry 55.85 with the close at 65.40).
    T1 = 1R, T2 = 2R; T3 = the nearest beyond T2 of: the equilibrium (ZONE rows below it),
    the bottom of the nearest unmitigated bearish OB above the entry, the last swing high;
    none beyond T2: 3R. SCORE = the PA + SMC + OB rating (pa_scanner/ratings.rate) of the
    stock's last bar for that entry and SL. T3 further than [levels] max_t3_r x R is
    capped there ("T3 capped"). Flags: "provisional" first, then "wide SL" (SL% above
    [levels] wide_sl_pct), "gap>3%" (entry more than 3% above the close).
    Then pa_scanner/levels.check_levels: levels that fail keep their prices for `pa stock`
    but carry "invalid" = the reason; `pa` shows the row with empty levels and FLAGS "no
    valid levels", and the journal does not log it. Nothing else is tried: no invented levels.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from pa_scanner import levels as checks
from pa_scanner import ratings
from pa_scanner.terminal import fmt_inr

KIND = "provisional"             # journal kind
EXPIRY = 5                       # journal: the buy stop works for 5 bars
WIDE_SL_PCT = 8.0
GAP_PCT = 3.0
ZONE_ENTRY_BARS = 3
ZONE_LOW_BARS = 10
SWING_LOW_BARS = 10              # swing CHoCH / BOS up: the 10-bar low is the other SL option
BAND_LOW_BARS = 5
BEAR_OBS = ("swing_bear_ob_", "internal_bear_ob_", "w_bear_ob_")


def up(price: float, tick: float) -> float:
    """``price`` rounded UP to the tick."""
    return round(math.ceil(round(price / tick, 6)) * tick, 2)


def down(price: float, tick: float) -> float:
    """``price`` rounded DOWN to the tick."""
    return round(math.floor(round(price / tick, 6)) * tick, 2)


def near(price: float, tick: float) -> float:
    return round(round(price / tick) * tick, 2)


def _num(F: dict, key: str, i: int) -> float:
    a = F.get(key)
    try:
        x = float(a[i])
    except (TypeError, ValueError, IndexError):
        return float("nan")
    return x


def _p(x: float) -> str:
    return fmt_inr(x, 2)


def targets(F: dict, i: int, entry: float, sl: float, tick: float, eq: float | None = None
            ) -> tuple[float, float, float, str]:
    """(T1, T2, T3, T3 basis): 1R, 2R and the nearest structure level beyond T2, else 3R."""
    risk = entry - sl
    t1, t2 = near(entry + risk, tick), near(entry + 2 * risk, tick)
    levels: list[tuple[float, str]] = []
    if eq is not None and not math.isnan(eq) and entry < eq:
        levels.append((eq, "equilibrium"))
    obs = [_num(F, p + "bottom", i) for p in BEAR_OBS]
    obs = [x for x in obs if not math.isnan(x) and x > entry]
    if obs:
        levels.append((min(obs), "bear OB bottom"))
    swing_high = _num(F, "swing_high_level", i)
    if not math.isnan(swing_high):
        levels.append((swing_high, "swing high"))
    beyond = [(x, name) for x, name in levels if x > t2]
    if beyond:
        x, name = min(beyond)
        return t1, t2, near(x, tick), f"{name} {_p(x)}"
    return t1, t2, near(entry + 3 * risk, tick), "3R"


def _finish(what: str, event: str, entry: float, sl: float, how: list[str], F: dict, close: float,
            tick: float, eq: float | None = None, others: list[str] | None = None,
            cfg: dict | None = None) -> dict:
    """The levels dict: targets, T3 cap, score, flags and check_levels' verdict ("invalid")."""
    cfg = checks._cfg(cfg)
    i = len(F["close"]) - 1
    t1, t2, t3, basis = targets(F, i, entry, sl, tick, eq)
    sl_pct = (entry - sl) / entry * 100
    try:
        score = int(ratings.rate(F, i, 1, entry, sl)["total"])
    except Exception:                       # partial features (tests, very short history)
        score = None
    flags = ["provisional"]
    if sl_pct > cfg["wide_sl_pct"]:
        flags.append("wide SL")
    if (entry / close - 1) * 100 > GAP_PCT:
        flags.append(f"gap>{GAP_PCT:g}%")
    t3_text = basis if basis == "3R" else f"{basis} (nearest beyond T2)"
    capped_t3, capped = checks.cap_t3("BUY", entry, sl, t3, cfg)
    if capped:
        t3_text = f"{cfg['max_t3_r']:g}R, capped (was {_p(t3)}, {t3_text})"
        t3, basis = capped_t3, f"{cfg['max_t3_r']:g}R cap"
        flags.append(checks.T3_CAPPED)
    how = how + [f"T1 {_p(t1)} = 1R, T2 {_p(t2)} = 2R, T3 {_p(t3)} = {t3_text}"]
    ok, reason = checks.check_levels("BUY", close, entry, sl, t1, t2, t3, cfg)
    return dict(what=what, event=event, entry=entry, sl=sl, sl_pct=sl_pct, t1=t1, t2=t2, t3=t3, t3_basis=basis,
                score=score, flags=flags, others=list(others or []), how=how, close=close, invalid=reason)


def _not_below_today(entry: float, h: np.ndarray, how: list[str], tick: float) -> float:
    """max(the rule's entry, today's high + tick); says so in ``how`` when it moved."""
    floor = up(h[-1] + tick, tick)
    if entry < floor:
        how[0] = f"ENTRY {_p(floor)} = today's high {_p(h[-1])} + tick (the rule gave {_p(entry)}, below it)"
        return floor
    return entry


# ---- EVENT --------------------------------------------------------------------------------------

def event_candidate(tag: str, d: dict, prepared: pd.DataFrame, F: dict, band: pd.DataFrame | None,
                    tick: float) -> dict | None:
    """The rule's entry and SL for one event (entry already at least today's high + tick)."""
    """{"event", "entry", "sl", "how"} for one event tag (curated.events details), or None."""
    h, l = prepared["high"].to_numpy(float), prepared["low"].to_numpy(float)
    close = float(prepared["close"].iloc[-1])
    i = len(prepared) - 1
    b = int(d.get("bar", i))
    kind = d.get("kind")
    if kind == "ob":
        bottom = float(d["ob_bottom"])
        entry, sl = up(h[i] + tick, tick), down(bottom - tick, tick)
        how = [f"ENTRY {_p(entry)} = today's high {_p(h[i])} + tick",
               f"SL {_p(sl)} = OB bottom {_p(bottom)} - tick ({d.get('ob_source', 'bull OB')})"]
    elif kind == "structure" and d.get("structure", "internal") == "swing":
        high = max(h[b], h[i])
        word = "today's" if h[i] >= h[b] else "the break bar's"
        options = [(_num(F, "internal_low_level", i), "most recent internal swing low"),
                   (float(l[max(0, i - SWING_LOW_BARS + 1):i + 1].min()), f"{SWING_LOW_BARS}-bar low")]
        options = [(x, text) for x, text in options if not math.isnan(x) and x < close]
        if not options:
            return None
        base, text = max(options)
        entry, sl = up(high + tick, tick), down(base - tick, tick)
        how = [f"ENTRY {_p(entry)} = {word} high {_p(high)} + tick",
               f"SL {_p(sl)} = {text} {_p(base)} - tick (the higher below the close of it and the "
               + ("10-bar low" if text.startswith("most") else "internal swing low") + ")"]
    elif kind == "structure":
        pivot = _num(F, "internal_low_level", b)
        if math.isnan(pivot):
            return None
        high = max(h[b], h[i])
        entry, sl = up(high + tick, tick), down(pivot - tick, tick)
        word = "today's" if h[i] >= h[b] else "the break bar's"
        how = [f"ENTRY {_p(entry)} = {word} high {_p(high)} + tick",
               f"SL {_p(sl)} = internal pivot low {_p(pivot)} the break started from - tick"]
    elif kind == "band":
        if band is None or "band_bottom" not in band:
            return None
        bb = float(band["band_bottom"].to_numpy(float)[i])
        low5 = float(l[max(0, i - BAND_LOW_BARS + 1):i + 1].min())
        base = min(bb, low5) if not math.isnan(bb) else low5
        entry, sl = up(h[i] + tick, tick), down(base - tick, tick)
        which = f"band bottom {_p(bb)}" if base == bb else f"{BAND_LOW_BARS}-bar low {_p(low5)}"
        how = [f"ENTRY {_p(entry)} = today's high {_p(h[i])} + tick", f"SL {_p(sl)} = {which} (the lower) - tick"]
    elif kind == "cloud":
        top = float(d.get("cloud_top", float("nan")))
        high = max(h[b], h[i])
        base = min(top, l[b]) if not math.isnan(top) else l[b]
        entry, sl = up(high + tick, tick), down(base - tick, tick)
        which = f"cloud top {_p(top)}" if base == top else f"breakout bar low {_p(l[b])}"
        how = [f"ENTRY {_p(entry)} = breakout high {_p(high)} + tick", f"SL {_p(sl)} = {which} (the lower) - tick"]
    elif kind == "sweep":
        entry, sl = up(h[b] + tick, tick), down(l[b] - tick, tick)
        when = "today" if b == i else f"{i - b} bar{'s' if i - b != 1 else ''} ago"
        how = [f"ENTRY {_p(entry)} = sweep bar high {_p(h[b])} ({when}) + tick",
               f"SL {_p(sl)} = sweep low {_p(l[b])} - tick"]
    else:
        return None
    entry = _not_below_today(entry, h, how, tick)
    if not (0 < sl < entry):
        return None
    return {"event": tag, "entry": entry, "sl": sl, "how": how}


def event_levels(prepared: pd.DataFrame, F: dict, band: pd.DataFrame | None, happened: dict,
                 tick: float = 0.05, cfg: dict | None = None) -> dict | None:
    """Levels for the last bar's events (``happened`` = curated.events): of the events whose
    levels pass check_levels, the one with the tightest SL; if none passes, the tightest one
    with "invalid" set; None when no event has a rule at all."""
    tags = list(happened.get("events") or [])
    details = happened.get("details") or {}
    found = [c for c in (event_candidate(t, details.get(t, {}), prepared, F, band, tick) for t in tags) if c]
    if not found:
        return None
    close = float(prepared["close"].iloc[-1])
    done = [_finish("EVENT", c["event"], c["entry"], c["sl"], [f"from {c['event']}"] + c["how"], F, close, tick,
                    others=[t for t in tags if t != c["event"]], cfg=cfg) for c in found]
    return min(done, key=lambda lv: (bool(lv["invalid"]), lv["sl_pct"], tags.index(lv["event"])))


# ---- ZONE ---------------------------------------------------------------------------------------

def zone_levels(prepared: pd.DataFrame, F: dict, tick: float = 0.05, cfg: dict | None = None) -> dict | None:
    """Levels for a discount zone turning up (see the module docstring); None if no SL fits."""
    h, l = prepared["high"].to_numpy(float), prepared["low"].to_numpy(float)
    i = len(prepared) - 1
    if i < 1:
        return None
    top, bottom = _num(F, "trailing_top", i), _num(F, "trailing_bottom", i)
    high3 = float(h[max(0, i - ZONE_ENTRY_BARS + 1):i + 1].max())
    low10 = float(l[max(0, i - ZONE_LOW_BARS + 1):i + 1].min())
    entry = max(up(high3 + tick, tick), up(h[i] + tick, tick))
    options = [(low10, f"{ZONE_LOW_BARS}-bar low {_p(low10)}")]
    if not math.isnan(bottom):
        options.append((bottom, f"range bottom {_p(bottom)}"))
    options = sorted(((down(x - tick, tick), text) for x, text in options), reverse=True)   # higher first
    valid = [(sl, text) for sl, text in options if 0 < sl < entry]
    if not valid:
        return None
    sl, text = valid[0]
    other = [t for s, t in options if t != text]
    how = [f"ENTRY {_p(entry)} = {ZONE_ENTRY_BARS}-bar high {_p(high3)} + tick",
           f"SL {_p(sl)} = {text} - tick" + (f" (the higher of it and the {other[0]})" if other else "")]
    eq = (top + bottom) / 2 if not (math.isnan(top) or math.isnan(bottom)) else None
    close = float(prepared["close"].iloc[-1])
    return _finish("ZONE", "discount zone turning up", entry, sl, how, F, close, tick, eq=eq, cfg=cfg)


# ---- flat columns -----------------------------------------------------------------------------

COLUMNS = ("close", "entry", "sl", "sl_pct", "t1", "t2", "t3", "t3_basis", "score", "flags", "how", "event", "others",
           "invalid")


def flat(levels: dict | None, prefix: str = "p_") -> dict:
    """Levels as zone-row columns (p_entry, ..., p_how as one ' | ' string)."""
    out = {}
    for key in COLUMNS:
        value = (levels or {}).get(key)
        if key in ("flags", "how", "others"):
            value = " | ".join(value or [])
        elif value is None and key not in ("t3_basis", "event", "invalid"):
            value = float("nan")
        out[prefix + key] = "" if value is None else value
    return out


def unflat(row, prefix: str = "p_") -> dict | None:
    """Back from flat() columns (None when there are no levels)."""
    entry = row.get(prefix + "entry") if hasattr(row, "get") else None
    if entry is None or (isinstance(entry, float) and np.isnan(entry)):
        return None
    out = {k: row.get(prefix + k) for k in COLUMNS}
    for key in ("flags", "how", "others"):
        out[key] = [x for x in str(out[key] or "").split(" | ") if x]
    score = out.get("score")
    out["score"] = None if score is None or (isinstance(score, float) and np.isnan(score)) else int(score)
    bad = out.get("invalid")
    out["invalid"] = "" if bad is None or (isinstance(bad, float) and np.isnan(bad)) else str(bad)
    return out


def valid(levels: dict | None) -> bool:
    """Levels that passed check_levels (older cached rows without the key count as valid)."""
    return bool(levels) and not levels.get("invalid")


def score_text(levels: dict) -> str:
    return "-" if levels.get("score") is None else f"{levels['score']}p"


def report_lines(zone: dict | None, event: dict | None) -> list[str]:
    """`pa stock`: how each provisional level was derived."""
    out = []
    for name, lv in (("ZONE", zone), ("EVENT", event)):
        if not lv:
            continue
        also = f"; also today: {', '.join(lv['others'])}" if lv.get("others") else ""
        bad = f"  NOT SHOWN in pa: {lv['invalid']}" if lv.get("invalid") else ""
        out.append(f"  {name:<6}entry {_p(lv['entry'])}p, SL {_p(lv['sl'])} ({lv['sl_pct']:.1f}%), "
                   f"score {score_text(lv)}, flags: {', '.join(lv['flags'])}{also}{bad}")
        out += [f"        {line}" for line in lv["how"]]
    if out:
        out.insert(0, "Provisional levels (not a validated setup; tracked as kind \"provisional\" in pa journal):")
    return out
