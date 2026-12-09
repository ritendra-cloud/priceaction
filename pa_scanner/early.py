"""`pa` section "EARLY ACCUMULATION": cards and journal rows from the footprint rows of
the scan (``candidates.attrs["early"]``, one dict per stock with a stage, made by
pa_scanner.engine.footprints.latest).

Order: TRIGGER cards first, then WATCH, each by ACCUM (high first), at most ``top``.
Rows whose stop is too far (or missing) get no card, only a count; BROKE OUT stocks
are listed in one line (late: no order). The journal gets every TRIGGER and every
NEW WATCH (first day, or the base high moved): kind "early", setup early_trigger /
early_watch.
"""

from __future__ import annotations

import datetime as dt
import math
import textwrap

import pandas as pd

from pa_scanner.cards import INDENT, LABEL_WIDTH, TEXT_WIDTH, _pct, _wrapped, short_day, valid_text
from pa_scanner.terminal import BOLD, GREEN, RESET, YELLOW, fmt_inr, stock

KIND = "early"
SETUPS = {"WATCH": "early_watch", "TRIGGER": "early_trigger"}
STAGE_ORDER = {"TRIGGER": 0, "WATCH": 1}
LABELS = {
    "range_contraction": "contraction", "volume_dryup": "volume dry-up", "higher_lows": "higher lows",
    "updown_volume": "up/down volume", "obv_divergence": "OBV divergence", "cmf_positive": "CMF > 0.10",
    "absorption": "absorption", "spring": "spring", "pocket_pivot": "pocket pivot", "rs_leading": "RS leading",
    "band_turn": "band turn", "choch_up": "CHoCH up", "in_discount_ob": "discount OB",
    "tight_near_high": "tight near high",
}
NOT_PROVEN = ("Not proven: TRIGGER entries passed the 2022-2024 test (4 of 9 variants, mostly from 2023) but "
              "lost money in 2025-26 (less than random entries); WATCH alerts failed. output/footprint_research.md")


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def rows(candidates: pd.DataFrame) -> list[dict]:
    return list(candidates.attrs.get("early") or [])


