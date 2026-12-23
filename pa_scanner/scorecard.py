"""Scorecard: did the scanner pick better stocks than chance? The first table of `pa journal`.

Two things make a plain "average R of the closed trades" useless for months:
  - Losers close first. A stop is hit in days, T3 takes weeks, so the closed trades are
    mostly the losers. Here every FILLED trade counts, the open ones valued at the last
    close (journal column r_now).
  - The market. When everything falls every buy loses, whatever picked it.

So each filled trade is compared with CONTROLS: the same order on up to PER_TRADE other
liquid stocks (drawn with a fixed seed from the stocks passing the scan's price, turnover
and history filters that day), placed on
  - the same signal day and side, with the same expiry and order type,
  - entry, stop and T1 / T2 / T3 at the same distance from the close in ATR(14)s,
scored with the journal's own rules (fills, gaps, stop first, breakeven after T1, 30 bars,
0.1% costs). The only thing left that differs is WHICH stock was picked:

    EXCESS = R NOW of the trade - average R NOW of its filled controls

Trades of one day are not independent, and trades of nearby days overlap while they are held (up
to 30 bars). So EXCESS is averaged per signal day, then per BLOCK of BLOCK_DAYS signal days, and T
is the plain t-statistic of the complete blocks. VERDICT stays "too early" below MIN_TRADES trades,
MIN_DAYS signal days or journal.MIN_DAYS calendar days; after that |T| must reach ``critical_t``: the
Student-t value as rare as 3 standard errors (0.3%), which for few blocks is well above 3. The
bar is that high because about a dozen groups are looked at again and again. A verdict can only
change when a block completes, about once a month. (A Newey-West t of 3 after 40 days, the first
version, called 4-12% of pure-chance groups an edge. On real 2021-2026 prices this rule does so for
0.3-0.5% of them at one look, and for 1-2% at least once in the first 240 signal days.)

Controls need a bar on every session of the trade (days most stocks lack are ignored), and stocks listed today only: a
suspended or delisted stock is in neither side.
"""

from __future__ import annotations

import zlib

import numpy as np
import pandas as pd

from pa_scanner import journal
from pa_scanner.data.store import MASTER_INDEX

PER_TRADE = 40
MIN_CONTROLS = 5
MIN_TRADES = 100
BLOCK_DAYS = 20            # signal days averaged into one independent observation
MIN_DAYS = 120             # signal days: 6 blocks
ATR_WARMUP = 120           # bars loaded before the first signal day
TURNOVER_DAYS = 20
CRORE = 1e7
CHUNK = 200_000            # control orders simulated at once
FIELDS = ("open", "high", "low", "close")


# ---- vectorised journal.walk ---------------------------------------------------------------

def simulate_many(d, entry, stop, targets, expiry, limit, o, h, l, c, max_hold: int = journal.MAX_HOLD,
                  cost_pct: float = journal.COST_PCT) -> np.ndarray:
    """r_now of many orders at once; NaN where the order did not fill. Column 0 of the price
    windows ``o`` / ``h`` / ``l`` / ``c`` (orders x bars, NaN after the last bar) is the first
    bar after the signal. Same rules as journal.resolve (tests/test_scorecard.py checks it)."""
    n, bars = o.shape
    d = np.asarray(d, float)
    rows = np.arange(n)
    # shorts: mirror the prices, so that everything below is a long
    flip = d < 0
    o, h, l, c = (np.where(flip[:, None], -a, a) for a in (o, h, l, c))
    h, l = np.maximum(h, l), np.minimum(h, l)
    entry, stop = entry * d, stop * d
    targets = targets * d[:, None]
    risk = entry - stop

    with np.errstate(invalid="ignore"):
        touched = np.where(limit[:, None], l <= entry[:, None], h >= entry[:, None])
    touched &= np.arange(bars)[None, :] < expiry[:, None]
    filled = touched.any(axis=1)
    at = np.where(filled, touched.argmax(axis=1), 0)
    opened = o[rows, at]
    fill = np.where(limit, np.minimum(opened, entry), np.maximum(opened, entry))

    exits = np.full((n, targets.shape[1]), np.nan)
    current = stop.copy()
    live = filled.copy()
    last_close = np.full(n, np.nan)
    for j in range(bars):
        on = live & (j >= at) & ~np.isnan(c[:, j])
        if not on.any():
            continue
        first = on & (j == at)
        last_close = np.where(on, c[:, j], last_close)
        left = np.isnan(exits) & on[:, None]
        got = np.zeros(n, bool)

        beyond = left & np.where(first, fill, o[:, j])[:, None].__ge__(targets)
        gapped = on & ~first & (o[:, j] <= current)               # opens beyond the stop: all out there
        exits = np.where(left & gapped[:, None], o[:, j][:, None], exits)
        beyond &= ~gapped[:, None]
        exits = np.where(beyond, np.where(first, fill, o[:, j])[:, None], exits)
        got |= beyond.any(axis=1)

        left = np.isnan(exits) & on[:, None]
        stopped = on & (l[:, j] <= current)
        exits = np.where(left & stopped[:, None], current[:, None], exits)
        best = np.where(first, c[:, j], h[:, j])                  # entry bar: only a close beyond counts
        reached = left & ~stopped[:, None] & (best[:, None] >= targets)
        exits = np.where(reached, targets, exits)
        got |= reached.any(axis=1)

        timed = on & (j == at + max_hold)
        exits = np.where(np.isnan(exits) & timed[:, None], c[:, j][:, None], exits)
        current = np.where(got, fill, current)
        live &= np.isnan(exits).any(axis=1)
    exits = np.where(np.isnan(exits), last_close[:, None], exits)
    # costs are a % of the fill price itself (fill is negative for a mirrored short)
    r = (exits.mean(axis=1) - fill - cost_pct / 100 * np.abs(fill)) / risk
    return np.where(filled, r, np.nan)


