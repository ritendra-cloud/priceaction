"""Paper journal: every scan signal tracked forward, next to random entries.

    python -m pa_scanner journal update                 # resolve open rows (also run by every scan)
    python -m pa_scanner journal mark RELIANCE take "clean H2 at the EMA"
    python -m pa_scanner journal report

File: output/paper_journal.csv. Rows are appended once per signal, keyed on
symbol + setup + signal_date, and past rows are never rewritten except for
the outcome columns (OUTCOME_COLUMNS) and my_take / my_note. The file is
read and written as text, so every other cell stays exactly as written.

Early accumulation (pa_scanner/early.py): every TRIGGER card and every new WATCH
(first day, or its base high moved) is added as kind "early", setup early_trigger
(buy stop above the day's high, 1 bar) or early_watch (buy stop above the base high,
valid 10 bars); TOTAL holds its ACCUM score. Same outcome rules.

Provisional (pa_scanner/provisional.py): the ZONE rows of section 4 (discount zones turning
up) and the EVENT levels of curated stocks, kind "provisional", setup "zone" or "event"
(SETUPS: the event used), buy stop valid 5 bars, TOTAL = the p-score, TAGS = how each
level was derived. Not validated setups: they stay out of every other statistic and
`pa journal` shows them as their own group.

rule_ok: "false" for rows `pa` shows although they break their setup's own rule
(a band + cloud stop more than 8% away; an early-accumulation stop more than 8%
away or under the 20-day low because there is no swing low). The report keeps
them out of every group but their own, so research results are not mixed.
Older rows have it blank (= true).

curated: "true" for rows of a stock in your curated list (pa_scanner/curated.py), else
"false"; the same rows and dedupe as without the list. Older rows have it blank.
theme_group: the curated stock's theme group (pa_scanner/themes.py, e.g. "Defence &
aerospace"), blank for other stocks and older rows: which themes' signals worked.
list: the other watch lists the stock is in (config [[lists]], pa_scanner/lists.py; the
curated list has its own column), " | " between two, e.g. "Video picks"; blank for other
stocks and older rows. `pa journal` shows one group per list name.

Watch plans (pa_scanner/watch_plan.py): the levels section 0b shows for a stock of a
show = "all" list with no signal, kind "plan", setup plan_pb (pullback: a buy LIMIT, filled
when the low comes down to the entry, at the open if it opens below) or plan_brk (breakout:
a buy stop), logged only when they pass the level check (order "limit" for plan_pb), with
list = the list that showed them. Not setups: `pa journal` shows them as "<list> plans",
apart from every other group and statistic.

Baseline: each scan day also adds 5 random liquid stocks (they passed the
same skip checks as the scan; curated stocks scanned only thanks to their
relaxed filters are left out) with a long "random" signal on the last bar:
buy stop one tick above its high, stop one tick below its low, 1 bar to
trigger, T1/T2 = 1R/2R, T3 = 3R.

Outcome rules (the backtest's, see engine/backtest.py):
  Fill: the stop order works on the ``expiry`` bars after the signal bar (the row's own,
    at most config [journal] expiry_bars = 5); long fills when high >= entry, at the
    open if it gaps above (shorts mirror). Not filled in time -> "expired": 0R, never a
    loss, left out of every average.
  Exit, per part of the position:
    entry bar   : the stop counts if touched; a target only if the bar CLOSED
                  beyond it (a fill already beyond a target exits at the fill);
    later bars  : open beyond the stop -> all out at the open; open beyond a
                  target -> that part out at the open; then stop touched ->
                  out at the stop (the stop wins on a bar that touches both);
                  then targets touched -> out at the target;
    30 bars after the entry bar: whatever is left exits at that bar's close.
  r_t1 / r_t2 / r_t3: the whole position aimed at T1 / T2 / T3.
  r_scaled: 1/3 out at each of T1, T2, T3; after the bar on which T1 is hit
    the stop moves to breakeven (the fill) for the rest (Brooks scaling out).
  r_now: r_scaled once the scaled position is out; until then the same trade with what is
    still open valued at the last close (after costs). Averages use r_now over EVERY filled
    trade: closed trades alone are mostly losers for weeks, because a stop is hit in days
    and T3 takes weeks.
  Price basis: the levels are logged in that day's rupees, but Yahoo later divides the whole
    history for a split, bonus or dividend. ``align`` puts the bars back on the logged basis
    (logged close / stored close of the signal date) before anything is compared. After a
    price break Yahoo does not adjust (a demerger), a trade ends at the last close before it.
  Costs: 0.1% of the fill per round trip, once. r = (exit - fill - costs) / (entry - SL),
    the logged entry and SL: a gap fill above the entry costs R, it does not shrink it.

Audit (``audit``, run once when the file has no "invalid" column; the file before it is
kept as output/paper_journal_before_audit.csv): every row gets invalid = "true" when its
logged levels fail pa_scanner/levels.check_levels (close below SL, SL too wide, ...) or it
repeats an earlier row's stock + module + side + entry (the first one counts, later days
update nothing), with the reason in invalid_why; then every row is resolved again with the
rules above. No row is deleted. From then on such rows are not logged at all.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from pa_scanner.engine.bars import prepare
from pa_scanner.engine.setups import SETUP_NAMES
from pa_scanner.engine.targets import compute_targets
from pa_scanner import PROJECT_ROOT

JOURNAL_FILE = PROJECT_ROOT / "output" / "paper_journal.csv"
BEFORE_AUDIT = "paper_journal_before_audit.csv"        # next to the journal: the file before ``audit``
MAX_HOLD = 30
BASIS_TOLERANCE = 0.0005  # stored vs logged close of the signal date: more = re-adjusted history
BREAK_SESSIONS = 5        # a price break ends a trade once it is this old: Yahoo may still adjust the history
COST_PCT = 0.1
RANDOM_PER_DAY = 5
RANDOM = "random"
PROVISIONAL = "provisional"
PLAN = "plan"
PLANS = "plans"           # module() of a watch plan row: its own "<list> plans" group only
LIMIT_SETUPS = ("plan_pb",)
EARLY = "early"
MIN_CLOSED = 100          # "too early" until this many closed signal trades ...
MIN_DAYS = 90             # ... over at least this many calendar days
EXPIRY_BARS = 5           # config [journal] expiry_bars: no buy stop works longer
BAND_SETUPS = ("band_cloud_pullback_long", "band_cloud_pullback_short")
MODULES = ("brooks setups", "smc_ob", "band+cloud", "early TRIGGER", "early WATCH", "zones", "provisional",
           "random baseline")

ENTRY_COLUMNS = [
    "added_on", "kind", "symbol", "setup", "signal_date", "side", "setups", "confluence",
    "close", "entry", "stop", "t1", "t2", "t3", "t3_basis", "expiry", "qty", "risk_pct",
    "filters", "n_filters", "pa", "smc", "ob", "total", "tags", "provider", "data_date", "rule_ok", "curated",
    "theme_group", "list",
]
RATING_COLUMNS = ["pa", "smc", "ob", "total", "tags"]      # added later: older rows keep blanks
DECISION_COLUMNS = ["my_take", "my_note"]
OUTCOME_COLUMNS = [
    "status", "fill_date", "fill", "exit_date", "r_t1", "r_t2", "r_t3", "r_scaled", "r_now", "updated_at",
]
AUDIT_COLUMNS = ["invalid", "invalid_why"]               # added by ``audit``; never cleared
COLUMNS = ENTRY_COLUMNS + DECISION_COLUMNS + OUTCOME_COLUMNS + AUDIT_COLUMNS
DONE = {"closed", "expired"}


# ---- file --------------------------------------------------------------------------------

def read(path: str | Path = JOURNAL_FILE) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return [{c: row.get(c) or "" for c in COLUMNS} for row in csv.DictReader(handle)]


def _rewrite(rows: list[dict], path: Path) -> None:
    """Write all rows (only outcome / decision cells were changed by the caller)."""
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)


def _header(path: Path) -> list[str]:
    with path.open(newline="", encoding="utf-8") as handle:
        return next(csv.reader(handle), [])


def _append(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # the whole file at once, not an append: an interrupted append leaves half a row, and the
    # next one is glued to it. Existing cells stay as written; columns added since are blank.
    _rewrite([*(read(path) if path.exists() else []), *rows], path)


def key(row: dict) -> tuple[str, str, str]:
    return bare(row["symbol"]), row["setup"], row["signal_date"]


def bare(symbol: str) -> str:
    symbol = str(symbol).upper()
    return symbol[:-3] if symbol.endswith(".NS") else symbol


def module(row: dict) -> str:
    """The `pa journal` group of a row (MODULES)."""
    kind, setup = row.get("kind", ""), str(row.get("setup", ""))
    if kind == RANDOM:
        return "random baseline"
    if kind == PLAN:
        return PLANS
    if kind == PROVISIONAL:
        return "zones" if setup == "zone" else "provisional"
    if kind == EARLY:
        return "early TRIGGER" if setup == "early_trigger" else "early WATCH"
    if setup in BAND_SETUPS:
        return "band+cloud"
    if setup.startswith("smc_ob"):
        return "smc_ob"
    return "brooks setups"


def dup_key(row: dict) -> tuple:
    """Same stock + module + side + entry = the same trade (``audit``, ``record``)."""
    try:
        entry = f"{float(row['entry']):.2f}"
    except (TypeError, ValueError):
        entry = str(row.get("entry", ""))
    return bare(row["symbol"]), module(row), row.get("side", ""), entry


def order_of(row: dict) -> str:
    """"limit" for a watch plan's pullback (plan_pb), else "stop"."""
    return "limit" if str(row.get("setup", "")) in LIMIT_SETUPS else "stop"