def split(early: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """(card rows sorted TRIGGER then WATCH by ACCUM, broke-out rows, skipped rows)."""
    cards = [r for r in early if r["stage"] in STAGE_ORDER and not r["skip"]]
    cards.sort(key=lambda r: (STAGE_ORDER[r["stage"]], -r["accum"], stock(r["symbol"])))
    broke = sorted((r for r in early if r["stage"] == "BROKE OUT"), key=lambda r: r.get("broke_date", ""),
                   reverse=True)
    skipped = [r for r in early if r["stage"] in STAGE_ORDER and r["skip"]]
    return cards, broke, skipped


def card(n: int, r: dict, session: dt.date, color: bool = True, capital: float | None = None,
         risk_pct: float = 1.0, max_position_pct: float | None = 20, mark: str = "",
         name_width: int = 0) -> list[str]:
    from pa_scanner.scanner import sized
    lead = " " * INDENT
    entry, stop = r["entry"], r["stop"]
    trigger = r["stage"] == "TRIGGER"
    stage = _paint(f"{r['stage']:<7}", GREEN if trigger else YELLOW, color)
    head = (f"{n:>3}. {stock(r['symbol']).ljust(name_width)}  {stage}  {r['pattern_name']}  "
            f"ACCUM {r['accum']}/10" + (f"   {mark}" if mark else ""))
    w = max(len(fmt_inr(entry)), len(fmt_inr(stop)))
    if trigger:
        first = f"{lead}{'Buy above'.ljust(LABEL_WIDTH)}{fmt_inr(entry).rjust(w)}    {valid_text(session, 1)}"
    else:
        what = "base high" if r["pattern"] in ("A", "A+B") else "swing high"
        first = (f"{lead}{'Alert above'.ljust(LABEL_WIDTH)}{fmt_inr(entry).rjust(w)}    ({what} "
                 f"{fmt_inr(r['pivot'])}), not an order yet")
    out = [_paint(head, BOLD, color), first,
           f"{lead}{'Stop loss'.ljust(LABEL_WIDTH)}{fmt_inr(stop).rjust(w)}    {_pct(stop, entry)}   "
           f"below the {r['stop_basis']}",
           f"{lead}{'Targets'.ljust(LABEL_WIDTH)}"
           + "   ".join(f"{t.upper()} {fmt_inr(r[t])} ({_pct(r[t], entry)})" for t in ("t1", "t2", "t3"))
           + f"   T3 = {r['t3_basis']}"]
    if capital:
        qty, capped = sized(capital, entry, stop, risk_pct, max_position_pct)
        cap = f"   (capped at {max_position_pct:g}% of capital)" if capped else ""
        out.append(f"{lead}{'Quantity'.ljust(LABEL_WIDTH)}{fmt_inr(qty, 0)} shares   cost {fmt_inr(qty * entry, 0)}   "
                   f"loss at stop {fmt_inr(qty * (entry - stop), 0)}{cap}")
    out.append(f"{lead}{'Footprints'.ljust(LABEL_WIDTH)}" + ", ".join(LABELS.get(f, f) for f in r["footprints"]))
    out += _wrapped("Why", list(r["why"]), max_lines=3)
    if not trigger:
        until = short_day(_ahead(session, int(r.get("expiry", 10))))
        out.append(f"{lead}{''.ljust(LABEL_WIDTH)}If it closes above {fmt_inr(r['pivot'])} on volume, it has broken "
                   f"out (late); watching until {until}.")
    return out


def _ahead(session: dt.date, n: int) -> dt.date:
    from pa_scanner.data.calendar import nse_sessions_ahead
    return nse_sessions_ahead(session, n)


def section(candidates: pd.DataFrame, daily: dict, session: dt.date, color: bool = False,
            marks: dict | None = None, title: str = "1a. EARLY ACCUMULATION", top: int = 10) -> list[str]:
    from pa_scanner.daily import rule
    early = rows(candidates)
    if "early" not in candidates.attrs:
        return ["", _paint(rule(title), BOLD, color), "Not computed in this run (pa --fresh)."]
    shown, broke, skipped = split(early)
    trig = sum(r["stage"] == "TRIGGER" for r in shown)
    out = ["", _paint(rule(f"{title} ({trig} TRIGGER, {len(shown) - trig} WATCH)"), BOLD, color)]
    marks = marks or {}
    if not shown:
        out.append("None today.")
    width = max((len(stock(r["symbol"])) for r in shown[:top]), default=0)
    for n, r in enumerate(shown[:top], 1):
        out += card(n, r, session, color, daily.get("capital"), daily.get("risk_pct", 1.0),
                    daily.get("max_position_pct"), marks.get(stock(r["symbol"]), ""), width)
    if len(shown) > top:
        rest = shown[top:]
        out += _wrap(f"   {len(rest)} more: " + ", ".join(f"{stock(r['symbol'])} ({r['stage']} {r['accum']})"
                                                         for r in rest[:12]) + (" ..." if len(rest) > 12 else ""))
    if broke:
        out += _wrap("Broke out already (late, no order): " + ", ".join(
            f"{stock(r['symbol'])} {_short(r.get('broke_date'))} {r.get('broke_volx', math.nan):.1f}x vol"
            for r in broke[:10]) + (f" and {len(broke) - 10} more" if len(broke) > 10 else ""))
    if skipped:
        out += _wrap(f"No card for {len(skipped)} (stop too far below the entry, or no swing low to "
                     "put it under): " + ", ".join(stock(r["symbol"]) for r in skipped[:10])
                     + (" ..." if len(skipped) > 10 else ""))
    out += [_paint(x, YELLOW, color) for x in _wrap(NOT_PROVEN)]
    return out


def _wrap(text: str) -> list[str]:
    return textwrap.wrap(text, width=TEXT_WIDTH, subsequent_indent="   ", break_on_hyphens=False) or [text]


def _short(day: str | None) -> str:
    return short_day(dt.date.fromisoformat(day)) if day else "?"


# ---- journal ----------------------------------------------------------------------------------

def journal_rows(candidates: pd.DataFrame, provider: str, session: str) -> list[dict]:
    """Every TRIGGER and every new WATCH card of the session (journal.ENTRY_COLUMNS)."""
    from pa_scanner.journal import _price, bare
    out = []
    for r in rows(candidates):
        if r["stage"] not in SETUPS or r["skip"] or r["date"] != session:
            continue
        if r["stage"] == "WATCH" and not r["new_flag"]:
            continue
        out.append({
            "added_on": session, "kind": KIND, "symbol": bare(r["symbol"]), "setup": SETUPS[r["stage"]],
            "signal_date": session, "side": "BUY", "setups": f"{r['pattern_name']} {r['stage']}",
            "confluence": "1", "close": _price(r["close"]), "entry": _price(r["entry"]), "stop": _price(r["stop"]),
            "t1": _price(r["t1"]), "t2": _price(r["t2"]), "t3": _price(r["t3"]), "t3_basis": r["t3_basis"],
            "expiry": str(int(r.get("expiry", 1))), "qty": "", "risk_pct": f"{r['risk_pct']:.2f}",
            "filters": "", "n_filters": "0", "pa": "", "smc": "", "ob": "", "total": str(r["accum"]),
            "tags": " | ".join([f"pattern {r['pattern']}", *r["footprints"]]), "provider": provider,
            "data_date": session, "my_take": "", "my_note": "", "status": "pending",
        })
    return out
