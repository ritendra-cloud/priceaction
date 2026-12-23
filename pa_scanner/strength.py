"""`pa strength`: the strongest stocks now, and a forward paper test of holding them.

    pa strength            # the 25 strongest stocks today, and how the paper portfolio does

Why: of everything researched here, holding the 25 stocks with the best risk-adjusted momentum
came closest to beating "just hold every liquid stock": about +12 points a year on 2022-2024. But on
the unseen data from 2025 on it did worse than every stock and lost a little: NOT CONFIRMED
(output/momentum_research.md). So it is not a signal. It is tracked forward on paper, which cannot be
fooled by hindsight.

Rule: variant M2 of pa_scanner/momentum_research.py, unchanged. On the last session of each month the
TOP stocks are picked from the 500 most traded ones, bought at the next open in equal parts and held
to the next month's picks, 0.25% costs each way. Next to it: ALL = the whole pool, same rules.

File: output/strength_picks.csv (rebalance, saved_on, portfolio, symbol). The picks of a month end are
saved by the first `pa` or `pa strength` run after it, and never changed. Nothing is saved while more
than 5% of the stocks still lack that day's bar (a partial update): the next run tries again.
They count only when saved within LATE_SESSIONS sessions; otherwise "late", left out.
A month without counted picks is spent in cash by every line, Nifty too, and the report says so.

After the picks are saved: a price break (demerger, unadjusted split: gap of -35% / +50%) counts as no
change that day, since the bars cannot tell its real result; a stock whose file is gone counts as cash.
Both are reported, never dropped (dropping would quietly raise the result).
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import pandas as pd

from pa_scanner import momentum_research as research
from pa_scanner.data.calendar import _ist_now, nse_session_distance, next_nse_session
from pa_scanner.data.store import MASTER_INDEX, price_breaks

FILE = "strength_picks.csv"
COLUMNS = ["rebalance", "saved_on", "portfolio", "symbol"]
VARIANT = "M2"
LATE_SESSIONS = 5
MIN_MONTHS = 24           # no verdict before this many counted months
COMPLETE = 0.95           # share of the usual number of stocks that must have the day's bar
HISTORY = 420             # sessions loaded: 252 for the ranking, plus warm-up


def read(path: Path) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame(columns=COLUMNS)
    rows = pd.read_csv(path, dtype=str)
    if list(rows.columns) != COLUMNS:
        raise ValueError(f"{path} is damaged (columns {list(rows.columns)}); expected {COLUMNS}")
    good = rows.notna().all(axis=1)                      # a cut-off last line
    for column in ("rebalance", "saved_on"):
        good &= pd.to_datetime(rows[column], format="%Y-%m-%d", errors="coerce").notna()
    return rows[good].reset_index(drop=True)


def saved_months(rows: pd.DataFrame) -> set[str]:
    """The month ends saved with both portfolios."""
    have = rows.groupby("rebalance")["portfolio"].agg(set)
    return {day for day, names in have.items() if {VARIANT, "ALL"} <= names}


def coverage(panel: dict, day: pd.Timestamp) -> float:
    """Stocks with a bar on ``day`` / the most in the 60 sessions up to it."""
    count = panel["close"].loc[:day].iloc[-60:].notna().sum(axis=1)
    return float(count.iloc[-1] / max(count.max(), 1))


def today_ist(store) -> dt.date:
    """The real date in India: ``saved_on`` must say when the picks were written, not how old the bars are."""
    return _ist_now(store.clock() if hasattr(store, "clock") else None).date()


def last_rebalance(sessions: pd.DatetimeIndex, today: dt.date) -> pd.Timestamp | None:
    """The last session of the latest finished month (this month counts once its last session is in)."""
    days = sessions[sessions <= pd.Timestamp(today)]
    if days.empty:
        return None
    if next_nse_session(days[-1].date()).month != days[-1].month:
        return days[-1]
    before = days[days < days[-1].replace(day=1)]
    return before[-1] if len(before) else None


def due(store, path: Path, today: dt.date) -> pd.Timestamp | None:
    """The rebalance day whose picks are not saved yet, or None."""
    day = last_rebalance(store.load(MASTER_INDEX).index, today)
    return None if day is None or day.date().isoformat() in saved_months(read(path)) else day


def load(store, symbols: list[str], first: str | None = None) -> tuple[dict, dict]:
    """(panel, features) from HISTORY sessions before ``first`` (default: before the last bar)."""
    index = store.load(MASTER_INDEX).index
    end = len(index) if first is None else int(index.searchsorted(pd.Timestamp(first))) + 1
    panel = research.load_panel(store, symbols, since=index[max(0, end - HISTORY)])
    return panel, research.features(panel)


def save(path: Path, day: pd.Timestamp, panel: dict, f: dict, today: dt.date) -> int:
    """Add the picks of ``day`` (both portfolios), all or nothing. Returns how many stocks VARIANT picked."""
    path, name = Path(path), day.date().isoformat()
    picks = {k: research.select(k, f, panel, day) for k in (VARIANT, "ALL")}
    old = read(path)
    new = pd.DataFrame([(name, today.isoformat(), k, s) for k, names in picks.items() for s in names], columns=COLUMNS)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    pd.concat([old[old["rebalance"] != name], new]).to_csv(tmp, index=False)
    os.replace(tmp, path)
    return len(picks[VARIANT])


def save_due(store, symbols: list[str], path: Path, today: dt.date, loaded: tuple[dict, dict] | None = None) -> str | None:
    """Save the picks of a month end not saved yet. Returns what was done; None: nothing was due.
    ``loaded``: what ``load`` returned."""
    day = due(store, path, today)
    if day is None:
        return None
    panel, f = loaded or load(store, symbols)
    share = coverage(panel, day)
    if share < COMPLETE:
        return (f"picks of the month end {day.date()} not saved yet: only {share:.0%} of the stocks have that day's "
                "bar; the next run tries again")
    count = save(path, day, panel, f, today)
    return f"{count} picks saved for the month end {day.date()}" + (" (late: not counted)" if is_late(day.date(), today)
                                                                    else "")


def is_late(day: dt.date, saved: dt.date) -> bool:
    return nse_session_distance(day, saved) > LATE_SESSIONS


def counted(picks: pd.DataFrame) -> pd.DataFrame:
    """The picks saved on time."""
    if picks.empty:
        return picks
    late = [is_late(dt.date.fromisoformat(a), dt.date.fromisoformat(b))
            for a, b in zip(picks["rebalance"], picks["saved_on"])]
    return picks[~pd.Series(late, index=picks.index)]


def _prices(store, symbols: list[str], since: pd.Timestamp) -> tuple[dict, set[str], set[str]]:
    """(open / close panel from ``since`` on, stocks with a price break, stocks without prices).
    A break is spliced out: the prices after it are scaled so that its day opens at the close before."""
    index = store.load(MASTER_INDEX).loc[since:]
    opens, closes, broken, gone = {}, {}, set(), set()
    for symbol in symbols:
        try:
            df = store.load(symbol, full=True)[["open", "close"]].loc[since:].copy()
        except (FileNotFoundError, ValueError):
            df = pd.DataFrame()
        if df.empty:
            gone.add(symbol)
            df = pd.DataFrame(1.0, index=index.index, columns=["open", "close"])
        for b in price_breaks(df):
            broken.add(symbol)
            at = df.index.get_loc(pd.Timestamp(b["date"]))
            df.iloc[at:] *= df["close"].iloc[at - 1] / df["open"].iloc[at]
        opens[symbol], closes[symbol] = df["open"], df["close"]
    opens[MASTER_INDEX], closes[MASTER_INDEX] = index["open"], index["close"]
    return ({"open": pd.DataFrame(opens).reindex(index.index), "close": pd.DataFrame(closes).reindex(index.index)},
            broken, gone)


def track(store, picks: pd.DataFrame) -> dict | None:
    """{"since", "months" (counted), "of" (month ends since the first), "broken", "gone", portfolio: total
    return, "NIFTY": ...}, or None before the first counted picks have traded."""
    good = counted(picks[picks["rebalance"].isin(saved_months(picks))])
    if good.empty:
        return None
    first = pd.Timestamp(good["rebalance"].min())
    panel, broken, gone = _prices(store, sorted(good["symbol"].unique()), first)
    days = research.rebalance_days(panel["close"].index)
    have = {d for d in days if d.date().isoformat() in set(good["rebalance"])}
    if not have:
        return None
    index = panel["close"].index
    out = {"since": index[index.get_loc(days[0]) + 1].date(), "months": len(have), "of": len(days),
           "broken": sorted(broken), "gone": sorted(gone)}
    chosen = {name: {d: list(good["symbol"][(good["portfolio"] == name) & (good["rebalance"] == d.date().isoformat())])
                     for d in have} for name in (VARIANT, "ALL")}
    chosen["NIFTY"] = {d: [MASTER_INDEX] for d in have}
    for name, held in chosen.items():
        run = research.equity(name, None, panel, days, picks=held)               # no picks: cash
        out[name] = float((1 + run["ret"]).prod() - 1)
    return out


def last_complete(panel: dict) -> pd.Timestamp:
    """The latest session whose bars are in for (nearly) every stock."""
    days = panel["close"].index
    return next((d for d in days[:-11:-1] if coverage(panel, d) >= COMPLETE), days[-1])


def table(panel: dict, f: dict, mine: set[str]) -> list[str]:
    """Today's TOP stocks by the rule (``mine``: your watch lists, marked *)."""
    from pa_scanner.tables import price
    day = last_complete(panel)
    names = research.select(VARIANT, f, panel, day)
    grid = [["#", "STOCK", "CLOSE", "12M", "6M", "BELOW HIGH", "SWING/DAY"]]
    for n, s in enumerate(names, 1):
        grid.append([str(n), s.removesuffix(".NS") + ("*" if s.removesuffix(".NS") in mine else ""),
                     price(panel["close"].at[day, s]), f"{f['ret12'].at[day, s]:+.0%}", f"{f['ret6'].at[day, s]:+.0%}",
                     f"{f['high'].at[day, s] - 1:.0%}", f"{f['vol'].at[day, s]:.1%}"])
    widths = [max(len(r[i]) for r in grid) for i in range(len(grid[0]))]
    return ["  ".join(c.ljust(w) if i == 1 else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths))).rstrip()
            for r in grid]