# ---- prices ----------------------------------------------------------------------------------

class Panel:
    """Price arrays (sessions x stocks) from ATR_WARMUP bars before the first signal day on."""

    def __init__(self, store, symbols, first_day: str, min_price: float, min_turnover_cr: float, min_bars: int):
        days = store.load(MASTER_INDEX).index
        start = max(0, int(days.searchsorted(pd.Timestamp(first_day))) - ATR_WARMUP)
        self.days = days[start:]
        self.symbols: list[str] = []
        parts: dict[str, list[np.ndarray]] = {k: [] for k in (*FIELDS, "atr", "pool")}
        for symbol in symbols:
            try:
                df = store.load(symbol)
            except (FileNotFoundError, ValueError):
                continue
            count = pd.Series(np.arange(1, len(df) + 1), index=df.index)
            tail = df[df.index >= self.days[0]]
            if tail.empty:
                continue
            before = tail["close"].shift(1)
            spread = pd.concat([tail["high"] - tail["low"], (tail["high"] - before).abs(),
                                (tail["low"] - before).abs()], axis=1).max(axis=1)
            atr = spread.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
            turnover = (tail["close"] * tail["volume"]).rolling(TURNOVER_DAYS, min_periods=TURNOVER_DAYS).mean()
            pool = ((tail["close"] >= min_price) & (turnover >= min_turnover_cr * CRORE)
                    & (count.loc[tail.index] >= min_bars))
            self.symbols.append(journal.bare(symbol))
            for name in FIELDS:
                parts[name].append(tail[name].reindex(self.days).to_numpy(float))
            parts["atr"].append(atr.reindex(self.days).to_numpy(float))
            parts["pool"].append(pool.reindex(self.days, fill_value=False).to_numpy(bool))
        self.a = {k: np.column_stack(v) if v else np.empty((len(self.days), 0)) for k, v in parts.items()}
        self.column = {s: i for i, s in enumerate(self.symbols)}
        self.row = {d.date().isoformat(): i for i, d in enumerate(self.days)}


def own_atr(row: dict, store, panel: Panel) -> float:
    """ATR(14) / close of the trade's own stock on its signal day (a ratio: no price basis)."""
    t, k = panel.row.get(row["signal_date"]), panel.column.get(journal.bare(row["symbol"]))
    if t is None or k is None:
        return float("nan")
    return float(panel.a["atr"][t, k] / panel.a["close"][t, k])


