"""TODAY'S FOCUS: the block at the very top of `pa`, at most [focus] max_rows BUY rows that
are actionable at the next session (config.toml [focus], pa_scanner.config.FOCUS_DEFAULTS).

A row qualifies when it
  - is shown in sections 0-3 (so it passed the level check, pa_scanner/levels.py), with
    levels (not a provisional row whose levels failed), not a WATCH, not a ZONE row;
  - has TO ENT between 0% and [max_to_entry_pct] (1.5%);
  - has SL% <= [max_sl_pct] (5%), no "wide SL" flag and is inside its setup's own rule.
A watch-list row whose stock has the call WAIT in any list never qualifies.
Rank: points = the row's watch list (curated +2, other lists +1, config [[lists]] points)
+ other modules in ALSO (+1 each); then the module score
(setup TOTAL/30, band TREND/20, early ACCUM/10, all as a fraction; provisional lowest);
then the smaller SL%. One row per stock.

    #  STOCK  CLOSE  ENTRY  TO ENT  SL  SL%  T1  T2  T3  WHY
WHY (at most 30 characters): the list's tag ("curated", "video pick"), the row's own first
tag, then the other modules ("setup 18/30", "ACCUM 7", "band", "zone").
"""

from __future__ import annotations

import pandas as pd

from pa_scanner.config import FOCUS_DEFAULTS
from pa_scanner.terminal import BOLD, DIM, RESET

HEADER = ("TODAY'S FOCUS - shortlist to check on the chart, not advice. Buy-stop orders for the next "
          "session; skip if it opens above entry + 1%.")
ODDS = ("Measured: picks made like this did no better than random stocks in 2018-2024 (T1 reached 38% against 37%) and "
        "lost\nabout 0.6% a trade after costs (output/weekly_research.md). T1 is usually only about 3% away.")
NOTHING = "No clean setups today."
WHY_MAX = 30
COLUMNS = ["#", "STOCK", "CLOSE", "ENTRY", "TO ENT", "SL", "SL%", "T1", "T2", "T3", "WHY"]
RIGHT = {"#", "CLOSE", "ENTRY", "TO ENT", "SL", "SL%", "T1", "T2", "T3"}
WHAT_SECTION = {"SETUP": 1, "TRIGGER": 2, "PULLBACK": 3}


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color and text else text


def module_score(score: str, what: str) -> float:
    """SCORE text -> a fraction: "18/30" 0.6, "14/20" 0.7, "T7" 0.7; provisional ("9p", "-") -1."""
    text = str(score or "")
    try:
        if what in ("SETUP", "PULLBACK") and "/" in text:
            a, b = text.split("/")
            return float(a) / float(b)
        if what == "TRIGGER" and text[:1] in ("T", "W"):
            return float(text[1:]) / 10
    except ValueError:
        pass
    return -1.0


def _other_modules(symbol: str, own, groups: dict) -> list[int]:
    return [k for k in sorted(groups) if k != own and symbol in groups[k]]


def _module_tag(k: int, symbol: str, lookup: dict) -> str:
    r = lookup.get((k, symbol))
    if k == 1:
        return f"setup {r['score']}" if r else "setup"
    if k == 2:
        return f"ACCUM {str(r['score'])[1:]}" if r else "early"
    if k == 3:
        return "band"
    return "zone"


def _first_tag(row: dict) -> str:
    reason = row.get("reason") or []
    first = str(reason[0]) if reason else ""
    return first.removeprefix("watch: ").split(", ")[0]


def _why(row: dict, what: str, others: list[int], symbol: str, lookup: dict) -> str:
    from pa_scanner.tables import join_tags
    tag = row.get("list_tag") or ("curated" if row.get("curated") else "")
    tags = [tag] if tag else []
    if what == "TRIGGER":
        tags.append(f"ACCUM {str(row['score'])[1:]}")
    tags.append(_first_tag(row))
    tags += [_module_tag(k, symbol, lookup) for k in others]
    return join_tags(tags, WHY_MAX)