def level_problem(row: dict, cfg: dict | None = None) -> str:
    """pa_scanner/levels.check_levels on a row's logged levels: "" or the reason."""
    from pa_scanner.levels import check_levels
    ok, reason = check_levels(row.get("side", "BUY"), _num(row.get("close")), _num(row.get("entry")),
                              _num(row.get("stop")), _num(row.get("t1")), _num(row.get("t2")),
                              _num(row.get("t3")), cfg, order=order_of(row))
    return "" if ok else reason


def _num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def is_invalid(row: dict) -> bool:
    return row.get("invalid") == "true"


def _int(x) -> str:
    return "" if x is None or pd.isna(x) else str(int(x))


def _price(x) -> str:
    return "" if x is None or pd.isna(x) else f"{float(x):.2f}"


def _flag(x) -> str:
    """rule_ok cell: "false" only for an explicit False."""
    return "false" if x is False or (isinstance(x, (bool, np.bool_)) and not x) else "true"


def _r(x) -> str:
    return "" if x is None or pd.isna(x) else f"{float(x):.4f}"


# ---- recording -------------------------------------------------------------------------------

def signal_rows(candidates: pd.DataFrame, provider: str, session: str) -> list[dict]:
    """Journal rows for the enabled candidates of a scan (one per symbol + setup + signal date)."""
    if candidates.empty:
        return []
    candidates = candidates.copy(deep=False)
    candidates.attrs = {}                     # the scan's whole context: pandas would copy it on every row
    live = candidates[~candidates.get("disabled", pd.Series(False, index=candidates.index)).astype(bool)]
    rows = []
    for _, c in live.iterrows():
        same = live[(live.symbol == c.symbol) & (live.side == c.side) & (live.signal_date == c.signal_date)]
        qty = c.get("qty")
        rows.append({
            "added_on": session, "kind": "signal", "symbol": bare(c.symbol), "setup": c.setup,
            "signal_date": str(c.signal_date), "side": c.side,
            "setups": " + ".join(SETUP_NAMES.get(s, s) for s in same.setup), "confluence": str(len(same)),
            "close": _price(c.close), "entry": _price(c.entry_stop), "stop": _price(c.stop_loss),
            "t1": _price(c.t1), "t2": _price(c.t2), "t3": _price(c.t3), "t3_basis": c.t3_basis,
            "expiry": str(int(c.expiry)), "qty": "" if qty is None or pd.isna(qty) else str(int(qty)),
            "risk_pct": f"{float(c.risk_pct):.2f}", "filters": c.get("filters", "") or "",
            "n_filters": str(int(c.get("n_filters", 0) or 0)),
            **{k: _int(c.get(k)) for k in ("pa", "smc", "ob", "total")},
            "tags": "" if pd.isna(c.get("tags", "")) else str(c.get("tags", "")), "provider": provider,
            "data_date": session, "rule_ok": _flag(c.get("rule_ok", True)), "curated": "false", "theme_group": "", "list": "",
            "my_take": "", "my_note": "", "status": "pending",
        })
    return rows


