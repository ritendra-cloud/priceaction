"""Edge research: do Brooks' context filters make any setup beat random entries?

Research only: nothing here changes the scanner. Run:

    python -m pa_scanner.research            # TRAIN ablation, candidates, TEST once
    python -m pa_scanner.research --holdout  # the final HOLDOUT check (run once)

PRE-REGISTERED DESIGN (written before any result was looked at)
----------------------------------------------------------------
Data: today's Nifty 500 members, cleaned daily bars (store.load), costs 0.1%
round trip. Splits by SIGNAL date: TRAIN 2017-2021, TEST 2022-2024,
HOLDOUT 2025-now. Trades whose exit falls in the next split still count in
the split of their signal.

Baseline: random signal bars, 5% of each stock's bars after bar 60 (seed
20261205 + symbol), each traded long (buy stop above the bar, stop below it)
and short (mirror), with the same three exits. Unfiltered random entries per
direction, exit and split are THE baseline. "Random with the same filters"
is shown for information only and is never used for selection.

Filters, computed at the signal bar from bars up to and including it:
  F1 market always-in: ^NSEI always_in == direction and ^NSEI close on that
     side of its 20 EMA (index value of the same date, or the last before it).
  F2 strong stock trend: >= 15 of the last 20 closes on that side of the EMA,
     ema_slope (EMA now minus 5 bars ago) in the trade direction, and the
     20-bar high (low for shorts) made within the last 10 bars.
  F3 not barbwire: mean over the last 10 bars of overlap(bar, previous bar)
     / bar range < 0.60 (a zero-range bar counts as full overlap).
  F4 signal-bar quality: close beyond open in the trade direction, close in
     the top 25% of the range (bottom 25% for shorts), body >= 40% of range,
     range <= 1.5 x ATR.
  F5 location (pullback setups only: h2/l2, h1/l1, db/dt flags, ma_gap):
     long: |signal-bar low - EMA| <= 0.5 ATR; short: |high - EMA| <= 0.5 ATR.
     Not applicable to wedges and failed breakouts.
  F6 relative strength: stock 60-bar return above ^NSEI's (longs), below
     (shorts).
Filter sets: none, each filter alone, F1+F2+F4, all (F5 left out where n/a)
= 9 per setup (8 for reversal setups). Exits:
  E1 scalp: stop beyond the signal bar, target 1R, max hold 20.
  E2 swing: stop beyond the signal bar, target 2R, max hold 20.
  E3 swing stop: stop one tick beyond the pullback extreme (lowest low from
     the highest high of the 20 bars before the signal bar up to the signal
     bar; mirror for shorts), target T3 (engine.targets measured move; 3R of
     the wider risk if T3 is not beyond the fill), max hold 30.
Grid: 12 setups x 3 exits x up to 9 filter sets = 312 TRAIN cells.

Selection on TRAIN (mechanical):
  qualifying cell: >= 250 trades, avg R >= +0.08, PF >= 1.15 and avg R at
  least 0.05 above the baseline (same direction, exit, split);
  per setup x exit: among qualifying cells, the one with the FEWEST filters
  whose excess is within 0.02 R of that setup x exit's best (ties: higher
  excess); then the top 6 of those by excess = candidates.
TEST (looked at once per candidate) PASS: >= 150 trades, avg R >= +0.08,
  PF >= 1.15, avg R > 0 in at least 2 of 2022/2023/2024, and avg R >= the
  TEST baseline + 0.05.
HOLDOUT (once, TEST-passing candidates only): enabled only if avg R > 0.
"""

from __future__ import annotations

import argparse
import json
import logging
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.config import save_validation, validation_disabled
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import load_universe
from pa_scanner.engine.backtest import simulate
from pa_scanner.engine.bars import prepare
from pa_scanner.engine.setups import SETUPS, find_signals
from pa_scanner.engine.targets import compute_targets

LOGGER = logging.getLogger(__name__)
OUT = PROJECT_ROOT / "output"