def pick(secs, curated_rows: list[dict], cfg: dict | None = None) -> list[dict]:
    """The focus rows (see the module docstring), best first. ``curated_rows``: the rows of
    every watch list (pa_scanner/tables.py list_views)."""
    from pa_scanner.tables import to_entry
    cfg = {**FOCUS_DEFAULTS, **(cfg or {})}
    groups = getattr(secs, "groups", {})
    lookup = {(k, r["symbol"]): r for k, rows in getattr(secs, "all", {}).items()
              if isinstance(k, int) and k in (1, 2, 3) for r in rows if not r["invalid"]}
    pool: list[tuple[dict, str, object, str]] = []          # (row, WHAT, own section, ALSO symbol)
    for r in curated_rows:
        if r.get("what") in ("SETUP", "TRIGGER", "PULLBACK", "EVENT"):
            pool.append((r, r["what"], WHAT_SECTION.get(r["what"]), r.get("key_symbol", r["symbol"])))
    for key, what in ((1, "SETUP"), (2, "TRIGGER"), (3, "PULLBACK")):
        if key in secs:
            pool += [(r, what, key, r["symbol"]) for r in secs[key][2]]
    found = []
    for r, what, own, symbol in pool:
        entry, close = r.get("entry"), r.get("close")
        if r.get("style") == "watch" or r.get("alert") or pd.isna(entry) or pd.isna(r.get("sl")):
            continue
        if r.get("no_focus"):                              # a WAIT call: never in focus
            continue
        gap = to_entry(entry, close)
        if pd.isna(gap) or not 0 <= gap <= cfg["max_to_entry_pct"]:
            continue
        if pd.isna(r["sl_pct"]) or r["sl_pct"] > cfg["max_sl_pct"] or "wide SL" in r.get("flags", []):
            continue
        if not r.get("rule_ok", True):
            continue
        others = _other_modules(symbol, own, groups)
        points = int(r.get("list_points", 2 if r.get("curated") else 0) or 0) + len(others)
        score = -1.0 if r.get("provisional") else module_score(r.get("score"), what)
        found.append({"symbol": r["symbol"], "close": close, "entry": entry, "to_entry": gap, "sl": r["sl"],
                      "sl_pct": r["sl_pct"], "t1": r["t1"], "t2": r["t2"], "t3": r["t3"],
                      "why": _why(r, what, others, symbol, lookup), "points": points, "score": score,
                      "provisional": bool(r.get("provisional")), "curated": bool(r.get("curated"))})
    found.sort(key=lambda x: (-x["points"], -x["score"], x["sl_pct"], x["symbol"]))
    out, seen = [], set()
    for row in found:
        if row["symbol"] in seen:
            continue
        seen.add(row["symbol"])
        out.append(row)
    return out[:max(0, int(cfg["max_rows"]))]


def lines(rows: list[dict], color: bool = False) -> list[str]:
    """The block: header line, then the table or NOTHING."""
    from pa_scanner.tables import price, target
    out = [_paint(HEADER, BOLD, color)]
    if not rows:
        return out + [NOTHING]
    out += [_paint(x, DIM, color) for x in ODDS.split("\n")]
    body = [[str(n), r["symbol"], price(r["close"]), price(r["entry"]) + ("p" if r["provisional"] else ""),
             f"{r['to_entry']:+.1f}%", price(r["sl"]), f"{r['sl_pct']:.1f}", target(r["t1"]), target(r["t2"]),
             target(r["t3"]), r["why"]] for n, r in enumerate(rows, 1)]
    widths = [max(len(x[k]) for x in [COLUMNS, *body]) for k in range(len(COLUMNS))]

    def line(cells: list[str]) -> str:
        return "  ".join(c.rjust(w) if COLUMNS[k] in RIGHT else c.ljust(w)
                         for k, (c, w) in enumerate(zip(cells, widths))).rstrip()

    out.append(_paint(line(COLUMNS), DIM, color))
    out += [line(x) for x in body]
    return out