def random_rows(store, eligible: list[str], session: str, provider: str, ctx: pd.DataFrame,
                n: int = RANDOM_PER_DAY, tick: float = 0.05) -> list[dict]:
    """``n`` random stocks from ``eligible`` (seeded by the session date) with a long random signal."""
    from pa_scanner import ratings
    from pa_scanner.scanner import passed_filters, tick_away
    pool = sorted(set(eligible))
    if not pool:
        return []
    rng = np.random.default_rng(int(session.replace("-", "")))
    rows = []
    for symbol in rng.choice(pool, size=min(n, len(pool)), replace=False):
        p = prepare(store.load(symbol))
        b = len(p) - 1
        if str(p.index[b].date()) != session:
            continue
        entry = tick_away(float(p["high"].iat[b]) + tick, 1, tick)
        stop = tick_away(float(p["low"].iat[b]) - tick, -1, tick)
        sig = pd.Series({"bar": b, "direction": 1, "entry": entry, "stop": stop, "setup": RANDOM})
        targets = compute_targets(p, sig, tick)
        F, flags = ratings.stock_features(p, ctx)
        passed = passed_filters(flags, b, 1, RANDOM)
        score = ratings.rate(F, b, 1, entry, stop, fires=False, confluence=0, n_filters=len(passed))
        rows.append({
            "added_on": session, "kind": RANDOM, "symbol": bare(symbol), "setup": RANDOM,
            "signal_date": session, "side": "BUY", "setups": "Random entry", "confluence": "1",
            "close": _price(p["close"].iat[b]), "entry": _price(entry), "stop": _price(stop),
            "t1": _price(targets["t1"]), "t2": _price(targets["t2"]), "t3": _price(targets["t3"]),
            "t3_basis": targets["t3_basis"], "expiry": "1", "qty": "",
            "risk_pct": f"{(entry - stop) / entry * 100:.2f}", "filters": " ".join(passed),
            "n_filters": str(len(passed)), **{k: str(score[k]) for k in ("pa", "smc", "ob", "total")},
            "tags": score["tags"], "provider": provider, "data_date": session, "rule_ok": "true",
            "curated": "false", "theme_group": "", "list": "", "my_take": "", "my_note": "", "status": "pending",
        })
    return rows


def provisional_rows(zone_rows: pd.DataFrame | None, candidates: pd.DataFrame) -> list[dict]:
    """Kind "provisional" rows: every discount zone turning up (section 4) with levels, and
    every curated stock's EVENT levels (candidates.attrs["curated_events"])."""
    from pa_scanner import provisional, zones
    attrs = candidates.attrs
    session, provider = attrs["session"], attrs.get("provider") or ""
    found: list[tuple[str, str, dict]] = []
    if zone_rows is not None and not zone_rows.empty:
        turning, _ = zones.select(zone_rows, "discount")
        for _, z in turning.iterrows():
            levels = provisional.unflat(z)
            if provisional.valid(levels):
                found.append((z["symbol"], "zone", levels))
    for symbol, ev in (attrs.get("curated_events") or {}).items():
        if provisional.valid((ev or {}).get("levels")):
            found.append((symbol, "event", ev["levels"]))
    out = []
    for symbol, setup, lv in found:
        out.append({
            "added_on": session, "kind": PROVISIONAL, "symbol": bare(symbol), "setup": setup,
            "signal_date": session, "side": "BUY",
            "setups": " + ".join([lv["event"], *lv.get("others", [])]), "confluence": "",
            "close": _price(lv["close"]), "entry": _price(lv["entry"]), "stop": _price(lv["sl"]),
            "t1": _price(lv["t1"]), "t2": _price(lv["t2"]), "t3": _price(lv["t3"]), "t3_basis": lv["t3_basis"],
            "expiry": str(provisional.EXPIRY), "qty": "", "risk_pct": f"{lv['sl_pct']:.2f}", "filters": "",
            "n_filters": "0", "pa": "", "smc": "", "ob": "", "total": "" if lv["score"] is None else str(lv["score"]),
            "tags": " | ".join([*lv["flags"], *lv["how"]]), "provider": provider, "data_date": session,
            "rule_ok": "true", "curated": "false", "theme_group": "", "list": "", "my_take": "", "my_note": "",
            "status": "pending",
        })
    return out


def plan_rows(plans: list[dict], candidates: pd.DataFrame) -> list[dict]:
    """Kind "plan" rows from section 0b's watch plans: ``plans`` = [{"symbol", "list", "plan"
    (pa_scanner/watch_plan.plan)}] (pa_scanner/tables.py plan_rows)."""
    from pa_scanner import watch_plan
    attrs = candidates.attrs
    session, provider = attrs["session"], attrs.get("provider") or ""
    out = []
    for x in plans:
        p = x["plan"]
        out.append({
            "added_on": session, "kind": PLAN, "symbol": bare(x["symbol"]), "setup": watch_plan.SETUPS[p["kind"]],
            "signal_date": session, "side": "BUY", "setups": p["kind"], "confluence": "",
            "close": _price(p["close"]), "entry": _price(p["entry"]), "stop": _price(p["sl"]),
            "t1": _price(p["t1"]), "t2": _price(p["t2"]), "t3": _price(p["t3"]), "t3_basis": p["t3_basis"],
            "expiry": "", "qty": "", "risk_pct": f"{p['sl_pct']:.2f}", "filters": "", "n_filters": "0",
            "pa": "", "smc": "", "ob": "", "total": "", "tags": " | ".join([*p["flags"], *p["how"]]),
            "provider": provider, "data_date": session, "rule_ok": "true", "curated": "false", "theme_group": "",
            "list": x["list"], "my_take": "", "my_note": "", "status": "pending",
        })
    return out