def add_controls(df: pd.DataFrame, store, pool: list[str], min_price: float = 50, min_turnover_cr: float = 5,
                 min_bars: int = 250, expiry_bars: int = journal.EXPIRY_BARS,
                 per_trade: int = PER_TRADE) -> pd.DataFrame:
    """The filled, valid rows of ``df`` (journal.frame) with control (average R NOW of the
    controls), n_control and excess. Rows whose controls cannot be built get NaN."""
    rows = df[(df["invalid"] != "true") & (df["fill_date"] != "") & df["r_now"].notna()].copy()
    rows["control"], rows["n_control"], rows["excess"] = np.nan, 0, np.nan
    if rows.empty:
        return rows
    panel = Panel(store, list(dict.fromkeys([*pool, *rows["symbol"]])), rows["signal_date"].min(),
                  min_price, min_turnover_cr, min_bars)
    a, sessions = panel.a, len(panel.days)
    bars = (~np.isnan(a["close"])).sum(axis=1)
    normal = bars >= bars.max() / 2                                # not a day the store has a hole on
    in_pool = np.array([s in {journal.bare(x) for x in pool} for s in panel.symbols], bool)
    horizon = expiry_bars + journal.MAX_HOLD
    orders: list[dict] = []
    for index, r in rows.iterrows():
        t, ratio = panel.row.get(r["signal_date"]), own_atr(r, store, panel)
        close, entry, stop = (journal._num(r[k]) for k in ("close", "entry", "stop"))
        if t is None or t + 1 >= sessions or not ratio > 0 or not close > 0:
            continue
        unit = ratio * close                                       # one ATR of this stock, logged rupees
        k = panel.column.get(journal.bare(r["symbol"]))
        # the controls are valued on the same day as the trade: its stock's last stored bar
        last = int(np.flatnonzero(~np.isnan(a["close"][:, k]))[-1])
        end = min(t + horizon, last)
        if end <= t:
            continue
        ok = a["pool"][t] & in_pool & (a["atr"][t] > 0) & ~np.isnan(a["close"][t:end + 1][normal[t:end + 1]]).any(axis=0)
        ok[k] = False
        choices = np.flatnonzero(ok)
        if len(choices) < MIN_CONTROLS:
            continue
        rng = np.random.default_rng(zlib.crc32("|".join(journal.key(r)).encode()))
        pick = rng.choice(choices, size=min(per_trade, len(choices)), replace=False)
        base, atr = a["close"][t, pick], a["atr"][t, pick]
        orders.append({
            "index": index, "t": t, "end": end, "pick": pick, "d": 1.0 if r["side"] == "BUY" else -1.0,
            "entry": base + (entry - close) / unit * atr, "stop": base + (stop - close) / unit * atr,
            "targets": np.column_stack([base + (journal._num(r[x]) - close) / unit * atr
                                        for x in ("t1", "t2", "t3")]),
            "expiry": min(int(r["expiry"] or expiry_bars), expiry_bars),
            "limit": journal.order_of(r) == "limit"})
    batch, size = [], 0
    for n, order in enumerate(orders):
        batch.append(order)
        size += len(order["pick"])
        if size < CHUNK and n < len(orders) - 1:
            continue
        for index, value, count in _run(batch, a, horizon):
            if count >= MIN_CONTROLS:
                rows.loc[index, ["control", "n_control"]] = value, count
        batch, size = [], 0
    rows["excess"] = rows["r_now"] - rows["control"]
    return rows


def _run(batch: list[dict], a: dict, horizon: int):
    sizes = np.array([len(x["pick"]) for x in batch])
    pick = np.concatenate([x["pick"] for x in batch])
    first = np.repeat([x["t"] + 1 for x in batch], sizes)
    days = first[:, None] + np.arange(horizon)[None, :]
    inside = days <= np.repeat([x["end"] for x in batch], sizes)[:, None]
    days = np.minimum(days, len(a["close"]) - 1)
    o, h, l, c = (np.where(inside, a[k][days, pick[:, None]], np.nan) for k in FIELDS)
    r = simulate_many(np.repeat([x["d"] for x in batch], sizes), np.concatenate([x["entry"] for x in batch]),
                      np.concatenate([x["stop"] for x in batch]), np.concatenate([x["targets"] for x in batch]),
                      np.repeat([x["expiry"] for x in batch], sizes), np.repeat([x["limit"] for x in batch], sizes),
                      o, h, l, c)
    for x, part in zip(batch, np.split(r, np.cumsum(sizes)[:-1])):
        good = part[~np.isnan(part)]
        yield x["index"], (float(good.mean()) if len(good) else np.nan), len(good)


# ---- statistics --------------------------------------------------------------------------------

def block_stat(values: pd.Series, days: pd.Series) -> tuple[float, int, int]:
    """(t of the complete blocks of BLOCK_DAYS signal days, number of blocks, number of days)."""
    daily = values.groupby(days).mean().sort_index().to_numpy(float)
    blocks = len(daily) // BLOCK_DAYS
    if blocks < 2:
        return float("nan"), blocks, len(daily)
    x = daily[:blocks * BLOCK_DAYS].reshape(blocks, BLOCK_DAYS).mean(axis=1)
    spread = x.std(ddof=1)
    return float(x.mean() / (spread / np.sqrt(blocks))) if spread > 1e-9 else float("nan"), blocks, len(daily)


