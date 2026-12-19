"""Early accumulation rows of the scan (``candidates.attrs["early"]``, one dict per stock
with a stage, made by pa_scanner.engine.footprints.latest): the full card for
`pa stock SYMBOL`, the footprint lines, and the journal rows. The daily table is in
pa_scanner/tables.py (section 2).

The journal gets every TRIGGER and every NEW WATCH (first day, or the base high moved):
kind "early", setup early_trigger / early_watch; rows outside the rule (stop more than
8% away, or the 20-day-low stop) with rule_ok "false".
"""

from __future__ import annotations

import datetime as dt

import pandas as pd

from pa_scanner.cards import INDENT, LABEL_WIDTH, _pct, _wrapped, short_day, valid_text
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
              "lost money in 2025-26 (less than random entries); WATCH alerts failed (output/footprint_research.md).")


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def rows(candidates: pd.DataFrame) -> list[dict]:
    return list(candidates.attrs.get("early") or [])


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
    bad = []
    if r.get("stop_basis") == "20d low":
        bad.append("no higher swing low or spring low: the stop is under the 20-day low, outside the rule")
    if r.get("wide_sl") or (r.get("skip") and r.get("stop_basis") != "20d low"):
        bad.append(f"stop {r['risk_pct']:.1f}% below the entry, wider than the rule allows")
    if bad:
        out += [_paint(x, YELLOW, color) for x in _wrapped("Watch out", bad)]
    return out


def _ahead(session: dt.date, n: int) -> dt.date:
    from pa_scanner.data.calendar import nse_sessions_ahead
    return nse_sessions_ahead(session, n)


# ---- journal ----------------------------------------------------------------------------------

def journal_rows(candidates: pd.DataFrame, provider: str, session: str) -> list[dict]:
    """Every TRIGGER and every new WATCH card of the session (journal.ENTRY_COLUMNS)."""
    from pa_scanner.journal import _price, bare
    out = []
    for r in rows(candidates):
        if r["stage"] not in SETUPS or r["date"] != session or pd.isna(r.get("stop", float("nan"))):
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
            "data_date": session, "rule_ok": "true" if r.get("rule_ok", not r["skip"]) else "false",
            "curated": "false", "theme_group": "", "list": "", "my_take": "", "my_note": "", "status": "pending",
        })
    return out


def stock_lines(symbol: str, prepared: pd.DataFrame, index_close: pd.Series | None, cfg: dict | None = None,
                tick: float = 0.05) -> list[str]:
    """`pa stock`: every footprint today, ACCUM, the patterns and the stage."""
    from pa_scanner.engine import footprints as fpm
    fp = fpm.compute(prepared, None, index_close, fpm.config(cfg), tick)
    r = fp.iloc[-1]
    on = [LABELS[f] for f in fpm.FOOTPRINTS if bool(r[f])]
    off = [LABELS[f] for f in fpm.FOOTPRINTS if not bool(r[f])]
    pats = [name for key, name in (("pattern_a", "A base accumulation"), ("pattern_b", "B pullback reclaim"))
            if bool(r[key])]
    base = (f"base {int(r['base_length'])} days, {fmt_inr(r['base_low'])} - {fmt_inr(r['base_high'])}"
            if bool(r["base"]) else "no base")
    lead = "  " + "Footprints".ljust(12)
    out = [f"{lead}ACCUM {int(r['accum'])}/10: {', '.join(on) or 'none'}",
           " " * 14 + f"not: {', '.join(off)}",
           " " * 14 + f"{base}; pattern {', '.join(pats) or 'none'}; stage {r['stage'] or 'none'}"]
    return out