def _screen(rows: list[dict], seen: set, trades: set, cfg: dict | None, skipped: dict) -> list[dict]:
    """The rows to log: not already logged (``seen``: symbol + setup + signal date), levels
    passing check_levels (T3 capped first, as `pa` shows it) and not a repeat of a logged
    trade (``trades``: dup_key). Updates ``seen`` / ``trades``; counts what was left out."""
    from pa_scanner.levels import cap_t3
    out = []
    for r in rows:
        if key(r) in seen:
            continue
        t3, capped = cap_t3(r["side"], _num(r["entry"]), _num(r["stop"]), _num(r["t3"]), cfg)
        if capped:
            r["t3"], r["t3_basis"] = _price(t3), f"{r['t3_basis']}, capped"
        problem = level_problem(r, cfg)
        if problem:
            skipped[problem] = skipped.get(problem, 0) + 1
            continue
        if dup_key(r) in trades:
            skipped["duplicate"] = skipped.get("duplicate", 0) + 1
            continue
        seen.add(key(r))
        trades.add(dup_key(r))
        r["invalid"], r["invalid_why"] = "false", ""
        out.append(r)
    return out


def record(candidates: pd.DataFrame, store, path: str | Path = JOURNAL_FILE,
           ctx: pd.DataFrame | None = None, provisional: list[dict] | None = None,
           levels_cfg: dict | None = None, plans: list[dict] | None = None) -> dict:
    """Append the scan's new signals, (once per day) the random baseline, the
    ``provisional`` rows (provisional_rows) and the watch ``plans`` (plan_rows; their
    "list" is the list that showed them). Rows whose levels fail the check (config
    [levels], pa_scanner/levels.py) or that repeat a logged trade are not logged.
    Returns counts ("skipped": {reason: n})."""
    path = Path(path)
    attrs = candidates.attrs
    session, provider = attrs["session"], attrs.get("provider") or ""
    existing = read(path)
    seen = {key(r) for r in existing}
    trades = {dup_key(r) for r in existing if not is_invalid(r)}
    skipped: dict[str, int] = {}
    from pa_scanner.early import journal_rows
    new = _screen(signal_rows(candidates, provider, session), seen, trades, levels_cfg, skipped)
    early_new = _screen(journal_rows(candidates, provider, session), seen, trades, levels_cfg, skipped)
    have_random = any(r["kind"] == RANDOM and r["signal_date"] == session for r in existing)
    baseline = []
    if not have_random:
        from pa_scanner.scanner import index_context
        ctx = index_context(store) if ctx is None else ctx
        liquid = [s for s in attrs.get("eligible", []) if s not in set(attrs.get("relaxed_only") or [])]
        baseline = _screen(random_rows(store, liquid, session, provider, ctx), seen, trades, levels_cfg, skipped)
    prov = _screen(list(provisional or []), seen, trades, levels_cfg, skipped)
    planned = _screen(list(plans or []), seen, trades, levels_cfg, skipped)
    mine = {bare(e["symbol"]): e.get("theme_group", "")
            for e in (attrs.get("curated") or {}).get("entries") or [] if e.get("symbol")}
    member: dict[str, list[str]] = {}
    themes: dict[str, str] = {}
    for info in attrs.get("lists") or []:
        for e in info.get("entries") or []:
            if not e.get("symbol"):
                continue
            themes.setdefault(bare(e["symbol"]), e.get("theme_group", "") or "")
            if not info.get("curated") and info.get("name") not in member.get(bare(e["symbol"]), []):
                member.setdefault(bare(e["symbol"]), []).append(info["name"])
    for r in new + early_new + baseline + prov:
        name = bare(r["symbol"])
        r["curated"] = "true" if name in mine else "false"
        r["theme_group"] = mine.get(name, "") or themes.get(name, "")
        r["list"] = " | ".join(member.get(name, []))
    for r in planned:
        name = bare(r["symbol"])
        r["curated"] = "true" if name in mine else "false"
        r["theme_group"] = mine.get(name, "") or themes.get(name, "")
    if new or early_new or baseline or prov or planned:
        _append(new + early_new + baseline + prov + planned, path)
    return {"signals": len(new), "early": len(early_new), "random": len(baseline), "provisional": len(prov),
            "plans": len(planned),
            "duplicates": len(signal_rows(candidates, provider, session)) - len(new), "skipped": skipped}


# ---- outcomes ----------------------------------------------------------------------------------