SPLITS = {
    "TRAIN": (pd.Timestamp("2017-01-01"), pd.Timestamp("2021-12-31")),
    "TEST": (pd.Timestamp("2022-01-01"), pd.Timestamp("2024-12-31")),
    "HOLDOUT": (pd.Timestamp("2025-01-01"), pd.Timestamp("2100-01-01")),
}
TEST_YEARS = (2022, 2023, 2024)
COST_PCT = 0.1
TICK = 0.05
MIN_BARS = 250
FIRST_BAR = 60                     # F6 needs 60 bars of history
RANDOM_SHARE = 0.05
SEED = 20261205
FILTERS = ("F1", "F2", "F3", "F4", "F5", "F6")
PULLBACK = {"h2_bull", "l2_bear", "h1_strong", "l1_strong", "db_bull_flag", "dt_bear_flag",
            "ma_gap_bull", "ma_gap_bear"}
EXITS = {"E1": dict(target_r=1.0, max_hold=20), "E2": dict(target_r=2.0, max_hold=20),
         "E3": dict(target_r=3.0, max_hold=30)}
RANDOM = "random"

# selection / pass rules (see module docstring)
TRAIN_MIN_TRADES, MIN_AVG_R, MIN_PF, MIN_EXCESS, SIMILAR_R, MAX_CANDIDATES = 250, 0.08, 1.15, 0.05, 0.02, 6
TEST_MIN_TRADES, TEST_MIN_POSITIVE_YEARS = 150, 2


def filter_sets(setup: str) -> list[tuple[str, ...]]:
    singles = [(f,) for f in FILTERS if f != "F5" or setup in PULLBACK or setup == RANDOM]
    every = tuple(f for f in FILTERS if f != "F5" or setup in PULLBACK)
    return [(), *singles, ("F1", "F2", "F4"), every]


# ---- filters ----------------------------------------------------------------------

def index_context(store: DailyStore) -> pd.DataFrame:
    p = prepare(store.load("^NSEI"))
    return pd.DataFrame({"idx_close": p["close"], "idx_ema": p["ema"], "idx_always_in": p["always_in"],
                         "idx_ret60": p["close"] / p["close"].shift(60) - 1})


