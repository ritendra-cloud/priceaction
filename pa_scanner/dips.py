"""`pa dips`: buy orders for sharp dips in strong stocks, and a forward paper test of them.

Why: of about 30 long-only daily patterns tested for "+5% within a week" (output/weekly_research.md) sharp
dips were the only family that beat similar stocks both in 2018-2024 and on the held-back 2025-2026 data; this is
the best of its three versions, so its figures probably flatter it. It is NOT
a proven way to make money: in 2025-2026 an account of five such positions only broke even.

The rule (F1 of that study, unchanged; everything is known at the close of the signal day):
  pool    at least 252 bars, close >= 50 rupees, median turnover of 60 bars >= 5 crore
  strong  6-month (126-bar) return in the pool's top 20%, close above the 200-day average
  dip     RSI(2) below 5
  buy     limit at close - 0.5 x ATR(14), next session only (about 4 in 10 orders fill)
  sell    +5% limit; else the close of the 5th session (the buy day is the first)
  stop    3 x ATR below the limit (far away: a disaster stop, hit by about 3% of the trades)
  never   a stock in free fall: locked at its lower limit, or down 10% or more on one of the last 3 days.
          A safety rule (it may be impossible to sell), added after the study; it is not a source of profit.

`pa` saves each day's first MAX_ROWS orders, strongest first, to output/dip_picks.csv, before the next session
opens. A stock whose earlier order is still open is not listed again. Orders are scored on their SAVED prices,
next to CONTROLS: the same order, the same day, on the pool stocks of the same volatility (ATR%) tenth. A limit
order counts as filled when the low is 0.1% below it, also on a day locked at the lower limit; while a stock is
locked down nothing can be sold. A bar touching both the stop and the target counts as the stop. 0.5% costs.
PASS MARK (set on 2026-12-23): after MIN_TRADES filled trades on MIN_DAYS signal days, the average of the signal days is
above 0 and above the controls, the latter with a t of 2 or more on weekly averages.
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import numpy as np
import pandas as pd

from pa_scanner.data.calendar import IST, NSE_CLOSE_TIME_IST, _ist_now, next_nse_session, nse_sessions_ahead
from pa_scanner.data.store import MASTER_INDEX

FILE = "dip_picks.csv"
COLUMNS = ["signal_date", "saved_at", "rank", "symbol", "close", "limit", "target", "stop"]
MAX_ROWS = 5
MIN_BARS, MIN_PRICE, MIN_TURNOVER = 252, 50.0, 5e7
STRONG, MAX_RSI, DIP_ATR, STOP_ATR, TARGET, HOLD = 0.80, 5.0, 0.5, 3.0, 0.05, 5
COST = 0.005
CRASH, CRASH_DAYS = -0.10, 3   # a one-day fall this large in the last days: not listed
WAIT = 10                     # sessions after the 5th looked at for a way out of a locked stock
MIN_TRADES, MIN_DAYS = 200, 60    # before the verdict
TICKS = (5.0, 1.0, 0.5, 0.1, 0.05, 0.01)
HISTORY = 320                 # sessions loaded before the first day needed
OPENS = dt.time(9, 15)
ODDS = ["Past record of the orders shown (at most 5 a day), 2025-26: 44% of the filled trades reached +5%, average +0.2% a trade",
        "after costs (2025 -0.1%, 2026 +0.5%). That is close to nothing. Details: output/weekly_research.md"]
FIELDS = ("open", "high", "low", "close")


def load(store, symbols: list[str], first: str | None = None) -> dict[str, pd.DataFrame]:
    """Sessions x stocks: prices, the rule's inputs, "pool" and "signal". ``first``: the earliest signal
    day needed (default: the last session)."""
    days = store.load(MASTER_INDEX).index
    end = len(days) - 1 if first is None else int(days.searchsorted(pd.Timestamp(first)))
    days = days[max(0, end - HISTORY):]
    parts: dict[str, dict] = {k: {} for k in (*FIELDS, "atr", "rsi", "strength", "above", "ok", "crash", "locked", "ema60", "high20", "ret3", "volume")}
    for symbol in symbols:
        try:
            df = store.load(symbol)
        except (FileNotFoundError, ValueError):
            continue
        age = pd.Series(np.arange(1, len(df) + 1), index=df.index)
        df = df[df.index >= days[0]]
        if len(df) < 20:
            continue
        o, h, l, c = (df[k].astype(float) for k in FIELDS)
        before, change = c.shift(1).fillna(c), c.diff()
        up = change.clip(lower=0).ewm(alpha=0.5).mean()
        down = (-change.clip(upper=0)).ewm(alpha=0.5).mean()
        values = {"open": o, "high": h, "low": l, "close": c,
                  "atr": (np.maximum(h, before) - np.minimum(l, before)).rolling(14).mean(),
                  "rsi": 100 * up / (up + down), "strength": c / c.shift(126) - 1,
                  "above": (c > c.rolling(200).mean()).astype(float),
                  "crash": (c / c.shift(1) - 1).rolling(CRASH_DAYS).min(),
                  "locked": ((h <= l) & (c < before)).astype(float), "ema60": c.ewm(span=60, adjust=False).mean(),
                  "high20": h.rolling(20).max(), "ret3": c / c.shift(3) - 1,
                  "volume": df["volume"].rolling(3).mean() / df["volume"].shift(3).rolling(50, min_periods=30).mean(),
                  "ok": ((age.loc[df.index] >= MIN_BARS) & (c >= MIN_PRICE)
                         & ((c * df["volume"]).rolling(60).median() >= MIN_TURNOVER)).astype(float)}
        for k, v in values.items():
            parts[k][symbol] = v
    p = {k: pd.DataFrame(v).reindex(days) for k, v in parts.items()}
    p["pool"] = p.pop("ok").fillna(0) > 0
    p["signal"] = (p["pool"] & (p["above"] > 0) & (p["rsi"] < MAX_RSI)
                   & (p["strength"].where(p["pool"]).rank(axis=1, pct=True) >= STRONG))
    return p


def left_out(p: dict, day: pd.Timestamp) -> dict[str, str]:
    """The signals of ``day`` in free fall -> why they are not listed."""
    out = {}
    for s in p["signal"].columns[p["signal"].loc[day]]:
        if p["locked"].at[day, s] > 0:
            out[s] = "locked at its lower limit"
        elif p["crash"].at[day, s] <= CRASH:
            out[s] = f"fell {-p['crash'].at[day, s]:.0%} in one day"
    return out


def orders(p: dict, day: pd.Timestamp) -> pd.DataFrame:
    """The signals of ``day`` without those in free fall, strongest first: close, limit, target, stop, ..."""
    bad = left_out(p, day)
    names = [s for s in p["signal"].columns[p["signal"].loc[day]] if s not in bad]
    out = pd.DataFrame({k: p[k].loc[day, names] for k in ("close", "atr", "strength", "rsi", "ema60", "high20", "ret3", "volume")})
    return _levels(out).sort_values("strength", ascending=False)


def _levels(x: pd.DataFrame) -> pd.DataFrame:
    x["limit"] = x["close"] - DIP_ATR * x["atr"]
    x["target"], x["stop"] = x["limit"] * (1 + TARGET), x["limit"] - STOP_ATR * x["atr"]
    return x


def outcomes(p: dict, day: pd.Timestamp, names, levels: pd.DataFrame | None = None) -> pd.DataFrame:
    """What the order on each of ``names`` did after ``day``: state ("waiting", "not filled", "open", "target",
    "stop", "time"), net (return after costs, an open trade at its last close; NaN if not filled) and bars
    (sessions from the buy day to the exit). ``levels``: limit, target, stop per name (default: the rule's)."""
    names = list(names)
    at = p["close"].index.get_loc(day)
    o, h, l, c = (p[k].iloc[at + 1:at + 1 + HOLD + WAIT][names].to_numpy(float).T for k in FIELDS)
    close = p["close"].loc[day, names].to_numpy(float)
    if levels is None:
        levels = _levels(pd.DataFrame({"close": close, "atr": p["atr"].loc[day, names].to_numpy(float)}, index=names))
    limits, targets, stops = (levels[k].to_numpy(float) for k in ("limit", "target", "stop"))
    rows = [_outcome(o[i], h[i], l[i], c[i], close[i], limits[i], targets[i], stops[i]) for i in range(len(names))]
    return pd.DataFrame(rows, index=names, columns=["state", "net", "bars"])


def _outcome(o, h, l, c, before, limit, target, stop) -> tuple[str, float, int]:
    if not len(c):
        return "waiting", np.nan, 0
    if np.isnan(c[0]) or not l[0] <= limit * 0.999:
        return "not filled", np.nan, 0
    fill = min(o[0], limit)
    stop, target = fill - (limit - stop), fill * target / limit
    last = fill
    for k in range(len(c)):
        if np.isnan(c[k]):
            continue
        locked, before, last = h[k] <= l[k] and c[k] < before, c[k], c[k]
        if locked:                                            # only sellers: no way out today
            continue
        out = None
        if k and o[k] <= stop:
            state, out = "stop", o[k]
        elif l[k] <= stop:
            state, out = "stop", stop
        elif k and o[k] >= target:
            state, out = "target", o[k]
        elif h[k] >= target and (k or o[0] <= limit):          # filled later that day: its high may be earlier
            state, out = "target", target
        elif k >= HOLD:                                       # was locked on the 5th day: the first open after it
            state, out = "time", o[k]
        elif k == HOLD - 1:
            state, out = "time", c[k]
        if out is not None:
            return state, out / fill - 1 - COST, k + 1
    return "open", last / fill - 1 - COST, len(c)


def controls(p: dict, day: pd.Timestamp) -> pd.Series:
    """Average net of the same order on the other pool stocks, per stock of the pool: those of the
    same ATR% tenth without a signal."""
    pool = p["pool"].columns[p["pool"].loc[day]]
    got = outcomes(p, day, pool)["net"].where(~p["signal"].loc[day, pool])
    tenth = ((p["atr"].loc[day, pool] / p["close"].loc[day, pool]).rank(pct=True) * 10 - 1e-9).astype(int)
    return got.groupby(tenth).transform("mean")


# ---- the paper test -------------------------------------------------------------------------------

def read(path: Path) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame(columns=COLUMNS)
    rows = pd.read_csv(path, dtype=str)
    if list(rows.columns) != COLUMNS:
        raise ValueError(f"{path} was changed: expected the columns {', '.join(COLUMNS)}")
    rows = rows.dropna().reset_index(drop=True)
    numbers = rows[["close", "limit", "target", "stop"]].apply(pd.to_numeric, errors="coerce")
    if (pd.to_datetime(rows["signal_date"], format="%Y-%m-%d", errors="coerce").isna().any()
            or pd.to_datetime(rows["saved_at"], format="%Y-%m-%dT%H:%M", errors="coerce").isna().any()
            or not (numbers > 0).all().all()):
        raise ValueError(f"{path} was changed: a date or price in it cannot be read (saved from Excel?)")
    return rows


def on_time(signal_date: str, saved_at: str) -> bool:
    """Saved before the session that could fill the order opened."""
    opens = dt.datetime.combine(next_nse_session(dt.date.fromisoformat(signal_date)), OPENS)
    return dt.datetime.fromisoformat(saved_at) < opens


def complete(p: dict) -> bool:
    """The last session's bars are in for at least 95% of the usual number of stocks."""
    count = p["close"].iloc[-60:].notna().sum(axis=1)
    return bool(count.iloc[-1] >= 0.95 * count.max())


def tick(p: dict, symbol: str) -> float:
    """The stock's price step, read off its last 20 sessions."""
    x = np.concatenate([p[k][symbol].iloc[-20:].dropna().to_numpy() for k in FIELDS])
    return next((t for t in TICKS if np.allclose(x / t, np.round(x / t), atol=1e-3, rtol=0)), 0.05 if x[-1] >= 250 else 0.01)


def listed(p: dict, day: pd.Timestamp, held=()) -> pd.DataFrame:
    """The orders shown and saved: the first MAX_ROWS not in ``held``, prices on the stock's price step."""
    out = orders(p, day)
    out = out[~out.index.isin(list(held))].head(MAX_ROWS).copy()
    for s in out.index:
        t = tick(p, s)
        for k, f in (("limit", np.floor), ("stop", np.floor), ("target", np.ceil)):
            out.at[s, k] = round(float(f(round(out.at[s, k] / t, 4)) * t), 2)
    return out


def save(path: Path, day: pd.Timestamp, found: pd.DataFrame, now: dt.datetime) -> None:
    """Add the orders of ``day`` once, all or nothing. Later runs of that day change nothing."""
    path, name, old = Path(path), day.date().isoformat(), read(path)
    if found.empty or name in set(old["signal_date"]):
        return
    stamp = now.replace(tzinfo=None).isoformat(timespec="minutes")
    new = [[name, stamp, n, s, *(f"{r[k]:.2f}" for k in ("close", "limit", "target", "stop"))]
           for n, (s, r) in enumerate(found.iterrows(), 1)]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    pd.concat([old, pd.DataFrame(new, columns=COLUMNS)]).to_csv(tmp, index=False)
    os.replace(tmp, path)


def score(p: dict, picks: pd.DataFrame) -> pd.DataFrame:
    """The orders saved on time, with state, net, bars and control, scored on their saved prices (scaled
    when the stored history was adjusted for a split or dividend since)."""
    out = []
    for day, g in picks.groupby("signal_date"):
        at = pd.Timestamp(day)
        g = g[[on_time(day, x) for x in g["saved_at"]]].set_index("symbol")
        if g.empty or at not in p["close"].index:
            continue
        names = [s for s in g.index if s in p["close"].columns and p["close"].at[at, s] > 0]
        levels = g.loc[names, ["close", "limit", "target", "stop"]].astype(float)
        factor = p["close"].loc[at, names] / levels["close"]
        levels = levels.mul(factor.where((factor - 1).abs() > 1e-3, 1.0), axis=0)
        got = outcomes(p, at, names, levels)
        got["control"] = controls(p, at).reindex(names)
        gone = pd.DataFrame({"state": "no data", "net": np.nan, "bars": 0, "control": np.nan},
                            index=[s for s in g.index if s not in names])
        out.append(pd.concat([x for x in (got, gone) if len(x)]).assign(signal_date=day))
    return pd.concat(out) if out else pd.DataFrame(columns=["state", "net", "bars", "control", "signal_date"])


def verdict(done: pd.DataFrame) -> str:
    """The pass mark of the module docstring on the filled trades."""
    x = done[done["control"].notna()]
    if len(x) < MIN_TRADES or x["signal_date"].nunique() < MIN_DAYS:
        return f"Too early to judge: needs {MIN_TRADES} filled trades on {MIN_DAYS} days."
    days = x.assign(edge=x["net"] - x["control"]).groupby("signal_date")[["net", "edge"]].mean()
    weeks = days["edge"].groupby(pd.to_datetime(days.index).to_period("W")).mean()
    t = weeks.mean() / (weeks.std(ddof=1) / np.sqrt(len(weeks)))
    ok = days["net"].mean() > 0 and t >= 2
    return (f"Verdict: {'PASSED' if ok else 'FAILED'} the mark set beforehand (average signal day {days['net'].mean():+.1%}, "
            f"against similar stocks {days['edge'].mean():+.1%}, t {t:.1f}).")


def _paper(rows: pd.DataFrame) -> list[str]:
    done, count = rows[rows["net"].notna()], rows["state"].value_counts()
    gone = ([f"{count['no data']} orders have no stored prices any more and are not in the average."]
            if count.get("no data", 0) else [])
    if done.empty:
        return [f"Paper test: {len(rows)} orders saved, none filled yet.", *gone]
    text = (f"Paper test: {len(rows)} orders, {len(done)} filled ({count.get('open', 0)} still open): "
            f"{count.get('target', 0)} reached +5%, {count.get('stop', 0)} stopped, {count.get('time', 0)} sold on day 5. "
            f"Average {done['net'].mean():+.1%} a trade after costs")
    same = done[done["control"].notna()]
    if len(same):
        text += f"; the same orders on similar stocks {same['control'].mean():+.1%}"
    out = [text + ".", *gone]
    return [*out, verdict(done)]


def report(store, symbols: list[str], path: Path, mine: set[str] = frozenset(), now: dt.datetime | None = None,
           capital: float = 0, risk_pct: float = 1.0, max_position_pct: float = 20.0) -> str:
    """The `pa dips` text; saves the last session's orders for the paper test."""
    from pa_scanner.tables import price
    now = _ist_now(now or (store.clock() if hasattr(store, "clock") else None)).astimezone(IST)
    try:
        picks, damaged = read(path), ""
    except ValueError as exc:
        picks, damaged = pd.DataFrame(columns=COLUMNS), f"Paper test: stopped. {exc}"
    p = load(store, symbols, picks["signal_date"].min() if len(picks) else None)
    day = p["close"].index[-1]
    buy, out = next_nse_session(day.date()), nse_sessions_ahead(day.date(), HOLD)
    if not complete(p):
        return "SHARP DIPS: not shown, the last session's prices are not in yet for many stocks."
    rows = score(p, picks)
    if now.replace(tzinfo=None) >= dt.datetime.combine(buy, NSE_CLOSE_TIME_IST):
        return "\n".join([f"SHARP DIPS: not shown, the stored prices are old ({day:%a} {day.day} {day:%b}). Run `pa` first.",
                          *([damaged] if damaged else _paper(rows))])
    held = set(rows.index[(rows["state"] == "open") & (rows["signal_date"] < day.date().isoformat())])
    found, bad = listed(p, day, held), left_out(p, day)
    text = [f"SHARP DIPS IN STOCKS THAT ROSE A LOT IN 6 MONTHS - paper test, not for real money. Limit orders for {buy:%a} "
            f"{buy.day} {buy:%b} only.",
            "These charts are FALLING now, most of them below their 20-day average: that is the idea, a bet on a short bounce.",
            "If you want rising charts, skip this list."]
    if found.empty:
        text.append("No orders today.")
    else:
        grid = [["#", "STOCK", "CLOSE", "3 DAYS", "FROM HIGH", "60-DAY EMA", "VOLUME", "6M", "BUY LIMIT", "SELL +5%", "STOP", "STOP%"]
                + (["QTY", "LOSS AT STOP"] if capital else [])]
        for n, (s, r) in enumerate(found.iterrows(), 1):
            name, risk = s.removesuffix(".NS"), r["limit"] - r["stop"]
            line = [str(n), name + ("*" if name in mine else ""), price(r["close"]), f"{r['ret3']:+.0%}",
                    f"{r['close'] / r['high20'] - 1:+.0%}", "above" if r["close"] > r["ema60"] else "BELOW",
                    f"{r['volume']:.1f}x", f"{r['strength']:+.0%}", price(r["limit"]), price(r["target"]), price(r["stop"]), f"{risk / r['limit']:.0%}"]
            if capital:
                qty = int(min(capital * risk_pct / 100 / risk, capital * max_position_pct / 100 / r["limit"]))
                line += [f"{qty:,}", "Rs " + price(round(qty * risk))]
            grid.append(line)
        widths = [max(len(r[i]) for r in grid) for i in range(len(grid[0]))]
        text += ["  ".join(c.ljust(w) if i == 1 else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths))).rstrip()
                 for r in grid]
        text.append(f"Not filled on {buy:%a}: cancel. Filled: sell at +5%, else at the close of {out:%a} {out.day} {out:%b}."
                    + (" *: in one of your lists." if any(s.removesuffix('.NS') in mine for s in found.index) else ""))
        text.append("VOLUME: the last 3 days against the 50 before. Under 1x: a fall on little selling, as in most past signals.")
        text.append("They tend to win or lose together: treat them as ONE bet, at most 5 open in total. A win is about 4.5%, a "
                    "stop costs 3 to 6 wins.")
    for names, why in ((bad, "in free fall, may be impossible to sell"),
                       ({s: "" for s in held if p["signal"].at[day, s]}, "an earlier order is still open")):
        if names:
            text.append(f"Left out ({why}): " + ", ".join(s.removesuffix(".NS") + (f" {w}" if w else "")
                                                         for s, w in names.items()))
    text += ODDS
    if damaged:
        return "\n".join([*text, damaged])
    if now.replace(tzinfo=None) >= dt.datetime.combine(buy, OPENS):
        text.append("The market has opened: orders saved now would not count, so none were.")
    else:
        save(path, day, found, now)
        rows = score(p, read(path))
    return "\n".join([*text, *_paper(rows)])