def walk(direction: int, fill: float, stop: float, targets: list[float], o, h, l, c, entry_bar: int,
         max_hold: int = MAX_HOLD, breakeven: bool = False, mark: bool = False) -> tuple[list[float], int] | None:
    """Exit price of each equal part (one per target) and the bar the last part left,
    or None while the trade is still open at the end of the data (rules: module docstring).
    ``mark``: a trade still open is valued at the last close instead of None."""
    d = 1 if direction > 0 else -1
    exits: list[float | None] = [None] * len(targets)
    current = stop
    last = entry_bar + max_hold

    def beyond(price, level):           # at or past ``level`` in the trade's favour
        return (price - level) * d >= 0

    def hits_stop(price):
        return (current - price) * d >= 0

    for j in range(entry_bar, min(last, len(o) - 1) + 1):
        worst, best = (l[j], h[j]) if d > 0 else (h[j], l[j])
        hit = False
        open_parts = [k for k, e in enumerate(exits) if e is None]
        if j == entry_bar:
            for k in open_parts:
                if beyond(fill, targets[k]):
                    exits[k], hit = fill, True
            open_parts = [k for k in open_parts if exits[k] is None]
            if hits_stop(worst):
                for k in open_parts:
                    exits[k] = current
            else:
                for k in open_parts:
                    if beyond(c[j], targets[k]):
                        exits[k], hit = targets[k], True
        elif hits_stop(o[j]):
            for k in open_parts:
                exits[k] = o[j]
        else:
            for k in open_parts:
                if beyond(o[j], targets[k]):
                    exits[k], hit = o[j], True
            open_parts = [k for k in open_parts if exits[k] is None]
            if hits_stop(worst):
                for k in open_parts:
                    exits[k] = current
            else:
                for k in open_parts:
                    if beyond(best, targets[k]):
                        exits[k], hit = targets[k], True
        if all(e is not None for e in exits):
            return [float(e) for e in exits], j
        if j == last:
            return [float(e if e is not None else c[j]) for e in exits], j
        if hit and breakeven:
            current = fill
    if mark and len(c) > entry_bar:
        return [float(e if e is not None else c[-1]) for e in exits], len(c) - 1
    return None


def r_multiple(direction: int, fill: float, stop: float, exits: list[float], cost_pct: float = COST_PCT,
               entry: float | None = None) -> float:
    """(average exit - fill - costs) / initial risk. The risk is the logged entry - SL
    (``entry``; the fill if not given): a gap fill above the entry makes a stop-out worse
    than -1R instead of hiding the slippage in a bigger denominator. Costs once."""
    d = 1 if direction > 0 else -1
    risk = ((fill if entry is None else entry) - stop) * d
    gross = float(np.mean([(e - fill) * d for e in exits]))
    return (gross - cost_pct / 100 * fill) / risk


def align(row: dict, df: pd.DataFrame) -> pd.DataFrame:
    """``df`` in the rupees of the day the row was logged. Yahoo divides the stored history for
    every later split, bonus and dividend, so levels logged before one no longer match it."""
    # the logged close is that of the scan's last bar, which can be later than the signal bar
    logged, day = _num(row.get("close")), pd.Timestamp(row.get("data_date") or row["signal_date"])
    if not logged > 0 or day not in df.index:
        return df
    stored = float(df.at[day, "close"])
    if not stored > 0:
        return df
    # a rounded logged close (2 decimals) differs by up to half a paisa: that is no re-adjustment
    if abs(logged - stored) <= max(BASIS_TOLERANCE * stored, 0.0051):
        return df
    out = df.copy()
    out[["open", "high", "low", "close"]] *= logged / stored
    return out