def compute_filters(p: pd.DataFrame, ctx: pd.DataFrame) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """{filter: (long flags, short flags)} per bar of a prepared frame; causal."""
    o, h, l, c = (p[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    ema, atr, slope = p["ema"].to_numpy(float), p["atr"].to_numpy(float), p["ema_slope"].to_numpy(float)
    rng = h - l
    m = ctx.reindex(p.index, method="ffill")
    ia, ic, ie = m["idx_always_in"].to_numpy(float), m["idx_close"].to_numpy(float), m["idx_ema"].to_numpy(float)

    def roll(x, n, fn):
        return getattr(pd.Series(x).rolling(n, min_periods=n), fn)().to_numpy()

    with np.errstate(invalid="ignore", divide="ignore"):
        f1 = (ia == 1) & (ic > ie), (ia == -1) & (ic < ie)
        above, below = roll((c > ema).astype(float), 20, "sum"), roll((c < ema).astype(float), 20, "sum")
        new_high = roll(h, 10, "max") >= roll(h, 20, "max")
        new_low = roll(l, 10, "min") <= roll(l, 20, "min")
        f2 = (above >= 15) & (slope > 0) & new_high, (below >= 15) & (slope < 0) & new_low
        prev_h, prev_l = np.r_[np.nan, h[:-1]], np.r_[np.nan, l[:-1]]
        overlap = np.clip(np.minimum(h, prev_h) - np.maximum(l, prev_l), 0, None)
        share = np.where(rng > 0, overlap / np.where(rng > 0, rng, 1), 1.0)
        tight = roll(share, 10, "mean") < 0.60
        f3 = tight, tight
        close_pos = np.where(rng > 0, (c - l) / np.where(rng > 0, rng, 1), 0.5)
        body = np.where(rng > 0, np.abs(c - o) / np.where(rng > 0, rng, 1), 0)
        calm = (body >= 0.4) & (rng <= 1.5 * atr)
        f4 = (c > o) & (close_pos >= 0.75) & calm, (c < o) & (close_pos <= 0.25) & calm
        f5 = np.abs(l - ema) <= 0.5 * atr, np.abs(h - ema) <= 0.5 * atr
        ret60 = c / np.r_[np.full(60, np.nan), c[:-60]] - 1
        iret = m["idx_ret60"].to_numpy(float)
        f6 = ret60 > iret, ret60 < iret
    return {"F1": f1, "F2": f2, "F3": f3, "F4": f4, "F5": f5, "F6": f6}


# ---- trades --------------------------------------------------------------------------

def swing_stop(high: np.ndarray, low: np.ndarray, i: int, direction: int) -> float:
    """E3 stop: one tick beyond the pullback extreme (see module docstring)."""
    start = max(0, i - 20)
    if direction > 0:
        window = high[start:i]
        at = start + len(window) - 1 - int(np.argmax(window[::-1])) if len(window) else i
        return float(low[at:i + 1].min() - TICK)
    window = low[start:i]
    at = start + len(window) - 1 - int(np.argmin(window[::-1])) if len(window) else i
    return float(high[at:i + 1].max() + TICK)


def random_signals(p: pd.DataFrame, symbol: str) -> pd.DataFrame:
    rng = np.random.default_rng([SEED, zlib.crc32(symbol.encode())])
    bars = np.arange(FIRST_BAR, len(p) - 1)
    pick = np.sort(rng.choice(bars, size=max(1, int(len(bars) * RANDOM_SHARE)), replace=False))
    h, l = p["high"].to_numpy(float), p["low"].to_numpy(float)
    rows = []
    for i in pick:
        rows.append(dict(bar=int(i), date=p.index[i], setup=RANDOM, direction=1,
                         entry=h[i] + TICK, stop=l[i] - TICK, expiry=1))
        rows.append(dict(bar=int(i), date=p.index[i], setup=RANDOM, direction=-1,
                         entry=l[i] - TICK, stop=h[i] + TICK, expiry=1))
    return pd.DataFrame(rows)


def symbol_trades(store: DailyStore, symbol: str, ctx: pd.DataFrame) -> pd.DataFrame:
    df = store.load(symbol)
    if len(df) < MIN_BARS:
        return pd.DataFrame()
    p = prepare(df)
    sig = find_signals(p, tick=TICK, prepared=True)
    sig = pd.concat([sig[sig["bar"] >= FIRST_BAR], random_signals(p, symbol)], ignore_index=True)
    sig = sig[sig["bar"] < len(p) - 1].reset_index(drop=True)
    if sig.empty:
        return pd.DataFrame()
    flags = compute_filters(p, ctx)
    h, l = p["high"].to_numpy(float), p["low"].to_numpy(float)

    e3 = sig.copy()
    e3["stop"] = [swing_stop(h, l, int(b), int(d)) for b, d in zip(e3["bar"], e3["direction"])]
    e3["target_price"] = [compute_targets(p, s, TICK)["t3"] for s in e3.itertuples(index=False)]

    frames = []
    for name, rules in EXITS.items():
        trades = simulate(df, e3 if name == "E3" else sig, cost_pct=COST_PCT, **rules)
        if trades.empty:
            continue
        bar, long = trades["signal_bar"].to_numpy(), trades["direction"].to_numpy() > 0
        out = trades[["setup", "direction", "signal_date", "r"]].assign(symbol=symbol, exit=name)
        for f, (fl, fs) in flags.items():
            out[f] = np.where(long, fl[bar], fs[bar])
        frames.append(out)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def collect(symbols: list[str], store: DailyStore) -> pd.DataFrame:
    ctx = index_context(store)
    frames = []
    for n, symbol in enumerate(symbols, 1):
        try:
            frames.append(symbol_trades(store, symbol, ctx))
        except FileNotFoundError:
            continue
        except Exception as exc:
            LOGGER.warning("%s failed: %s", symbol, exc)
        if n % 50 == 0:
            LOGGER.info("%d/%d symbols", n, len(symbols))
    t = pd.concat(frames, ignore_index=True)
    t["split"] = pd.cut(t["signal_date"], bins=[SPLITS["TRAIN"][0] - pd.Timedelta(days=1), SPLITS["TRAIN"][1],
                                               SPLITS["TEST"][1], SPLITS["HOLDOUT"][1]],
                        labels=list(SPLITS)).astype(str)
    return t


# ---- statistics --------------------------------------------------------------------------

def stats(r: pd.Series) -> dict:
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    return {"trades": int(len(r)), "win": float((r > 0).mean()) if len(r) else np.nan,
            "avg_r": float(r.mean()) if len(r) else np.nan,
            "pf": float(gains / losses) if losses > 0 else np.nan}


def select(t: pd.DataFrame, filters: tuple[str, ...]) -> pd.Series:
    mask = pd.Series(True, index=t.index)
    for f in filters:
        mask &= t[f].astype(bool)
    return mask


def baselines(t: pd.DataFrame) -> dict[tuple[str, str, int], float]:
    rnd = t[t["setup"] == RANDOM]
    return {(s, e, d): g["r"].mean() for (s, e, d), g in rnd.groupby(["split", "exit", "direction"])}


def direction_of(setup: str) -> int:
    return 1 if setup in {"h2_bull", "h1_strong", "wedge_bottom", "db_bull_flag", "failed_bo_long",
                          "ma_gap_bull"} else -1


def ablation(t: pd.DataFrame, split: str = "TRAIN") -> pd.DataFrame:
    part = t[t["split"] == split]
    base = baselines(t)
    rows = []
    for setup in SETUPS:
        d = direction_of(setup)
        rnd_all = part[(part["setup"] == RANDOM) & (part["direction"] == d)]
        for exit_name in EXITS:
            mine = part[(part["setup"] == setup) & (part["exit"] == exit_name)]
            rnd = rnd_all[rnd_all["exit"] == exit_name]
            for fs in filter_sets(setup):
                s = stats(mine.loc[select(mine, fs), "r"])
                ctrl = rnd.loc[select(rnd, fs), "r"]
                rows.append({"setup": setup, "exit": exit_name, "filters": "+".join(fs) or "none",
                             "n_filters": len(fs), **s,
                             "excess": s["avg_r"] - base[(split, exit_name, d)],
                             "random_same_filters": ctrl.mean() if len(ctrl) else np.nan})
    return pd.DataFrame(rows)


def pick_candidates(train: pd.DataFrame) -> pd.DataFrame:
    q = train[(train.trades >= TRAIN_MIN_TRADES) & (train.avg_r >= MIN_AVG_R) & (train.pf >= MIN_PF)
              & (train.excess >= MIN_EXCESS)]
    picks = []
    for _, g in q.groupby(["setup", "exit"]):
        close = g[g.excess >= g.excess.max() - SIMILAR_R]
        picks.append(close.sort_values(["n_filters", "excess"], ascending=[True, False]).iloc[0])
    if not picks:
        return train.iloc[0:0]
    return pd.DataFrame(picks).sort_values("excess", ascending=False).head(MAX_CANDIDATES).reset_index(drop=True)


def clustering(r: pd.Series, dates: pd.Series) -> dict:
    per_day = r.groupby(dates)
    day_mean = per_day.mean()
    counts = per_day.size()
    t_stat = day_mean.mean() / (day_mean.std(ddof=1) / np.sqrt(len(day_mean))) if len(day_mean) > 1 else np.nan
    return {"signal_days": int(len(counts)), "trades_per_day": float(counts.mean()), "max_per_day": int(counts.max()),
            "share_on_busy_days": float(counts[counts >= 5].sum() / counts.sum()),
            "day_clustered_t": float(t_stat)}


def evaluate(t: pd.DataFrame, cands: pd.DataFrame, split: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    part = t[t["split"] == split]
    base = baselines(t)
    rows, years = [], []
    for c in cands.itertuples(index=False):
        fs = tuple(f for f in c.filters.split("+") if f != "none")
        mine = part[(part["setup"] == c.setup) & (part["exit"] == c.exit)]
        mine = mine[select(mine, fs)]
        s = stats(mine["r"])
        b = base[(split, c.exit, direction_of(c.setup))]
        per_year = {y: stats(g["r"]) for y, g in mine.groupby(mine["signal_date"].dt.year)}
        for y, ys in per_year.items():
            years.append({"setup": c.setup, "filters": c.filters, "exit": c.exit, "year": y, **ys})
        positive_years = sum(per_year.get(y, {"avg_r": -1})["avg_r"] > 0 for y in TEST_YEARS)
        row = {"setup": c.setup, "filters": c.filters, "exit": c.exit, **s, "baseline": b,
               "excess": s["avg_r"] - b, **clustering(mine["r"], mine["signal_date"])}
        if split == "TEST":
            checks = {"trades>=150": s["trades"] >= TEST_MIN_TRADES, "avgR>=0.08": s["avg_r"] >= MIN_AVG_R,
                      "PF>=1.15": s["pf"] >= MIN_PF, "2of3 years>0": positive_years >= TEST_MIN_POSITIVE_YEARS,
                      "excess>=0.05": s["avg_r"] - b >= MIN_EXCESS}
            row.update(positive_years=positive_years, failed=", ".join(k for k, v in checks.items() if not v),
                       result="PASS" if all(checks.values()) else "FAIL")
        else:
            row.update(result="ENABLE" if s["avg_r"] > 0 else "REJECT")
        rows.append(row)
    return pd.DataFrame(rows), pd.DataFrame(years)


def run(holdout: bool = False, universe: str = "nifty500") -> dict:
    store = DailyStore()
    cache = OUT / "edge_research_trades.parquet"
    if cache.exists():
        t = pd.read_parquet(cache)
    else:
        t = collect(load_universe(universe), store)
        OUT.mkdir(exist_ok=True)
        t.to_parquet(cache)
    train = ablation(t, "TRAIN")
    cands = pick_candidates(train)
    result = {"trades": t, "train": train, "candidates": cands}
    test, test_years = evaluate(t, cands, "TEST") if len(cands) else (pd.DataFrame(), pd.DataFrame())
    result.update(test=test, test_years=test_years)
    if holdout and len(test) and (test["result"] == "PASS").any():
        passing = cands[test["result"].eq("PASS").to_numpy()]
        hold, hold_years = evaluate(t, passing, "HOLDOUT")
        result.update(holdout=hold, holdout_years=hold_years)
    return result


def save_configs(enabled: list[dict], path: Path = OUT / "validation.json") -> Path:
    """Add the research result to validation.json; the scanner's disabled list is unchanged."""
    current = json.loads(path.read_text()) if path.exists() else {"disabled": validation_disabled()}
    extra = {k: v for k, v in current.items() if k not in ("disabled",)}
    extra["configs"] = enabled
    extra["configs_note"] = ("Edge research (output/edge_research.md). Not used by the scanner until "
                             "approved; entries are setup + filters + exit.")
    return save_validation(current["disabled"], path, **extra)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Context-filter edge research (see module docstring).")
    parser.add_argument("--holdout", action="store_true", help="also run the final HOLDOUT check")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    r = run(holdout=args.holdout)
    pd.set_option("display.width", 250)
    print(r["candidates"].round(3).to_string(index=False))
    if len(r["test"]):
        print(r["test"].round(3).to_string(index=False))


if __name__ == "__main__":
    main()