def report(store, symbols: list[str], path: Path, today: dt.date, mine: set[str]) -> str:
    """The `pa strength` text; saves the picks of the last month end if they are due."""
    panel, f = load(store, symbols)
    note = save_due(store, symbols, path, today, loaded=(panel, f))
    now = last_complete(panel).date()
    out = [f"STRONGEST STOCKS  |  close of {now:%a} {now.day} {now:%b %Y}  |  momentum for its risk, "
           "500 most traded stocks",
           "Not a signal: holding these beat holding every stock in 2022-2024, but not from 2025 on",
           "(output/momentum_research.md). Followed forward on paper below.", "", *table(panel, f, mine), "",
           "12M / 6M: return up to one month ago (the last month is left out on purpose)."
           + (" *: in one of your lists." if mine else ""), "", "PAPER PORTFOLIO (new picks every month end)"]
    if note:
        out.append(note[0].upper() + note[1:] + ".")
    result = track(store, read(path))
    if result is None:
        out.append("Starts with the next month end: picks count only when saved within "
                   f"{LATE_SESSIONS} sessions of it. `pa` saves them for you.")
    else:
        out += [f"Since {result['since']}, {result['months']} of {result['of']} month"
                f"{'s' if result['of'] != 1 else ''} with picks (the others in cash): "
                f"strongest {result[VARIANT]:+.1%}, every stock {result['ALL']:+.1%}, Nifty {result['NIFTY']:+.1%} "
                "(after costs, no tax)."]
        for names, what in ((result["broken"], "had a price break (demerger or unadjusted split), counted as no change that day"),
                            (result["gone"], "have no stored prices any more, counted as cash")):
            if names:
                out.append(f"{len(names)} picked stocks {what}: " + ", ".join(n.removesuffix(".NS") for n in names[:8])
                           + (" ..." if len(names) > 8 else ""))
        if result["months"] < MIN_MONTHS:
            out.append(f"Too early to judge: needs about {MIN_MONTHS} months.")
    return "\n".join(out)