def bars_for(row: dict, store, df: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """(bars to score the row on, ended). ``store.load`` starts at the latest price break; a
    row from before that break is scored on the bars up to it, and ends there once the break is
    BREAK_SESSIONS old (a split that Yahoo adjusts a few days late is no break at all)."""
    cut = df.attrs.get("price_break")
    if not cut or row["signal_date"] >= cut:
        return df, False
    full = store.load(row["symbol"], full=True)
    return full[full.index < pd.Timestamp(cut)], len(df) >= BREAK_SESSIONS


def resolve(row: dict, df: pd.DataFrame, max_hold: int = MAX_HOLD, cost_pct: float = COST_PCT,
            expiry_bars: int = EXPIRY_BARS, ended: bool = False) -> dict:
    """Outcome cells for one journal row from the stock's daily bars ``df``. The stop order
    works for the row's own expiry, at most ``expiry_bars`` (blank: ``expiry_bars``).
    ``ended``: no bars will follow (``bars_for``): an order still waiting expires and an
    open trade is closed at the last close."""
    df = align(row, df)
    d = 1 if row["side"] == "BUY" else -1
    entry, stop = float(row["entry"]), float(row["stop"])
    t1, t2, t3 = float(row["t1"]), float(row["t2"]), float(row["t3"])
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    dates = df.index
    signal = pd.Timestamp(row["signal_date"])
    b = int(dates.searchsorted(signal, side="right")) - 1        # the signal bar (or the last before it)
    expiry = min(int(row["expiry"] or expiry_bars), int(expiry_bars))
    limit = order_of(row) == "limit"            # a buy limit waits below: the low must come down to it
    out = {"status": "pending"}
    fill_bar = None
    for j in range(b + 1, min(b + expiry, len(df) - 1) + 1):
        if (l[j] <= entry if d > 0 else h[j] >= entry) if limit else (h[j] >= entry if d > 0 else l[j] <= entry):
            fill_bar = j
            break
    if fill_bar is None:
        if ended or len(df) - 1 >= b + expiry:
            out["status"] = "expired"
        return out
    if limit:
        fill = min(o[fill_bar], entry) if d > 0 else max(o[fill_bar], entry)
    else:
        fill = max(o[fill_bar], entry) if d > 0 else min(o[fill_bar], entry)
    out.update(status="open", fill_date=str(dates[fill_bar].date()), fill=_price(fill))
    runs = {
        "r_t1": walk(d, fill, stop, [t1], o, h, l, c, fill_bar, max_hold, mark=ended),
        "r_t2": walk(d, fill, stop, [t2], o, h, l, c, fill_bar, max_hold, mark=ended),
        "r_t3": walk(d, fill, stop, [t3], o, h, l, c, fill_bar, max_hold, mark=ended),
        "r_scaled": walk(d, fill, stop, [t1, t2, t3], o, h, l, c, fill_bar, max_hold, breakeven=True, mark=ended),
    }
    marked = walk(d, fill, stop, [t1, t2, t3], o, h, l, c, fill_bar, max_hold, breakeven=True, mark=True)
    out["r_now"] = _r(r_multiple(d, fill, stop, marked[0], cost_pct, entry=entry))
    for name, result in runs.items():
        if result is not None:
            out[name] = _r(r_multiple(d, fill, stop, result[0], cost_pct, entry=entry))
    if all(result is not None for result in runs.values()):
        out["status"] = "closed"
        out["exit_date"] = str(dates[max(result[1] for result in runs.values())].date())
    return out


def mark_invalid(rows: list[dict], cfg: dict | None = None) -> dict:
    """invalid / invalid_why on every row, in file order: the logged levels fail
    check_levels, or the row repeats an earlier valid row's dup_key. Returns counts."""
    first: dict[tuple, dict] = {}
    counts: dict[str, int] = {}
    for row in rows:
        problem = level_problem(row, cfg)
        if not problem:
            k = dup_key(row)
            if k in first:
                problem = f"duplicate of {first[k]['added_on']} {first[k]['setup']}"
            else:
                first[k] = row
        row["invalid"], row["invalid_why"] = ("true", problem) if problem else ("false", "")
        label = "duplicate" if problem.startswith("duplicate") else problem
        if problem:
            counts[label] = counts.get(label, 0) + 1
    return counts


def needs_audit(path: str | Path = JOURNAL_FILE) -> bool:
    path = Path(path)
    return path.exists() and "invalid" not in _header(path)


def audit(store, path: str | Path = JOURNAL_FILE, levels_cfg: dict | None = None,
          expiry_bars: int = EXPIRY_BARS, now: dt.datetime | None = None) -> dict:
    """Once: keep the file as it was (BEFORE_AUDIT), mark invalid rows (mark_invalid) and
    resolve EVERY row again (closed and expired ones too) with the current rules.
    Returns the invalid counts."""
    path = Path(path)
    before = path.with_name(BEFORE_AUDIT)
    if not before.exists():
        shutil.copy2(path, before)
    rows = read(path)
    counts = mark_invalid(rows, levels_cfg)
    _rewrite(rows, path)
    update(store, path, now=now, expiry_bars=expiry_bars, force=True)
    return counts


def update(store, path: str | Path = JOURNAL_FILE, now: dt.datetime | None = None,
           expiry_bars: int = EXPIRY_BARS, levels_cfg: dict | None = None, force: bool = False) -> dict:
    """Resolve every row that is not closed or expired (``force``: every row; a stock whose
    bars cannot be loaded keeps its cells). A file without the "invalid" column is audited
    first (``audit``). Returns counts by status."""
    path = Path(path)
    if needs_audit(path):
        audit(store, path, levels_cfg, expiry_bars, now)
    rows = read(path)
    if not rows:
        return {}
    stamp = (now or dt.datetime.now()).strftime("%Y-%m-%d %H:%M")
    if _resolve_all(rows, store, stamp, expiry_bars, force):
        _rewrite(rows, path)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"] or "pending"] = counts.get(row["status"] or "pending", 0) + 1
    return counts


def _resolve_all(rows: list[dict], store, stamp: str, expiry_bars: int = EXPIRY_BARS, force: bool = False) -> bool:
    """Resolve the rows in place from the stored bars; True if any outcome cell changed."""
    frames: dict[str, pd.DataFrame | None] = {}
    changed = False
    for row in rows:
        if row["status"] in DONE and not force:
            continue
        symbol = row["symbol"]
        if symbol not in frames:
            try:
                frames[symbol] = store.load(symbol)
            except Exception:
                frames[symbol] = None
        df = frames[symbol]
        if df is None or df.empty:
            continue
        bars, ended = bars_for(row, store, df)
        result = resolve(row, bars, expiry_bars=expiry_bars, ended=ended)
        new = {c: result.get(c, "") for c in OUTCOME_COLUMNS if c != "updated_at"}
        if any(row[c] != new[c] for c in new):
            row.update(new, updated_at=stamp)
            changed = True
    return changed


# ---- decisions ---------------------------------------------------------------------------------

def mark(symbol: str, take: str, note: str = "", day: str | None = None,
         path: str | Path = JOURNAL_FILE) -> int:
    """Set my_take (take / skip) and my_note on the signal rows of ``symbol`` added on ``day``
    (default: the latest completed session). Returns the number of rows marked."""
    from pa_scanner.data.calendar import latest_completed_session
    if take not in ("take", "skip"):
        raise ValueError("decision must be take or skip")
    path = Path(path)
    day = day or latest_completed_session().isoformat()
    rows = read(path)
    name = bare(symbol)
    mine = [r for r in rows if r["kind"] in ("signal", EARLY) and r["symbol"] == name]
    hits = [r for r in mine if r["added_on"] == day]
    if not hits:
        last = max((r["added_on"] for r in mine), default=None)
        hint = f"; its latest rows were added on {last} (use --date {last})" if last else ""
        raise ValueError(f"No journal signal for {name} added on {day}{hint}")
    for r in hits:
        r["my_take"], r["my_note"] = take, note
    _rewrite(rows, path)
    return len(hits)


# ---- report ------------------------------------------------------------------------------------

def too_early(closed: int, days: list[str]) -> bool:
    """Not enough to judge anything: under MIN_CLOSED closed trades or MIN_DAYS calendar days."""
    days = sorted(days)
    span = (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days if days else 0
    return closed < MIN_CLOSED or span < MIN_DAYS


def frame(path: str | Path = JOURNAL_FILE, store=None, expiry_bars: int = EXPIRY_BARS) -> pd.DataFrame:
    """The journal as a table. With ``store`` the open rows are valued again on its bars (in
    memory only: the file is not written), so that every number is as of the same day."""
    rows = read(path)
    if store is not None:
        _resolve_all(rows, store, "", expiry_bars)
    df = pd.DataFrame(rows, columns=COLUMNS)
    for col in ("r_t1", "r_t2", "r_t3", "r_scaled", "r_now", "pa", "smc", "ob", "total"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["r_now"] = df["r_now"].fillna(df["r_scaled"])         # rows closed before the column existed
    df["n_filters"] = pd.to_numeric(df["n_filters"], errors="coerce").fillna(0).astype(int)
    df["ok"] = df["rule_ok"] != "false"
    return df


def day_t(closed: pd.DataFrame, column: str = "r_scaled") -> float:
    """t-statistic of the per-signal-day average (trades on one day are not independent)."""
    days = closed.groupby("signal_date")[column].mean()
    if len(days) < 2 or days.std(ddof=1) == 0:
        return float("nan")
    return float(days.mean() / (days.std(ddof=1) / np.sqrt(len(days))))


def filled(rows: pd.DataFrame) -> pd.DataFrame:
    """The trades that count: filled ones, closed or still open (r_now)."""
    return rows[rows["r_now"].notna()]


def group_stats(rows: pd.DataFrame) -> dict:
    """Over every FILLED trade, the open ones at the last close: closed trades alone are
    mostly the losers (module docstring, r_now)."""
    x = filled(rows)
    n = len(x)
    return {"trades": n, "open": int((x.status == "open").sum()),
            "win": (x.r_now > 0).mean() if n else np.nan,
            "avg_r": x.r_now.mean() if n else np.nan,
            "t_daily": day_t(x, "r_now") if n else np.nan}


def summary_line(path: str | Path = JOURNAL_FILE) -> str | None:
    """'Journal: 23 days, 412 signals, 196 filled (100 still open), avg R +0.04 (random -0.02)'
    (avg R = r_now of every filled trade)."""
    df = frame(path)
    if df.empty:
        return None
    df = df[df.invalid != "true"]
    sig, rnd = df[(df.kind == "signal") & df.ok], df[df.kind == RANDOM]
    mine, chance = filled(sig), filled(rnd)

    def avg(x):
        return f"{x.r_now.mean():+.2f}" if len(x) else "-"
    return (f"Journal: {df.added_on.nunique()} days, {len(sig):,} signals, {len(mine):,} filled "
            f"({(mine.status == 'open').sum():,} still open), avg R {avg(mine)} (random {avg(chance)})")


def closed_r(rows: pd.DataFrame, old: bool = False) -> pd.Series:
    """R of the closed trades: r_scaled where it is resolved (the whole scaled position is out),
    ``old``: only rows with status "closed" (every run done, the rule before the audit)."""
    if old:
        return rows.loc[rows.status == "closed", "r_scaled"].dropna()
    return rows["r_scaled"].dropna()


def module_rows(df: pd.DataFrame, watch: tuple[str, ...] | list[str] = (),
                plans: tuple[str, ...] | list[str] = ()) -> list[tuple[str, pd.DataFrame]]:
    """(GROUP, rows) in the order of the `pa journal` table. ``watch``: the configured watch
    lists other than the curated one, each a group even before it has a row; ``plans``: the
    show = "all" lists, each with a "<list> plans" group (watch plans, kept out of every
    other group)."""
    mod = df.apply(lambda r: module(r.to_dict()), axis=1) if len(df) else pd.Series(dtype=str)
    counted = (mod != "random baseline") & (mod != PLANS)
    out = [(name, df[mod == name]) for name in MODULES if name != "random baseline"]
    out.append(("curated", df[(df.curated == "true") & counted]))
    cells = df["list"].fillna("") if "list" in df else pd.Series("", index=df.index)

    def inside(name):
        return cells.map(lambda c: name in [x.strip() for x in str(c).split("|")]).astype(bool)
    names = list(dict.fromkeys([*watch, *(n.strip() for cell in cells[counted] for n in str(cell).split("|")
                                          if n.strip())]))
    for name in names:                                      # one group per watch list
        out.append((name, df[inside(name) & counted]))
    planned = list(dict.fromkeys([*plans, *(n.strip() for cell in cells[mod == PLANS] for n in str(cell).split("|")
                                            if n.strip())]))
    for name in planned:                                    # watch plans: their own group only
        out.append((f"{name} plans", df[inside(name) & (mod == PLANS)]))
    out.append(("random baseline", df[mod == "random baseline"]))
    out.append(("all but random", df[counted]))
    return out


def module_table(df: pd.DataFrame, old: bool = False, watch: tuple[str, ...] | list[str] = (),
                 plans: tuple[str, ...] | list[str] = ()) -> list[str]:
    """GROUP | LOGGED | FILLED | CLOSED | WIN% | AVG R | PF (R = r_scaled, see closed_r)."""
    table = [["GROUP", "LOGGED", "FILLED", "CLOSED", "WIN%", "AVG R", "PF"]]
    for name, g in module_rows(df, watch, plans):
        r = closed_r(g, old)
        wins, losses = r[r > 0].sum(), -r[r < 0].sum()
        pf = "-" if not len(r) else f"{wins / losses:.2f}" if losses > 0 else "inf"
        table.append([name, f"{len(g):,}", f"{(g.fill_date != '').sum():,}", f"{len(r):,}",
                      _pct((r > 0).mean()) if len(r) else "-", _signed(r.mean()) if len(r) else "-", pf])
    widths = [max(len(x[i]) for x in table) for i in range(len(table[0]))]
    out = []
    for n, x in enumerate(table):
        out.append("  ".join(c.ljust(widths[i]) if i == 0 else c.rjust(widths[i]) for i, c in enumerate(x)).rstrip())
        if n == 0:
            out.append("  ".join("-" * w for w in widths))
    return out


def report(path: str | Path = JOURNAL_FILE, watch: tuple[str, ...] | list[str] = (),
           plans: tuple[str, ...] | list[str] = (), scorecard=None,
           store=None, expiry_bars: int = EXPIRY_BARS) -> str:
    """The `pa journal` text. ``scorecard``: function(valid rows) -> its first block
    (pa_scanner/scorecard.py), left out if None. ``watch``: the watch lists other than the curated one (a group
    each); ``plans``: the show = "all" lists (a "<list> plans" group each). ``store``: see ``frame``."""
    path = Path(path)
    df = frame(path, store, expiry_bars)
    if df.empty:
        return f"Paper journal: no rows yet ({path}). Every scan adds its signals."
    bad = df[df.invalid == "true"]
    valid = df[df.invalid != "true"]
    from pa_scanner.levels import summary
    why = summary(list(bad.invalid_why.str.replace(r"^duplicate.*", "duplicate", regex=True)))
    head = [f"PAPER JOURNAL  ({path})",
            f"{len(df):,} rows logged, {len(bad):,} invalid (kept, not counted: {why or 'none'})", ""]
    if scorecard is not None:
        head += [scorecard(valid), ""]
    head += ["CLOSED TRADES ONLY (valid rows; CLOSED = scaled position fully out). Leans far too negative while "
             "trades are open:", "stops are hit in days, T3 takes weeks. Do not judge a setup by this table."]
    head += module_table(valid, watch=watch, plans=plans)
    nonrandom = valid[valid.kind != RANDOM]
    still = nonrandom[(nonrandom.status == "open") & nonrandom.r_scaled.isna()]
    past_t1 = int((still.r_t1 > 0).sum())
    head.append(f"Still running: {len(still):,} filled trades not closed yet, {past_t1:,} of them already past "
                "T1.")
    head += ["", "DETAIL (valid rows)"]
    return "\n".join(head + _detail(valid, path).split("\n")[1:])


def _detail(df: pd.DataFrame, path: Path) -> str:
    sig = df[(df.kind == "signal") & df.ok]
    rnd = df[df.kind == RANDOM]
    early = df[(df.kind == EARLY) & df.ok]
    prov = df[df.kind == PROVISIONAL]
    planned = df[df.kind == PLAN]
    broken = df[~df.ok & (df.kind != PROVISIONAL) & (df.kind != PLAN)]
    days = sorted(df.added_on.unique())
    span = (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days
    decided = sig[sig.status != "pending"]
    triggered = decided[decided.status.isin(["open", "closed"])]
    closed = sig[sig.status == "closed"]
    out = [
        f"PAPER JOURNAL  ({path})",
        f"Days tracked  : {len(days)} ({days[0]} to {days[-1]})",
        f"Signals       : {len(sig):,}  (+ {len(rnd):,} random baseline entries, {len(early):,} early accumulation, "
        f"{len(broken):,} outside the rules, {len(prov):,} provisional levels kept apart"
        + (f", {len(planned):,} watch plans kept apart)" if len(planned) else ")"),
        f"Triggered     : " + (f"{len(triggered) / len(decided):.0%} of {len(decided):,} with a decided entry "
                               f"({(decided.status == 'expired').sum():,} expired, "
                               f"{(sig.status == 'pending').sum():,} still waiting)" if len(decided) else "none decided yet"),
        f"Closed        : {len(closed):,} signal trades, {(sig.status == 'open').sum():,} still open",
    ]
    if too_early(len(closed), days):
        out.append(f"Too early: need ~{MIN_CLOSED} closed trades and ~3 months "
                   f"(have {len(closed):,} closed over {span} days)")
    groups: list[tuple[str, pd.DataFrame]] = [
        ("all signals", sig), ("my take", sig[sig.my_take == "take"]),
        ("my skip", sig[sig.my_take == "skip"]), ("random baseline", rnd), ("", None),
        ("early: TRIGGER", early[early.setup == "early_trigger"]),
        ("early: WATCH (alert)", early[early.setup == "early_watch"]),
        ("early: ACCUM >= 6", early[early.total >= 6]),
        ("outside the rules (wide SL, 20d low)", broken), ("", None),
        ("provisional: ZONE (not validated)", prov[prov.setup == "zone"]),
        ("provisional: EVENT (not validated)", prov[prov.setup == "event"]),
        ("provisional: score >= 15", prov[prov.total >= 15]), ("", None),
    ]
    groups += [(f"setup: {SETUP_NAMES.get(s, s)}", g) for s, g in sig.groupby("setup")]
    groups.append(("", None))
    groups += [(f"filters passed: {k}", g) for k, g in sig.groupby("n_filters")]
    groups.append(("", None))
    from pa_scanner.ratings import BUCKETS
    for label, frame_ in (("TOTAL", sig), ("random, TOTAL", rnd)):
        groups += [(f"{label} {name}", frame_[frame_.total.between(lo, hi)]) for lo, hi, name in BUCKETS]
    if sig.total.isna().any():
        groups.append(("not rated (older rows)", sig[sig.total.isna()]))
    groups.append(("", None))
    for score in ("pa", "smc", "ob"):
        groups += [(f"{score.upper()} {lo}-{hi}", sig[sig[score].between(lo, hi)])
                   for lo, hi in ((0, 3), (4, 6), (7, 10))]
    table = [["GROUP", "FILLED", "OPEN", "IN PROFIT", "AVG R NOW", "T (DAILY)"]]
    for name, g in groups:
        if g is None:
            table.append([""] * 6)
            continue
        s = group_stats(g)
        table.append([name, f"{s['trades']:,}", f"{s['open']:,}", _pct(s["win"]), _signed(s["avg_r"]),
                      _signed(s["t_daily"], 1)])
    widths = [max(len(r[i]) for r in table) for i in range(6)]
    out.append("")
    for n, r in enumerate(table):
        out.append("  ".join(cell.ljust(widths[i]) if i == 0 else cell.rjust(widths[i])
                             for i, cell in enumerate(r)).rstrip())
        if n == 0:
            out.append("  ".join("-" * w for w in widths))
    out += ["", "AVG R NOW: every filled trade after 0.1% costs, 1/3 out at T1, T2, T3, stop to breakeven after "
                "T1; what is still open at the last close.",
            "T (DAILY): t-stat of its per-day averages. It includes the market's own move: the SCORECARD above "
            "takes that out."]
    return "\n".join(out)


def _pct(x) -> str:
    return "-" if pd.isna(x) else f"{x:.0%}"


def _signed(x, decimals: int = 2) -> str:
    return "-" if pd.isna(x) else f"{x:+.{decimals}f}"
