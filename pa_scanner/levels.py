"""One sanity check for every row with levels (sections 0-4 of `pa`, the journal).

``check_levels(side, close, entry, sl, t1, t2, t3)`` -> (ok, reason). For a BUY (a SELL
mirrors every comparison):

    a) sl < entry < t1 < t2 <= t3, all > 0              else "levels out of order"
    b) sl < close: at or below the SL the setup is dead  else "close below SL"
    c) a buy-stop entry >= close; a close already above the entry ("above entry",
       triggered) is kept only within 1R of it           else "ran past entry"
    d) SL% = (entry - sl) / entry <= [max_sl_pct]        else "SL too wide"
       (between [wide_sl_pct] and [max_sl_pct] the row stays, flagged "wide SL")
    e) T3 <= entry + [max_t3_r] x R: a bigger measured move is capped there and
       flagged "T3 capped" (``cap_t3``), never a reject
    f) TO ENT = entry / close - 1 <= [max_to_entry_pct]  else "entry too far"

A buy-LIMIT entry (``order="limit"``: a watch plan's pullback buy, pa_scanner/watch_plan.py)
waits below the close: c) does not apply and f) measures the distance either way.
``fail_flag`` turns a reason into the FLAGS text of a row that keeps its numbers
(section 0b of `pa`): "SL wide 14%", "entry far +12%".

Thresholds: config.toml [levels] (pa_scanner.config.LEVELS_DEFAULTS). ``screen`` applies
e), the "wide SL" flag and the check to a table row (pa_scanner/tables.py).
"""

from __future__ import annotations

import math

from pa_scanner.config import LEVELS_DEFAULTS

OUT_OF_ORDER = "levels out of order"
CLOSE_BELOW_SL = "close below SL"
CLOSE_ABOVE_SL = "close above SL"
RAN_PAST = "ran past entry"
TOO_WIDE = "SL too wide"
TOO_FAR = "entry too far"
NO_LEVELS = "no levels"
T3_CAPPED = "T3 capped"
WIDE_SL = "wide SL"
NO_VALID = "no valid levels"            # FLAGS of a provisional row whose levels failed


def _cfg(cfg: dict | None) -> dict:
    return {**LEVELS_DEFAULTS, **(cfg or {})}


def _bad(x) -> bool:
    try:
        return x is None or math.isnan(float(x))
    except (TypeError, ValueError):
        return True


def _dir(side: str) -> int:
    return -1 if str(side).upper() in ("SELL", "SHORT", "-1") else 1


def check_levels(side: str, close, entry, sl, t1, t2, t3, cfg: dict | None = None,
                 order: str = "stop") -> tuple[bool, str]:
    """(True, "") when the levels pass a)-f) of the module docstring, else (False, reason).
    ``order``: "stop" (every module's buy / sell stop) or "limit" (a watch plan's pullback)."""
    limit = order == "limit"
    cfg = _cfg(cfg)
    if any(_bad(x) for x in (close, entry, sl, t1, t2, t3)):
        return False, NO_LEVELS
    close, entry, sl, t1, t2, t3 = (float(x) for x in (close, entry, sl, t1, t2, t3))
    d = _dir(side)
    if min(close, entry, sl, t1, t2, t3) <= 0:
        return False, OUT_OF_ORDER
    if not ((entry - sl) * d > 0 and (t1 - entry) * d > 0 and (t2 - t1) * d > 0 and (t3 - t2) * d >= 0):
        return False, OUT_OF_ORDER
    if (close - sl) * d <= 0:
        return False, CLOSE_BELOW_SL if d > 0 else CLOSE_ABOVE_SL
    risk = (entry - sl) * d
    if not limit and (close - entry) * d > risk + 1e-9:
        return False, RAN_PAST
    if risk / entry * 100 > cfg["max_sl_pct"] + 1e-9:
        return False, TOO_WIDE
    away = (entry / close - 1) * 100 * d
    if (abs(away) if limit else away) > cfg["max_to_entry_pct"] + 1e-9:
        return False, TOO_FAR
    return True, ""


def fail_flag(reason: str, entry=None, sl=None, close=None) -> str:
    """The FLAGS text for a failed check: "SL wide 14%", "entry far +12%", else the reason."""
    if reason == TOO_WIDE and not _bad(entry) and not _bad(sl):
        return f"SL wide {sl_pct(entry, sl):.0f}%"
    if reason == TOO_FAR and not _bad(entry) and not _bad(close) and float(close):
        return f"entry far {(float(entry) / float(close) - 1) * 100:+.0f}%"
    return reason


def cap_t3(side: str, entry, sl, t3, cfg: dict | None = None) -> tuple[float, bool]:
    """(T3, capped): T3 no further than [max_t3_r] x R from the entry."""
    cfg = _cfg(cfg)
    if any(_bad(x) for x in (entry, sl, t3)):
        return t3, False
    entry, sl, t3 = float(entry), float(sl), float(t3)
    d = _dir(side)
    limit = entry + d * cfg["max_t3_r"] * abs(entry - sl)
    if (t3 - limit) * d > 1e-9:
        return round(round(limit / 0.05) * 0.05, 2), True
    return t3, False


def sl_pct(entry, sl) -> float:
    if _bad(entry) or _bad(sl) or not float(entry):
        return float("nan")
    return abs(float(entry) - float(sl)) / float(entry) * 100


def screen(row: dict, side: str = "BUY", cfg: dict | None = None) -> tuple[bool, str]:
    """Check one table row (keys close, entry, sl, t1, t2, t3, flags) in place: T3 capped
    (flag "T3 capped"), "wide SL" added above [wide_sl_pct], then check_levels. The
    reason is also kept as row["invalid"] ("" when valid)."""
    cfg = _cfg(cfg)
    t3, capped = cap_t3(side, row.get("entry"), row.get("sl"), row.get("t3"), cfg)
    flags = row.setdefault("flags", [])
    if capped:
        row["t3"] = t3
        if T3_CAPPED not in flags:
            flags.append(T3_CAPPED)
    ok, reason = check_levels(side, row.get("close"), row.get("entry"), row.get("sl"), row.get("t1"),
                              row.get("t2"), row.get("t3"), cfg)
    pct = sl_pct(row.get("entry"), row.get("sl"))
    if ok and not math.isnan(pct) and pct > cfg["wide_sl_pct"] and WIDE_SL not in flags:
        flags.append(WIDE_SL)
    row["invalid"] = reason
    return ok, reason


def summary(reasons: list[str]) -> str:
    """'close below SL 17, SL too wide 4, entry too far 2' (most common first)."""
    counts: dict[str, int] = {}
    for r in reasons:
        counts[r] = counts.get(r, 0) + 1
    return ", ".join(f"{r} {n}" for r, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])))