def critical_t(blocks: int) -> float:
    """|t| of ``blocks`` averages that is as rare by luck as 3 standard errors of a normal: 5.5 for
    6 blocks, 3.9 for 12 (Cornish-Fisher expansion of the Student-t quantile, 5+ degrees of freedom)."""
    z, v = 3.0, blocks - 1
    return (z + (z**3 + z) / (4 * v) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * v**2)
            + (3 * z**7 + 19 * z**5 + 17 * z**3 - 15 * z) / (384 * v**3)
            + (79 * z**9 + 776 * z**7 + 1482 * z**5 - 1920 * z**3 - 945 * z) / (92160 * v**4))


def verdict(trades: int, days: int, span: int, t: float) -> str:
    if trades < MIN_TRADES or days < MIN_DAYS or span < journal.MIN_DAYS or pd.isna(t):
        return "too early"
    if abs(t) < critical_t(days // BLOCK_DAYS):
        return "no edge shown"
    return "better than chance" if t > 0 else "worse than chance"


def group_line(name: str, g: pd.DataFrame) -> dict:
    x = g[g["excess"].notna()]
    t, _, days = block_stat(x["excess"], x["signal_date"])
    span = ((pd.Timestamp(x["signal_date"].max()) - pd.Timestamp(x["signal_date"].min())).days if len(x) else 0)
    return {"group": name, "trades": len(x), "open": int((x["status"] == "open").sum()), "r_now": x["r_now"].mean(),
            "control": x["control"].mean(), "excess": x["excess"].mean(), "days": days, "t": t,
            "verdict": verdict(len(x), days, span, t)}


def table(scored: pd.DataFrame, watch=(), plans=()) -> list[dict]:
    """One group_line per journal module, watch list, side and your own takes / skips."""
    out = [group_line(name, g) for name, g in journal.module_rows(scored, watch, plans)]
    picks = scored[~scored["kind"].isin([journal.RANDOM, journal.PLAN])]
    for name, g in (("  buys", picks[picks["side"] == "BUY"]), ("  sells", picks[picks["side"] == "SELL"]),
                    ("your takes", picks[picks["my_take"] == "take"]),
                    ("your skips", picks[picks["my_take"] == "skip"])):
        out.append(group_line(name, g))
    return [x for x in out if x["trades"]]


def lines(rows: list[dict]) -> list[str]:
    head = ["GROUP", "TRADES", "OPEN", "R NOW", "SAME BET, RANDOM STOCKS", "EXCESS", "DAYS", "T", "VERDICT"]
    body = [[x["group"], f"{x['trades']:,}", f"{x['open']:,}", journal._signed(x["r_now"]),
             journal._signed(x["control"]), journal._signed(x["excess"]), str(x["days"]),
             journal._signed(x["t"], 1) if x["days"] >= MIN_DAYS else "-", x["verdict"]] for x in rows]
    grid = [head, *body]
    widths = [max(len(r[i]) for r in grid) for i in range(len(head))]
    left = {0, len(head) - 1}
    text = ["  ".join(c.ljust(widths[i]) if i in left else c.rjust(widths[i]) for i, c in enumerate(r)).rstrip()
            for r in grid]
    return [text[0], "  ".join("-" * w for w in widths), *text[1:]]


NOTE = (f"Every filled trade, open ones valued at the last close. EXCESS = R NOW minus the same order on up to "
        f"{PER_TRADE} random liquid\nstocks the same day (same side, entry, stop and targets in ATRs): what the stock "
        f"picking added, the market taken out.\nVERDICT needs {MIN_TRADES}+ trades on {MIN_DAYS}+ signal days (about "
        "half a year), then a T that luck gives once in 370 tries.\nWith a dozen groups and a new look every month, "
        "luck will still fool one now and then: trust only a verdict that lasts.")


def build(df: pd.DataFrame, store, pool: list[str], watch=(), plans=(), **filters) -> str:
    """The SCORECARD block of `pa journal`."""
    scored = add_controls(df, store, pool, **filters)
    if not scored["excess"].notna().any():
        return "SCORECARD: no filled trades to compare yet."
    day, missing = store.load(MASTER_INDEX).index[-1].date(), int(scored["excess"].isna().sum())
    return "\n".join([f"SCORECARD: did the scanner pick better stocks than chance?  (prices up to {day})",
                      *lines(table(scored, watch, plans)), NOTE,
                      *([f"{missing:,} of {len(scored):,} filled trades are left out: too few comparable stocks, or no "
                         "bars for the signal day."] if missing else [])])
