"""Relative-strength research: does holding the strongest stocks beat holding all of them, and
does market breadth tell when the existing long setups are worth taking?

Research only: nothing here changes the scanner. Run:

    python -m pa_scanner.momentum_research            # TRAIN and TEST
    python -m pa_scanner.momentum_research --holdout  # also the HOLDOUT, for what passed TEST

Why this question: every setup tested so far picks an entry DAY and none beats a random day by
enough (output/edge_research.md). The best numbers in all four studies came from holding
longer and from the stock being strong already, never from the entry bar. Cross-sectional momentum is the most
documented form of that and was never tested here.

PRE-REGISTERED DESIGN (written before any result was looked at)
----------------------------------------------------------------
PART A, portfolios
  Data: every NSE stock with a stored file (all_nse), cleaned bars from the store. Splits as in
    pa_scanner/research.py: TRAIN 2018-2021 (2017 is warm-up), TEST 2022-2024, HOLDOUT 2025-now.
  Pool at a rebalance (last session of each month), known that day only: at least 252 bars, close
    >= 50 rupees, median turnover of the last 60 bars >= 5 crore, then the 500 with the
    highest turnover.
  Trade: ranked on that day's close, bought at the NEXT session's open, equal weight, held to the
    open after the next rebalance. A stock without bars left is valued at its last close.
  Costs: 0.25% of the value bought or sold, each way (charges, STT and slippage). No tax.
  Variants (6), all long only, 25 stocks:
    M1  12-1 momentum: close 21 bars ago / close 252 bars ago - 1
    M2  momentum / risk: mean of the z-scores of the 126-bar and 252-bar returns (both skipping
        the last 21 bars), each divided by the 252-bar daily volatility
    M3  close / highest close of the last 252 bars (nearness to the 52-week high)
    M4  M2, in cash while ^NSEI closes below its 200-day average at the rebalance
    M5  M2, in cash while breadth (pool stocks above their own 200-day average) is under 50%
    M6  M2 among the half of the pool with the lower 252-bar volatility
  Baselines: ALL = the whole pool, equal weight, same dates and costs; and ^NSEI. ALL carries the same
    survivorship bias as the variants, so the comparison that decides is against ALL.
  Choice on TRAIN: the 2 variants with the highest Sharpe ratio go to TEST.
  TEST PASS: yearly return at least 5 points above ALL, above ALL in at least 2 of 3 years, Sharpe above
    ALL's, and a yearly return above ^NSEI's.
  HOLDOUT (only what passed): CONFIRMED if above ALL and above 0.

PART B, breadth as a switch for the existing long setups
  Data: the trades of output/edge_research_trades.parquet (every Brooks setup and random entries,
    exits E1 / E2 / E3), nothing recomputed. Long side, all setups pooled.
  Switches, from the stocks of the pool rules above, on the signal day:
    G1  breadth50 > 50%   (share of stocks above their own 50-day average)
    G2  breadth50 above its own 20-day average
    G3  G1 and G2
  Per switch x exit (9 cells): average R with the switch on against off. TRAIN picks the cell with
  the highest (on - off). TEST PASS: on - off >= 0.10R, on > 0, on > off in at least 2 of 3 years.
  HOLDOUT: CONFIRMED if on > off and on > 0.

KNOWN LIMITS (true whatever the result)
  - Survivorship: only stocks listed today have files. Delisted and failed companies are missing,
    which flatters every line, ALL included, and probably momentum a little more.
  - HOLDOUT was already used by other studies of this project, on other rules.

ADDED AFTER THE RUN (details the design above left out; found in review, nothing was tuned on them)
  - z-scores are clipped at +/-3; the 60-bar median turnover needs only 40 bars; the returns skip gaps
    of up to 5 missing bars.
  - The store starts a stock at its latest price break (demerger, unadjusted split), so 87 stocks lack
    their earlier history: a choice made with later knowledge. Treating each side of a break as a stock
    of its own moves M2 from 37.5% to 37.9% a year on TEST and from -0.7% to -0.8% on HOLDOUT: same verdicts.
  - Part B counts breadth over every stock that passes the pool rules, not only the 500 with the highest
    turnover. With those 500 the same cell is picked, passes TEST and fails HOLDOUT.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.data.store import MASTER_INDEX, DailyStore
from pa_scanner.data.universe import load_universe

OUT = PROJECT_ROOT / "output"
REPORT = OUT / "momentum_research.md"
SPLITS = {"TRAIN": ("2018-01-01", "2021-12-31"), "TEST": ("2022-01-01", "2024-12-31"),
          "HOLDOUT": ("2025-01-01", "2100-01-01")}
TOP, POOL, COST = 25, 500, 0.0025
MIN_BARS, MIN_PRICE, MIN_TURNOVER = 252, 50.0, 5e7
VARIANTS = {"M1": "12-1 momentum", "M2": "momentum / risk", "M3": "near the 52-week high",
            "M4": "M2, cash when Nifty is below its 200-day average", "M5": "M2, cash when breadth is under 50%",
            "M6": "M2, low-volatility half"}
CELLS = [(g, e) for g in ("G1", "G2", "G3") for e in ("E1", "E2", "E3")]


# ---- data ---------------------------------------------------------------------------------

def load_panel(store: DailyStore, symbols: list[str], since=None) -> dict[str, pd.DataFrame]:
    """{"open", "close", "turnover"}: sessions x stocks (from ``since`` on), NaN where a stock has
    no bar; "index": ^NSEI."""
    index = store.load(MASTER_INDEX).loc[since:]
    columns: dict[str, dict[str, pd.Series]] = {"open": {}, "close": {}, "turnover": {}}
    for symbol in symbols:
        try:
            df = store.load(symbol)
        except (FileNotFoundError, ValueError):
            continue
        columns["open"][symbol], columns["close"][symbol] = df["open"], df["close"]
        columns["turnover"][symbol] = df["close"] * df["volume"]
    panel = {k: pd.DataFrame(v).reindex(index.index) for k, v in columns.items()}
    panel["index"] = index[["open", "close"]]
    return panel


def features(panel: dict) -> dict[str, pd.DataFrame]:
    """Everything a rebalance needs; row t uses bars up to t only."""
    close = panel["close"]
    filled = close.ffill(limit=5)
    vol = np.log(filled).diff().rolling(252, min_periods=200).std()
    pool = ((close.notna().cumsum() >= MIN_BARS) & (close >= MIN_PRICE)
            & (panel["turnover"].rolling(60, min_periods=40).median() >= MIN_TURNOVER))
    sma200, sma50 = filled.rolling(200, min_periods=200).mean(), filled.rolling(50, min_periods=50).mean()
    return {"pool": pool, "vol": vol, "ret12": filled.shift(21) / filled.shift(252) - 1,
            "ret6": filled.shift(21) / filled.shift(126) - 1,
            "high": filled / filled.rolling(252, min_periods=200).max(),
            "above200": (filled > sma200).where(sma200.notna()), "above50": (filled > sma50).where(sma50.notna()),
            "turnover": panel["turnover"].rolling(60, min_periods=40).median()}


def zscore(x: pd.Series) -> pd.Series:
    return ((x - x.mean()) / x.std()).clip(-3, 3)


def select(name: str, f: dict, panel: dict, day: pd.Timestamp) -> list[str]:
    """The stocks held after the rebalance on ``day`` ([] = cash)."""
    ok = f["pool"].loc[day]
    pool = f["turnover"].loc[day][ok].nlargest(POOL).index
    if name == "ALL":
        return list(pool)
    if name == "M4":
        nifty = panel["index"]["close"].loc[:day]
        if len(nifty) >= 200 and nifty.iloc[-1] < nifty.iloc[-200:].mean():
            return []
    if name == "M5" and f["above200"].loc[day, pool].astype(float).mean() < 0.5:
        return []
    vol = f["vol"].loc[day, pool]
    if name == "M1":
        score = f["ret12"].loc[day, pool]
    elif name == "M3":
        score = f["high"].loc[day, pool]
    else:
        if name == "M6":
            vol = vol[vol <= vol.median()]
        at = vol.index
        score = (zscore(f["ret6"].loc[day, at] / vol) + zscore(f["ret12"].loc[day, at] / vol)) / 2
    return list(score.dropna().nlargest(TOP).index)


# ---- portfolios ------------------------------------------------------------------------------

def rebalance_days(index: pd.DatetimeIndex) -> list[pd.Timestamp]:
    """The last session of every month that has a session after it."""
    last = pd.Series(index, index=index).groupby([index.year, index.month]).max()
    return [d for d in last if d < index[-1]]


def equity(name: str, f: dict | None, panel: dict, days: list[pd.Timestamp],
           picks: dict[pd.Timestamp, list[str]] | None = None) -> pd.DataFrame:
    """Daily returns ("ret") and the share of the portfolio traded ("traded") of one portfolio.
    ``picks``: the stocks of each rebalance day instead of ``select`` (pa_scanner/strength.py)."""
    index = panel["close"].index
    opens, closes = panel["open"], panel["close"].ffill()
    held: dict[str, float] = {}                     # stock -> rupees at the last mark
    cash, value, out = 1.0, 1.0, []
    for n, day in enumerate(days):
        start = index.get_loc(day) + 1
        stop = index.get_loc(days[n + 1]) if n + 1 < len(days) else len(index) - 1
        mark = opens.iloc[start].fillna(closes.iloc[start])            # traded at this open
        if held:
            before = closes.iloc[start - 1]
            held = {s: v * float(mark[s] / before[s]) for s, v in held.items()}
        total = cash + sum(held.values())
        chosen = select(name, f, panel, day) if picks is None else picks.get(day, [])
        names = [s for s in chosen if mark[s] > 0]
        want = {s: total / len(names) for s in names}
        traded = sum(abs(want.get(s, 0) - held.get(s, 0)) for s in {*want, *held})
        keep = 1 - COST * traded / total
        held = {s: v * keep for s, v in want.items()}
        cash = 0.0 if names else total * keep
        base, amounts = mark[names], pd.Series(held, dtype=float)
        for i in range(start, stop + 1):
            now = float((amounts * closes.iloc[i][names] / base).sum()) + cash if names else cash
            out.append((index[i], now / value - 1, traded / total if i == start else 0.0))
            value = now
        held = {s: float(amounts[s] * closes.iloc[stop][s] / base[s]) for s in names}
    return pd.DataFrame(out, columns=["date", "ret", "traded"]).set_index("date")


def stats(ret: pd.Series, traded: pd.Series | None = None) -> dict:
    growth = (1 + ret).cumprod()
    years = max(len(ret) / 248, 1e-9)
    return {"cagr": growth.iloc[-1] ** (1 / years) - 1, "vol": ret.std() * np.sqrt(248),
            "sharpe": ret.mean() / ret.std() * np.sqrt(248) if ret.std() > 0 else np.nan,
            "drawdown": (growth / growth.cummax().clip(lower=1) - 1).min(),
            "turnover": traded.sum() / years if traded is not None else np.nan}


def by_year(ret: pd.Series) -> pd.Series:
    return (1 + ret).groupby(ret.index.year).prod() - 1


def part(x, split: str):
    lo, hi = SPLITS[split]
    return x.loc[lo:hi]


def judge(name: str, runs: dict, split: str) -> dict:
    """Passed and the checks behind it, for one variant on TEST or HOLDOUT."""
    mine, every, nifty = (part(runs[k]["ret"], split) for k in (name, "ALL", "NIFTY"))
    a, b, c = stats(mine), stats(every), stats(nifty)
    if split == "HOLDOUT":
        checks = {"above ALL": a["cagr"] > b["cagr"], "above 0": a["cagr"] > 0}
    else:
        better = int((by_year(mine) > by_year(every)).sum())
        checks = {"5 points a year above ALL": a["cagr"] - b["cagr"] >= 0.05, "2 of 3 years above ALL": better >= 2,
                  "Sharpe above ALL": a["sharpe"] > b["sharpe"], "above Nifty": a["cagr"] > c["cagr"]}
    month = lambda r: (1 + r).groupby([r.index.year, r.index.month]).prod() - 1      # noqa: E731
    diff = month(mine) - month(every)
    return {"variant": name, "passed": all(checks.values()), "failed": [k for k, ok in checks.items() if not ok],
            "excess": a["cagr"] - b["cagr"], "t": diff.mean() / diff.std() * np.sqrt(len(diff))}


# ---- part B -----------------------------------------------------------------------------------

def switches(f: dict) -> pd.DataFrame:
    pool = f["pool"]
    above = f["above50"].astype(float).where(pool)
    breadth = above.mean(axis=1).where(pool.sum(axis=1) >= 50)
    g1, g2 = breadth > 0.5, breadth > breadth.rolling(20, min_periods=20).mean()
    return pd.DataFrame({"breadth": breadth, "G1": g1, "G2": g2, "G3": g1 & g2})


def cells(trades: pd.DataFrame, sw: pd.DataFrame, split: str) -> pd.DataFrame:
    t = trades[(trades["split"] == split) & (trades["direction"] > 0)]
    rows = []
    for kind, own in (("setups", t[t["setup"] != "random"]), ("random", t[t["setup"] == "random"])):
        days = sw.reindex(own["signal_date"])
        known = days["breadth"].notna().to_numpy()
        for g, e in CELLS:
            m = known & (own["exit"] == e).to_numpy()
            on = days[g].fillna(False).to_numpy(bool)
            a, b = own["r"][m & on], own["r"][m & ~on]
            year = own["signal_date"].dt.year
            wins = sum(own["r"][m & on & (year == y).to_numpy()].mean() > own["r"][m & ~on & (year == y).to_numpy()].mean()
                       for y in sorted(year.unique()))
            rows.append({"trades": kind, "switch": g, "exit": e, "n_on": len(a), "on": a.mean(), "n_off": len(b),
                         "off": b.mean(), "diff": a.mean() - b.mean(), "years_better": wins})
    return pd.DataFrame(rows)


# ---- run ---------------------------------------------------------------------------------------

def run(holdout: bool = False, store: DailyStore | None = None, symbols: list[str] | None = None) -> dict:
    store = store or DailyStore()
    panel = load_panel(store, symbols or load_universe("all_nse"))
    f = features(panel)
    index = panel["close"].index
    last = None if holdout else pd.Timestamp(SPLITS["TEST"][1])        # HOLDOUT is not even computed
    days = [d for d in rebalance_days(index) if d >= pd.Timestamp("2017-12-25") and (last is None or d <= last)]
    runs = {k: equity(k, f, panel, days) for k in ("ALL", *VARIANTS)}
    nifty = panel["index"]["close"].pct_change()
    runs["NIFTY"] = pd.DataFrame({"ret": nifty.loc[runs["ALL"].index[0]:runs["ALL"].index[-1]]}).assign(traded=0.0)
    train = {k: stats(part(r["ret"], "TRAIN"), part(r["traded"], "TRAIN")) for k, r in runs.items()}
    picked = sorted(VARIANTS, key=lambda k: -train[k]["sharpe"])[:2]
    result = {"runs": runs, "train": train, "picked": picked, "test": [judge(k, runs, "TEST") for k in picked],
              "pool": f["pool"].sum(axis=1), "holdout": [], "with_holdout": holdout}
    passed = [x["variant"] for x in result["test"] if x["passed"]]
    if holdout:
        result["holdout"] = [judge(k, runs, "HOLDOUT") for k in passed]
    cache = OUT / "edge_research_trades.parquet"
    if cache.exists():
        trades, sw = pd.read_parquet(cache), switches(f)
        tr = cells(trades, sw, "TRAIN")
        best = tr[tr["trades"] == "setups"].sort_values("diff", ascending=False).iloc[0]
        key = (best["switch"], best["exit"])
        te = cells(trades, sw, "TEST")
        mine = te[(te["trades"] == "setups") & (te["switch"] == key[0]) & (te["exit"] == key[1])].iloc[0]
        ok = bool(mine["diff"] >= 0.10 and mine["on"] > 0 and mine["years_better"] >= 2)
        result["breadth"] = {"train": tr, "test": te, "picked": key, "passed": ok,
                             "holdout": cells(trades, sw, "HOLDOUT") if holdout and ok else None}
    return result


def _table(rows: list[list], head: list[str]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(str(c) for c in r) + " |" for r in rows)]


def write_report(r: dict, path: Path = REPORT, today: str | None = None) -> Path:
    pct = lambda x: "-" if pd.isna(x) else f"{x:+.1%}"                # noqa: E731
    labels = {"ALL": "every stock in the pool", "NIFTY": "Nifty 50 (no dividends)", **VARIANTS}
    holdout = [x["variant"] for x in r["holdout"]]
    passed = [x["variant"] for x in r["test"] if x["passed"]]
    b = r.get("breadth")
    out = ["# Relative strength and market breadth: validation", "",
           f"Run on {today or pd.Timestamp.now().date()}. Design, written before any result was looked at: the docstring of "
           "`pa_scanner/momentum_research.py`.", "", "## Answer", "",
           "**Part A, holding the 25 strongest stocks: " + (
               f"{', '.join(passed)} passed TEST" + (
                   "" if not r["holdout"] else ", and HOLDOUT confirmed it" if all(x["passed"] for x in r["holdout"]) else
                   ", but HOLDOUT did not confirm it") + ".**" if passed else
                                                              "no variant passed TEST (2022-2024).**"), ""]
    out += [f"- {x['variant']} ({VARIANTS[x['variant']]}): {x['excess'] * 100:+.1f} points a year against holding every "
            f"stock, t = {x['t']:.1f} on monthly differences. " + ("Passed." if x["passed"] else "Failed: "
            + ", ".join(x["failed"]) + ".") for x in r["test"]]
    out += [f"- {x['variant']} on HOLDOUT (2025 on): {'CONFIRMED' if x['passed'] else 'NOT CONFIRMED'}, "
            f"{x['excess'] * 100:+.1f} points a year against holding every stock." for x in r["holdout"]]
    out += ["- M2 is followed forward on paper: `pa strength`.", "",
            "Correction: the first run counted the session after each month end twice, which made every portfolio look "
            "better (M2 on TEST 45.3% a year instead of 37.5%, ALL 32.4% instead of 25.3%) and M2 narrowly fail TEST. "
            "Only that error was fixed; the rules, variants and periods are the ones fixed beforehand."]
    if b:
        g, e = b["picked"]
        out += ["", f"**Part B, market breadth as a switch for the long setups: {g} with exit {e} "
                + ("passed TEST" if b["passed"] else "failed TEST") + (
                    "" if b["holdout"] is None else ", but HOLDOUT did not confirm it" if not _confirmed(b) else
                    " and HOLDOUT confirmed it") + ".**", ""]
        for split in ("train", "test", "holdout"):
            if b[split] is not None:
                x = _cell(b[split], g, e)
                out.append(f"- {split.upper()}: {x['on']:+.3f}R with the switch on ({x['n_on']:,} trades), "
                           f"{x['off']:+.3f}R with it off ({x['n_off']:,})")
    out += ["", "## Limits", "",
            "- Only stocks listed today have files: failed and delisted companies are missing. That flatters every "
            "line, the pool included, so the yearly returns are too high. The comparison between lines is fairer, but "
            "momentum probably gains a little more from it.",
            "- The 50-rupee floor uses split-adjusted prices, so some cheap-looking past prices were left out.",
            "- 87 stocks lack the history before their latest price break (demerger or unadjusted split), known only "
            "later. With that history put back M2 makes 37.9% a year on TEST and -0.8% on HOLDOUT: the same verdicts.",
            "- Not in the design, written down afterwards: z-scores are clipped at +/-3 and the 60-bar median turnover "
            "accepts 40 bars; breadth counts every stock that passes the pool rules, not only the top 500 (with the top 500: "
            "the same choice and the same verdicts). Other studies of this project had already used the HOLDOUT years, on other rules.",
            "- 0.25% costs each way, no tax. Turnover near 9 times a year means short-term capital gains tax on most of it."]
    for split in ("TRAIN", "TEST", *(("HOLDOUT",) if r["with_holdout"] else ())):
        shown = [k for k in r["runs"] if split != "HOLDOUT" or k in ("ALL", "NIFTY", *holdout)]
        rows = []
        for k in shown:
            ret = part(r["runs"][k]["ret"], split)
            s = stats(ret, part(r["runs"][k]["traded"], split))
            rows.append([k, labels[k], pct(s["cagr"]), f"{s['vol']:.0%}", f"{s['sharpe']:.2f}", f"{s['drawdown']:.0%}",
                         f"{s['turnover']:.0f}x", ", ".join(f"{y} {v:+.0%}" for y, v in by_year(ret).items())])
        out += ["", f"## Portfolios, {split}", "", *_table(rows, ["", "portfolio", "a year", "volatility", "Sharpe",
                                                                   "worst fall", "traded a year", "by year"])]
    if b:
        for split in ("train", "test", "holdout"):
            if b[split] is not None:
                rows = [[x.trades, x.switch, x.exit, f"{x.n_on:,}", f"{x.on:+.3f}", f"{x.n_off:,}", f"{x.off:+.3f}",
                         f"{x.diff:+.3f}", x.years_better] for x in b[split].itertuples()]
                out += ["", f"## Breadth switch, {split.upper()}", "",
                        *_table(rows, ["trades", "switch", "exit", "on: trades", "on: avg R", "off: trades", "off: avg R",
                                       "on - off", "years better"])]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def _cell(frame: pd.DataFrame, switch: str, exit_: str) -> pd.Series:
    return frame[(frame["trades"] == "setups") & (frame["switch"] == switch) & (frame["exit"] == exit_)].iloc[0]


def _confirmed(b: dict) -> bool:
    x = _cell(b["holdout"], *b["picked"])
    return bool(x["on"] > x["off"] and x["on"] > 0)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Relative-strength research (see module docstring).")
    parser.add_argument("--holdout", action="store_true", help="also run the final HOLDOUT check")
    args = parser.parse_args(argv)
    r = run(holdout=args.holdout)
    pd.set_option("display.width", 200)
    for split in ("TRAIN", "TEST") + (("HOLDOUT",) if args.holdout else ()):
        shown = [k for k in r["runs"] if split != "HOLDOUT" or k in ("ALL", "NIFTY")
                 or k in [x["variant"] for x in r["holdout"]]]
        print(f"\n{split}\n" + pd.DataFrame({k: stats(part(r["runs"][k]["ret"], split), part(r["runs"][k]["traded"], split))
                                              for k in shown}).T.round(3).to_string())
        print(pd.DataFrame({k: by_year(part(r["runs"][k]["ret"], split)) for k in shown}).T.round(3).to_string())
    print("\npicked on TRAIN:", r["picked"], "\nTEST:", *r["test"], "\nHOLDOUT:", *r["holdout"], sep="\n  ")
    if "breadth" in r:
        b = r["breadth"]
        for k in ("train", "test", "holdout"):
            if b[k] is not None:
                print(f"\nBREADTH {k}\n" + b[k].round(3).to_string(index=False))
        print("breadth picked", b["picked"], "TEST", "PASS" if b["passed"] else "FAIL")
    print(f"\nSaved: {write_report(r)}")


if __name__ == "__main__":
    main()
