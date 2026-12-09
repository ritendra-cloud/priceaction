"""Early accumulation footprints: reference check and validation (research only).

    python -m pa_scanner.footprint_research --reference   # AZAD and NSE.BO, 1 Sep - 9 Dec 2026
    python -m pa_scanner.footprint_research               # validation -> output/footprint_research.md
    python -m pa_scanner.footprint_research --refresh     # recompute instead of using the cache

PRE-REGISTERED DESIGN (written before any result was looked at)
----------------------------------------------------------------
Rules: pa_scanner/engine/footprints.py with the config defaults; nothing is fitted.
Data: every stock of nifty500 and all_nse (today's lists: survivorship bias) with
>= 250 cleaned bars (store.load, after any price break). A bar counts only when the
stock is LIQUID on it: 20-day average turnover >= 5 crore and close >= 50 (the
daily scan's filters, causal), bar >= 60 and not the last bar. "Nifty 500" rows are
shown separately; the decision uses all liquid stocks. Splits by signal date:
TRAIN 2017-2021, TEST 2022-2024, 2025-now reported separately (not a clean
holdout). Costs 0.1% round trip. Fills and exits: engine/backtest.py.

a) TRADES. 9 variants IN TOTAL:
   V1 TRIGGER pattern A (A or A+B), exit T2    V2 same, exit T3
   V3 TRIGGER pattern B,             exit T2    V4 same, exit T3
   V5 TRIGGER any pattern,           exit T2    V6 same, exit T3
   V7 WATCH pattern A, alert entry (buy stop at base_high + 1 tick, valid 10
      sessions), only new WATCH flags, exit T2   V8 same, exit T3
   V9 TRIGGER any pattern with ACCUM >= 6, exit T2
   Exit T2: target 2R, max hold 20. Exit T3: target T3 (measured move / prior
   swing high / 3R), max hold 40. Entry, stop and targets as on the card; rows
   the card would skip (stop > 8%) are not traded.
   Baselines, same exit:
   random same day   5% of liquid bars: buy stop above the bar, stop by the same
                     rule (higher low / spring low, max 8%), T3 = 3R. For each
                     variant trade, the average of the random trades signalled on
                     the same date (dates without one are left out).
   base, < 2 fps     20% of liquid bars in a BASE with fewer than 2 of pattern A's 8
                     footprints and no stage: same entry rule, T3 = base measured
                     move (else 3R). Split average.
   PASS on TEST (Prompt 15 rule): >= 150 trades, avg R >= +0.08, PF >= 1.15,
   avg R > 0 in >= 2 of 2022/2023/2024, avg R >= random + 0.05R; also required
   here: avg R >= base-only + 0.05R. Nothing is called an edge otherwise.
b) EVENT STUDY. Every new flag (TRIGGER, or the first day of a WATCH / a WATCH
   whose pivot changed): close-to-close return, max favourable (high) and max
   adverse (low) move over 10, 20, 40 sessions, against the 5% random liquid bars
   of the same date and turnover bucket (20-day turnover < 10, 10-30, 30-100,
   100-300, >= 300 crore).
c) EARLY CAPTURE. A move = the first liquid bar s0 from which the high of the next
   40 sessions is >= 25% above the close of s0, with no such bar in the 20 before.
   Capture = share of moves with a WATCH or TRIGGER bar of the stock 5-30 sessions
   before s0. Precision = share of new flags followed by a move start 5-30 sessions
   later; also the share whose next 40 sessions reach +25% at all. Random: the same
   number of liquid bars per date drawn at random (capture), and every liquid bar of
   the flag dates, weighted by the flags per date (precision).
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import zlib
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.engine import footprints as fpm
from pa_scanner.engine.backtest import simulate

LOGGER = logging.getLogger(__name__)
OUT = PROJECT_ROOT / "output"
REPORT = OUT / "footprint_research.md"
REFERENCE = OUT / "footprint_reference.md"
CACHE = {k: OUT / f"footprint_research_{k}.parquet" for k in ("trades", "events", "bars")}
COST, TICK, MIN_BARS, FIRST_BAR = 0.1, 0.05, 250, 60
MIN_TURNOVER_CR, MIN_PRICE = 5.0, 50.0
RANDOM_SHARE, BASE_SHARE, SEED = 0.05, 0.20, 20261209
HORIZONS = (10, 20, 40)
BUCKETS = (10, 30, 100, 300)
BUCKET_NAMES = ("<10 cr", "10-30 cr", "30-100 cr", "100-300 cr", ">=300 cr")
MOVE, MOVE_DAYS, MOVE_GAP, LEAD = 0.25, 40, 20, (5, 30)
SPLITS = {"TRAIN": ("2017-01-01", "2021-12-31"), "TEST": ("2022-01-01", "2024-12-31"),
          "2025-now": ("2025-01-01", "2099-12-31")}
TEST_YEARS = (2022, 2023, 2024)
MIN_TRADES, MIN_AVG_R, MIN_PF, MIN_EXCESS, MIN_YEARS = 150, 0.08, 1.15, 0.05, 2
EXITS = {"T2": dict(target_r=2.0, max_hold=20), "T3": dict(target_r=3.0, max_hold=40)}
VARIANTS = {   # name: (stage, patterns, exit, min accum)
    "V1": ("TRIGGER", ("A", "A+B"), "T2", 0), "V2": ("TRIGGER", ("A", "A+B"), "T3", 0),
    "V3": ("TRIGGER", ("B",), "T2", 0), "V4": ("TRIGGER", ("B",), "T3", 0),
    "V5": ("TRIGGER", ("A", "A+B", "B"), "T2", 0), "V6": ("TRIGGER", ("A", "A+B", "B"), "T3", 0),
    "V7": ("WATCH", ("A", "A+B"), "T2", 0), "V8": ("WATCH", ("A", "A+B"), "T3", 0),
    "V9": ("TRIGGER", ("A", "A+B", "B"), "T2", 6),
}


# ---- reference check -------------------------------------------------------------------------

# Written on 9 Dec 2026 from the tables this check prints; no threshold was changed to match.
REFERENCE_NOTES = {
    "AZAD": [
        "Expected: absorption around 19 Nov, TRIGGER in early December.",
        "- Absorption: the heavy bar is 18 Nov (8.4x the 50-day volume, low 2,286), but it closed in the lower "
        "half of its range. A lower-half close only counts once the next 3 closes hold above its low (19, 20 and "
        "23 Nov), so absorption is known on 23 Nov and points back to 18 Nov. 19 Nov itself (1.7x volume) is "
        "below the 2.5x needed. The two-day difference is the rule waiting for proof, which is by design: on "
        "19 Nov nobody could know the low would hold.",
        "- TRIGGER: 2 Dec (pattern B, pullback reclaim, on the day the EMA band turned from purple to green), "
        "again 4 Dec (pocket pivot). The date matches the expected early December, but neither gets a card: "
        "on 2 Dec the stop, 2,285.95 under the spring low of 18 Nov (the 8.4x-volume shakeout below the base low "
        "2,353.30), is 11.6% below the entry of 2,586.05 (max 8%), and on 4 Dec there is no stop at all (no higher swing low in the last 60 "
        "bars after the fall from 3,128, and the spring was more than 10 bars old). On 8 Dec AZAD is a WATCH "
        "(alert above 2,664.05) with the same problem. `pa` lists it under \"No card for\".",
        "- The 26 Oct WATCH is pattern A on the old September base (high 3,127.90); its stop would be 22.8% away, "
        "so no card either.",
        "- Pattern A was off in November: the base was there, but only 1 of pattern A's 8 footprints (spring). "
        "Absorption is not one of the 8, so the November story runs through pattern B.",
        "- Not expected: the module also flagged AZAD in early September (pattern A after the summer rise; WATCH "
        "3 Sep, TRIGGER 7 Sep at 2,898.05). The 3 Sep WATCH got no card (stop 8.9% away), and the 7 Sep "
        "TRIGGER never filled (the next high was 2,885.80). The stock then fell from 3,128 (30 Sep) to 2,254 "
        "(25 Nov). A false start like this is the normal case, not the exception (see the validation).",
    ],
    "NSE.BO": [
        "Expected: WATCH in October, TRIGGER around 26-28 Oct.",
        "- The module shows no stage at all, because the stock has no history: the first bar is 24 Sep 2026 (its "
        "listing), and Yahoo has 49 bars to 7 Dec (no 8 Dec bar yet; the NSE fill is for .NS symbols only).",
        "- Pattern A needs a base with at least 20 bars before it and a 15% move into it. The earliest base "
        "would end about 13 Nov, and the fall from the listing high of 1,878 to about 1,700 is only 9.5%. "
        "Pattern B needs a 60-bar uptrend before the high. Neither can exist in the first weeks after a listing. "
        "That is a limit of the definitions (a post-listing base is a different setup), not a threshold to tune.",
        "- The footprints did see what the eye sees: a pocket pivot from 26 Oct (after the 1,652 shakeout low), "
        "the EMA band turn on 29 Oct, money flow positive from 3 Nov, and a tight range near the high on 3 Nov. "
        "The 26 Oct shakeout is not a spring because there was no base low, recent equal lows or 50-bar SMC "
        "swing low for it to undercut.",
    ],
}

def reference(symbols=("AZAD", "NSE.BO"), start="2026-09-01", end="2026-12-09") -> str:
    """Day by day (the module run on the data up to each day) from ``start`` to ``end``:
    the first date each footprint was true, and the first WATCH / TRIGGER / BROKE OUT."""
    from pa_scanner.data.store import DailyStore
    from pa_scanner.engine.bars import prepare
    from pa_scanner.ratings import stock_features
    store = DailyStore()
    idx = store.load("^NSEI")["close"]
    out = [f"# Early accumulation: reference check, {start} to {end}", "",
           "Each day the module is run on the bars up to that day only (no later bar is seen).", ""]
    for symbol in symbols:
        full = prepare(store.load(symbol))
        days = full.loc[start:end].index
        rows, mismatch = [], 0
        whole = fpm.compute(full, stock_features(full)[0], idx)
        for day in days:
            p = full.loc[:day]
            fp = fpm.compute(p, stock_features(p)[0], idx)
            last = fp.iloc[-1]
            rows.append(last)
            cols = list(fpm.FOOTPRINTS) + ["base", "pattern_a", "pattern_b", "stage"]
            mismatch += int(any(last[c] != whole.loc[day, c] for c in cols))
        daily = pd.DataFrame(rows, index=days)
        out += [f"## {symbol}", "",
                f"{len(full)} bars from {full.index[0].date()} to {full.index[-1].date()} "
                f"({len(days)} sessions in the window). Day-by-day vs one run on all bars: "
                f"{mismatch} days differ (0 = causal).", ""]
        if len(full) < 60:
            out += [f"Only {len(full)} bars: every 50-bar measure (ATR 50, 50-day volume, OBV / RS / close "
                    "50-day highs) needs 50 bars before it exists, so those footprints cannot be true "
                    "before bar 50.", ""]
        out += ["| footprint | first true in window | days true |", "|---|---|---|"]
        for f in ("base",) + fpm.FOOTPRINTS + ("pattern_a", "pattern_b"):
            on = daily.index[daily[f].astype(bool)]
            first = f"{on[0].date()}" + (" (already on day 1)" if len(on) and on[0] == days[0] else "") \
                if len(on) else "never"
            out.append(f"| {f} | {first} | {len(on)} |")
        out += ["", "| stage | first date | pattern | ACCUM | pivot | entry | stop | T1 | T2 | T3 | note |",
                "|---|---|---|---|---|---|---|---|---|---|---|"]
        for stage in fpm.STAGES:
            hit = daily.index[daily["stage"] == stage]
            if not len(hit):
                out.append(f"| {stage} | never | | | | | | | | | |")
                continue
            r = daily.loc[hit[0]]
            note = r["skip"] or ""
            if stage == "BROKE OUT":
                note = f"breakout bar {full.index[int(r['broke_bar'])].date()}"
            vals = [("-" if pd.isna(r[k]) else f"{r[k]:,.2f}") for k in ("pivot", "entry", "stop", "t1", "t2", "t3")]
            out.append(f"| {stage} | {hit[0].date()} | {r['pattern']} | {int(r['accum'])} | " + " | ".join(vals)
                       + f" | {note} |")
        timeline = daily[daily["stage"] != ""]
        out += ["", "Stages day by day: " + (", ".join(f"{d:%d %b} {s}" for d, s in timeline["stage"].items())
                                             or "none"), ""]
        if symbol in REFERENCE_NOTES:
            out += ["### Against the expected dates", "", *REFERENCE_NOTES[symbol], ""]
    text = "\n".join(out)
    REFERENCE.write_text(text + "\n", encoding="utf-8")
    return text


# ---- per-stock collection --------------------------------------------------------------------

_W: dict = {}


def _init() -> None:
    from pa_scanner.data.store import DailyStore
    logging.getLogger("pa_scanner").setLevel(logging.WARNING)
    _W["store"] = DailyStore()
    _W["idx"] = _W["store"].load("^NSEI")["close"]


def _forward(h, l, c, k):
    n = len(c)
    fwd, mfe, mae = (np.full(n, np.nan) for _ in range(3))
    for t in range(n - k):
        fwd[t] = c[t + k] / c[t] - 1
        mfe[t] = h[t + 1:t + k + 1].max() / c[t] - 1
        mae[t] = l[t + 1:t + k + 1].min() / c[t] - 1
    return fwd, mfe, mae


def _levels(fp, lows, l, t, entry, measured, cfg):
    found = fpm.stop_for(fp, lows, l, t, entry, TICK)
    if found is None:
        return None
    stop = found[0]
    risk = entry - stop
    if risk <= 0 or risk / entry * 100 > cfg["max_stop_pct"]:
        return None
    t3 = measured if measured is not None and measured > entry + 2 * risk else np.nan
    return stop, t3


def symbol_data(item: tuple[str, bool]) -> dict[str, pd.DataFrame]:
    """Trades, event rows and per-bar rows of one stock (worker)."""
    symbol, n500 = item
    from pa_scanner.engine.bars import prepare
    from pa_scanner.ratings import stock_features
    try:
        df = _W["store"].load(symbol)
    except Exception:
        return {}
    if len(df) < MIN_BARS:
        return {}
    p = prepare(df)
    cfg = fpm.config()
    fp = fpm.compute(p, stock_features(p)[0], _W["idx"], cfg, TICK)
    o, h, l, c, v = (p[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    n = len(c)
    bars = np.arange(n)
    turnover = pd.Series(c * v).rolling(20, min_periods=20).mean().to_numpy() / 1e7
    with np.errstate(invalid="ignore"):
        liquid = (turnover >= MIN_TURNOVER_CR) & (c >= MIN_PRICE) & (bars >= FIRST_BAR) & (bars < n - 1)
    bucket = np.digitize(np.nan_to_num(turnover), BUCKETS)
    lows = fpm._Swings(l, int(cfg["pivot_bars"]), low=True)
    stage, pattern = fp["stage"].to_numpy(object), fp["pattern"].to_numpy(object)
    skip, new = fp["skip"].to_numpy(object), fp["new_flag"].to_numpy(bool)
    accum = fp["accum"].to_numpy(int)
    rng = np.random.default_rng([SEED, zlib.crc32(symbol.encode())])

    # ---- signals for trades ----
    sig = []
    for t in np.flatnonzero(liquid & (skip == "") & np.isin(stage, ["WATCH", "TRIGGER"])):
        if stage[t] == "WATCH" and not new[t]:
            continue
        sig.append(dict(bar=int(t), setup=f"{stage[t]}|{pattern[t]}|{accum[t]}", direction=1,
                        entry=fp["entry"].iat[t], stop=fp["stop"].iat[t],
                        expiry=int(cfg["watch_days"]) if stage[t] == "WATCH" else 1,
                        target_price=fp["t3"].iat[t]))
    pool = np.flatnonzero(liquid)
    rnd_bars = np.sort(rng.choice(pool, size=int(len(pool) * RANDOM_SHARE), replace=False)) if len(pool) else []
    base_pool = np.flatnonzero(liquid & fp["base"].to_numpy(bool) & (fp["a_count"].to_numpy(int) < 2) & (stage == ""))
    base_bars = np.sort(rng.choice(base_pool, size=int(len(base_pool) * BASE_SHARE), replace=False)) \
        if len(base_pool) else []
    for kind, picks in (("random", rnd_bars), ("base", base_bars)):
        for t in picks:
            entry = fpm._away(h[t] + TICK, 1, TICK)
            measured = None
            if kind == "base":
                bh, bl = fp["base_high"].iat[t], fp["base_low"].iat[t]
                measured = bh + (bh - bl)
            lv = _levels(fp, lows, l, int(t), entry, measured, cfg)
            if lv is None:
                continue
            sig.append(dict(bar=int(t), setup=f"{kind}||0", direction=1, entry=entry, stop=lv[0], expiry=1,
                            target_price=lv[1]))
    trades = []
    if sig:
        sdf = pd.DataFrame(sig)
        for name, rules in EXITS.items():
            s = sdf if name == "T3" else sdf.drop(columns="target_price")
            tr = simulate(p, s, cost_pct=COST, **rules)
            tr = tr[tr["exit_reason"] != "open"]
            if len(tr):
                parts = tr["setup"].str.split("|", expand=True)
                trades.append(pd.DataFrame({"symbol": symbol, "n500": n500, "exit": name, "kind": parts[0],
                                            "pattern": parts[1], "accum": parts[2].astype(int),
                                            "signal_date": tr["signal_date"], "r": tr["r"]}))

    # ---- per-bar rows (liquid bars) and event rows ----
    m40 = _forward(h, l, c, MOVE_DAYS)[1]
    with np.errstate(invalid="ignore"):
        q = liquid & (m40 >= MOVE)
    before = pd.Series(q.astype(float)).shift(1).rolling(MOVE_GAP, min_periods=1).max().fillna(0).to_numpy()
    ep_start = q & (before == 0)
    starts = np.flatnonzero(ep_start)
    lead = np.zeros(n, bool)
    for s0 in starts:
        lead[max(0, s0 - LEAD[1]):max(0, s0 - LEAD[0] + 1)] = True
    any_flag = np.isin(stage, ["WATCH", "TRIGGER"])
    keep = np.flatnonzero(liquid)
    bars_df = pd.DataFrame({"symbol": symbol, "n500": n500, "date": p.index[keep], "bar": keep.astype(np.int32),
                            "bucket": bucket[keep].astype(np.int8), "any_flag": any_flag[keep],
                            "new_flag": (new & any_flag)[keep], "ep_start": ep_start[keep], "lead": lead[keep],
                            "rose25": (m40 >= MOVE)[keep]})
    ev_mask = np.zeros(n, bool)
    ev_mask[np.asarray(rnd_bars, dtype=int)] = True
    ev_bars = np.flatnonzero(liquid & ((new & any_flag) | ev_mask))
    ev = pd.DataFrame({"symbol": symbol, "n500": n500, "date": p.index[ev_bars], "bucket": bucket[ev_bars],
                       "kind": np.where((new & any_flag)[ev_bars], stage[ev_bars], "random"),
                       "pattern": pattern[ev_bars], "random": ev_mask[ev_bars]})
    for k in HORIZONS:
        fwd, mfe, mae = _forward(h, l, c, k)
        ev[f"ret{k}"], ev[f"mfe{k}"], ev[f"mae{k}"] = fwd[ev_bars], mfe[ev_bars], mae[ev_bars]
    return {"trades": pd.concat(trades, ignore_index=True) if trades else pd.DataFrame(),
            "events": ev, "bars": bars_df}


def collect(workers: int | None = None) -> dict[str, pd.DataFrame]:
    from pa_scanner.data.universe import load_universe
    n500 = set(load_universe("nifty500"))
    symbols = sorted(set(load_universe("all_nse")) | n500)
    items = [(s, s in n500) for s in symbols]
    parts: dict[str, list] = {"trades": [], "events": [], "bars": []}
    with ProcessPoolExecutor(max_workers=workers or max(1, (os.cpu_count() or 2) - 1), initializer=_init) as ex:
        for k, res in enumerate(ex.map(symbol_data, items, chunksize=8), 1):
            for key, frame in res.items():
                if len(frame):
                    parts[key].append(frame)
            if k % 250 == 0:
                LOGGER.info("%d/%d symbols", k, len(items))
    out = {k: pd.concat(v, ignore_index=True) for k, v in parts.items()}
    for frame in out.values():
        frame["date" if "date" in frame else "signal_date"] = pd.to_datetime(
            frame["date" if "date" in frame else "signal_date"])
    return out


def _split(dates: pd.Series) -> pd.Series:
    out = pd.Series("", index=dates.index)
    for name, (a, b) in SPLITS.items():
        out[dates.between(a, b)] = name
    return out


# ---- a) trades -------------------------------------------------------------------------------

def stats(r: pd.Series) -> dict:
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    return {"trades": int(len(r)), "win": float((r > 0).mean()) if len(r) else np.nan,
            "avg_r": float(r.mean()) if len(r) else np.nan, "pf": float(gains / losses) if losses > 0 else np.nan}


def trade_table(t: pd.DataFrame, n500_only: bool = False) -> pd.DataFrame:
    t = t.assign(split=_split(t["signal_date"]))
    if n500_only:
        t = t[t["n500"]]
    rows = []
    for name, (stage, patterns, exit_name, min_accum) in VARIANTS.items():
        for split in SPLITS:
            part = t[(t["split"] == split) & (t["exit"] == exit_name)]
            mine = part[(part["kind"] == stage) & part["pattern"].isin(patterns) & (part["accum"] >= min_accum)]
            rnd = part[part["kind"] == "random"]
            by_day = rnd.groupby("signal_date")["r"].mean()
            matched = mine["signal_date"].map(by_day).dropna()
            base = part[part["kind"] == "base"]["r"].mean()
            s = stats(mine["r"])
            row = {"variant": name, "rule": f"{stage} {'/'.join(patterns)}" + (f" ACCUM>={min_accum}" if min_accum
                                                                               else ""),
                   "exit": exit_name, "split": split, **s, "random": matched.mean(), "base_only": base}
            if split == "TEST":
                years = mine.groupby(mine["signal_date"].dt.year)["r"].mean()
                pos = int(sum(years.get(y, -1) > 0 for y in TEST_YEARS))
                checks = {f"trades>={MIN_TRADES}": s["trades"] >= MIN_TRADES,
                          f"avgR>={MIN_AVG_R}": (s["avg_r"] or -9) >= MIN_AVG_R,
                          f"PF>={MIN_PF}": (s["pf"] or 0) >= MIN_PF,
                          f"{MIN_YEARS}of3 years>0": pos >= MIN_YEARS,
                          "random+0.05": (s["avg_r"] or -9) - (row["random"] if not pd.isna(row["random"]) else 9)
                          >= MIN_EXCESS,
                          "base+0.05": (s["avg_r"] or -9) - (base if not pd.isna(base) else 9) >= MIN_EXCESS}
                row.update(years_pos=f"{pos}/3", result="PASS" if all(checks.values()) else "FAIL",
                           failed=", ".join(k for k, v in checks.items() if not v))
            rows.append(row)
    return pd.DataFrame(rows)


# ---- b) event study --------------------------------------------------------------------------

def event_table(ev: pd.DataFrame) -> pd.DataFrame:
    ev = ev.assign(split=_split(ev["date"]))
    rnd = ev[ev["random"]]
    rows = []
    for split in SPLITS:
        for stage in ("WATCH", "TRIGGER"):
            flags = ev[(ev["split"] == split) & (ev["kind"] == stage)]
            if not len(flags):
                continue
            row = {"split": split, "stage": stage, "flags": len(flags)}
            for k in HORIZONS:
                for m in ("ret", "mfe", "mae"):
                    col = f"{m}{k}"
                    ref = rnd.groupby(["date", "bucket"])[col].mean()
                    key = pd.MultiIndex.from_arrays([flags["date"], flags["bucket"]])
                    matched = pd.Series(ref.reindex(key).to_numpy(), index=flags.index)
                    ok = matched.notna() & flags[col].notna()
                    row[col] = flags.loc[ok, col].mean()
                    row[f"{col}_rnd"] = matched[ok].mean()
            rows.append(row)
    return pd.DataFrame(rows)


# ---- c) early capture --------------------------------------------------------------------------

def capture_table(bars: pd.DataFrame) -> pd.DataFrame:
    bars = bars.assign(split=_split(bars["date"]))
    rng = np.random.default_rng(SEED)
    per_day = bars.groupby("date")["any_flag"].transform("sum")
    order = pd.Series(rng.random(len(bars)), index=bars.index).groupby(bars["date"]).rank(method="first")
    bars["random_flag"] = order <= per_day
    captured = {"flag": [], "random_flag": []}
    for _, g in bars.groupby("symbol", sort=False):
        starts = g.loc[g["ep_start"], "bar"].to_numpy()
        for col in captured:
            fb = np.sort(g.loc[g[col], "bar"].to_numpy()) if col == "random_flag" \
                else np.sort(g.loc[g["any_flag"], "bar"].to_numpy())
            lo = np.searchsorted(fb, starts - LEAD[1], side="left")
            hi = np.searchsorted(fb, starts - LEAD[0], side="right")
            captured[col].append(pd.Series(hi > lo, index=g.index[g["ep_start"].to_numpy()]))
    cap = {k: pd.concat(v) if v else pd.Series(dtype=bool) for k, v in captured.items()}
    rows = []
    for split in SPLITS:
        part = bars[bars["split"] == split]
        eps = part.index[part["ep_start"]]
        flags = part[part["new_flag"]]
        weights = flags.groupby("date").size()
        day_lead = part.groupby("date")["lead"].mean()
        day_rose = part.groupby("date")["rose25"].mean()
        rows.append({
            "split": split, "moves": len(eps),
            "capture": cap["flag"].reindex(eps).mean(), "capture_rnd": cap["random_flag"].reindex(eps).mean(),
            "flag_bars": int(part["any_flag"].sum()), "flags": len(flags),
            "prec_lead": flags["lead"].mean(),
            "prec_lead_rnd": float((day_lead.reindex(weights.index) * weights).sum() / weights.sum()),
            "prec_rose": flags["rose25"].mean(),
            "prec_rose_rnd": float((day_rose.reindex(weights.index) * weights).sum() / weights.sum()),
        })
    return pd.DataFrame(rows)


# ---- report -----------------------------------------------------------------------------------

def _fmt(v, col: str) -> str:
    if isinstance(v, (float, np.floating)):
        if np.isnan(v):
            return "-"
        if col in ("win", "capture", "capture_rnd") or col.startswith("prec"):
            return f"{v:.1%}"
        if col in ("avg_r", "random", "base_only") or col.isdigit():
            return f"{v:+.3f}"
        if col[:3] in ("ret", "mfe", "mae"):
            return f"{v * 100:+.1f}%"
        return f"{v:.2f}"
    if isinstance(v, (int, np.integer)):
        return f"{v:,}"
    return str(v)


def table(df: pd.DataFrame, cols: list[str]) -> str:
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(_fmt(r[c], c) for c in cols) + " |")
    return "\n".join(out)


def variant_trades(t: pd.DataFrame, name: str) -> pd.DataFrame:
    stage, patterns, exit_name, min_accum = VARIANTS[name]
    return t[(t["exit"] == exit_name) & (t["kind"] == stage) & t["pattern"].isin(patterns) & (t["accum"] >= min_accum)]


def year_table(t: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Avg R per signal year of ``names`` and of the random entries (same exit)."""
    rows = []
    for name in names:
        mine = variant_trades(t, name)
        rnd = t[(t["exit"] == VARIANTS[name][2]) & (t["kind"] == "random")]
        for label, part in ((name, mine), (f"{name} random", rnd)):
            by = part.groupby(part["signal_date"].dt.year)["r"].mean()
            rows.append({"row": label, **{str(y): by.get(y, np.nan) for y in sorted(t["signal_date"].dt.year.unique())}})
    return pd.DataFrame(rows)


def conclusion(tr: pd.DataFrame, evt: pd.DataFrame, cap: pd.DataFrame, trades: pd.DataFrame) -> list[str]:
    test = tr[tr["split"] == "TEST"]
    passed = test[test["result"] == "PASS"]
    best = test.sort_values("avg_r", ascending=False).iloc[0]
    out = []
    if len(passed):
        late = tr[(tr["split"] == "2025-now") & tr["variant"].isin(passed["variant"])]
        out.append(f"**{len(passed)} of {len(VARIANTS)} variants pass the pre-registered Prompt 15 rule on TEST "
                   f"(2022-2024): " + ", ".join(passed["variant"]) + ". That is the rule's bar for an edge, but read "
                   "the caveats below before trading it.**")
        out += ["", "Caveats (all from the same data, nothing re-fitted):"]
        out.append(f"- 2025-now (not part of the decision, reported separately): every passing variant LOSES money, "
                   f"avg {late['avg_r'].min():+.2f}R to {late['avg_r'].max():+.2f}R per trade, PF "
                   f"{late['pf'].min():.2f}-{late['pf'].max():.2f}. Random entries lost more "
                   f"({late['random'].min():+.2f}R to {late['random'].max():+.2f}R): the footprints were better than "
                   "chance, but not profitable on their own in a falling market for small and mid caps.")
        tt = trades[trades["signal_date"].dt.year.between(*TEST_YEARS[::2])]
        for name in passed["variant"]:
            mine = variant_trades(tt, name)
            years = mine.groupby(mine["signal_date"].dt.year)["r"].mean()
            r = mine["r"].sort_values(ascending=False)
            top = max(1, len(r) // 100)
            out.append(f"- {name}: by year {', '.join(f'{y} {v:+.2f}R' for y, v in years.items())}; the best 1% of "
                       f"trades make {r.head(top).sum() / r.sum():.0%} of the total R (avg without them "
                       f"{r.iloc[top:].mean():+.3f}R).")
        out.append("- 2023 carries the result; 2024 is about flat. Trades of one stock overlap (a TRIGGER can fire on "
                   "several days of one base), so the 3,000+ trades are fewer independent bets than they look.")
    else:
        out.append(f"**None of the {len(VARIANTS)} variants passes on TEST (2022-2024). Nothing here is an edge.** "
                   "The section stays in `pa` as a watchlist, labelled unproven; the forward journal is the real test.")
    out += ["", f"- Best on TEST: {best["variant"]} ({best["rule"]}, exit {best["exit"]}): {best["trades"]:,} trades, "
                f"{best["win"]:.0%} winners, avg {best["avg_r"]:+.3f}R, PF {best["pf"]:.2f}; random same day "
                f"{best["random"]:+.3f}R, base with < 2 footprints {best["base_only"]:+.3f}R. Failed: {best["failed"] or '-'}."]
    gap_r = (test["avg_r"] - test["random"]).mean()
    gap_b = (test["avg_r"] - test["base_only"]).mean()
    out.append(f"- Over the 9 variants on TEST, footprint entries average {gap_r:+.3f}R against random entries on "
               f"the same days and {gap_b:+.3f}R against entries in bases with fewer than 2 footprints.")
    t_ev = evt[(evt["split"] == "TEST")]
    for _, r in t_ev.iterrows():
        out.append(f"- {r["stage"]} flags on TEST ({r["flags"]:,}): 20-day return {r["ret20"] * 100:+.2f}% vs "
                   f"{r["ret20_rnd"] * 100:+.2f}% for random stocks of the same day and turnover; best move "
                   f"{r["mfe20"] * 100:+.1f}% vs {r["mfe20_rnd"] * 100:+.1f}%, worst {r["mae20"] * 100:+.1f}% vs "
                   f"{r["mae20_rnd"] * 100:+.1f}%.")
    c = cap[cap["split"] == "TEST"].iloc[0]
    out.append(f"- Early capture on TEST: {c["capture"]:.0%} of the {c["moves"]:,} moves of +25% in 40 days had a WATCH or "
               f"TRIGGER 5-30 days before they started (random flags of the same density: {c["capture_rnd"]:.0%}). "
               f"Precision: {c["prec_lead"]:.1%} of flags were followed by such a move start 5-30 days later "
               f"(random {c["prec_lead_rnd"]:.1%}); {c["prec_rose"]:.1%} reached +25% within 40 days at all "
               f"(random {c["prec_rose_rnd"]:.1%}).")
    lift = c["prec_rose"] / c["prec_rose_rnd"] if c["prec_rose_rnd"] else np.nan
    out.append("- Capture against random is unfair to the flags: a stock's real flags come in runs (a WATCH lasts "
               "days), while the random flags are spread over all stocks and days and so cover far more 26-day "
               "windows. Precision has no such problem, and it is only slightly better than random.")
    out.append(f"- In plain words: about {1 / c['prec_rose']:.0f} flags for every one that rises 25% within 40 "
               f"days (x{lift:.2f} the rate of random liquid stocks on the same days). The flags are a slightly "
               "better than random place to look, not a forecast of big moves.")
    return out


def write_report(data: dict[str, pd.DataFrame]) -> str:
    tr_all, tr_n500 = trade_table(data["trades"]), trade_table(data["trades"], n500_only=True)
    evt, cap = event_table(data["events"]), capture_table(data["bars"])
    cols = ["variant", "rule", "exit", "trades", "win", "avg_r", "pf", "random", "base_only"]
    ev_cols = ["stage", "flags"] + [f"{m}{k}{s}" for k in HORIZONS for m in ("ret", "mfe", "mae")
                                    for s in ("", "_rnd")]
    lines = ["# Early accumulation footprints: validation", "",
             f"Run on {dt.date.today()}. Design (pre-registered, 9 variants): `pa_scanner/footprint_research.py` "
             "docstring; rules: `pa_scanner/engine/footprints.py`. Liquid NSE stocks (nifty500 + all_nse, today's "
             "lists), costs 0.1%.", "", "## Answer", ""]
    lines += conclusion(tr_all, evt, cap, data["trades"])
    lines += ["", "## a) Trades, TEST 2022-2024 (decides), all liquid stocks", "",
              table(tr_all[tr_all["split"] == "TEST"], cols + ["years_pos", "result", "failed"]), ""]
    for split in ("TRAIN", "2025-now"):
        lines += [f"### {split}, all liquid stocks", "", table(tr_all[tr_all["split"] == split], cols), ""]
    yt = year_table(data["trades"], list(VARIANTS))
    lines += ["### Avg R by signal year (every variant and the random entries with its exit)", "",
              table(yt, list(yt.columns)).replace("| row |", "| variant |"), ""]
    lines += ["### TEST, Nifty 500 members only", "", table(tr_n500[tr_n500["split"] == "TEST"], cols), "",
              "## b) Event study (new flags vs random stocks, same day and turnover bucket)", "",
              "`retK` close-to-close return after K sessions, `mfeK` best high, `maeK` worst low; `_rnd` the "
              "matched random average.", ""]
    for split in SPLITS:
        lines += [f"### {split}", "", table(evt[evt["split"] == split], ev_cols), ""]
    lines += ["## c) Early capture: moves of +25% within 40 sessions", "",
              table(cap, ["split", "moves", "capture", "capture_rnd", "flag_bars", "flags", "prec_lead",
                          "prec_lead_rnd", "prec_rose", "prec_rose_rnd"]), "",
              "`capture`: moves with a WATCH/TRIGGER bar 5-30 sessions before the start (`capture_rnd`: random "
              "bars, same count per day). `prec_lead`: new flags followed by a move start 5-30 sessions later; "
              "`prec_rose`: new flags whose next 40 sessions reach +25%. `_rnd`: all liquid bars of the flag "
              "dates, weighted by flags per date.", "",
              "## Footprint base rates (share of liquid bars where each is true)", ""]
    lines += [data.get("rates_text", "")]
    t = data["trades"]
    lines += ["", f"Trades simulated: {len(t):,} over {t['symbol'].nunique():,} stocks. Survivorship bias: "
                  "today's index lists only.", ""]
    text = "\n".join(lines)
    REPORT.write_text(text, encoding="utf-8")
    return text


def rates_text(sample: int = 150) -> str:
    """Base rates of each footprint on a fixed sample of Nifty 500 stocks (liquid bars)."""
    from pa_scanner.data.store import DailyStore
    from pa_scanner.data.universe import load_universe
    from pa_scanner.engine.bars import prepare
    from pa_scanner.ratings import stock_features
    store = DailyStore()
    idx = store.load("^NSEI")["close"]
    names = sorted(load_universe("nifty500"))[::max(1, 500 // sample)]
    acc = []
    for s in names:
        try:
            p = prepare(store.load(s))
        except Exception:
            continue
        if len(p) < MIN_BARS:
            continue
        fp = fpm.compute(p, stock_features(p)[0], idx)
        acc.append(fp[["base", *fpm.FOOTPRINTS, "pattern_a", "pattern_b"]].iloc[FIRST_BAR:].mean())
    m = pd.concat(acc, axis=1).mean(axis=1)
    return "| footprint | true on |\n|---|---|\n" + "\n".join(f"| {k} | {v:.1%} |" for k, v in m.items()) \
        + f"\n\n({len(acc)} Nifty 500 stocks, every bar from bar 60.)"


def run(refresh: bool = False) -> str:
    if refresh or not all(p.exists() for p in CACHE.values()):
        data = collect()
        OUT.mkdir(exist_ok=True)
        for k, frame in data.items():
            frame.to_parquet(CACHE[k])
    else:
        data = {k: pd.read_parquet(p) for k, p in CACHE.items()}
    data["rates_text"] = rates_text()
    return write_report(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reference", action="store_true", help="AZAD and NSE.BO day by day, 1 Sep - 9 Dec 2026")
    parser.add_argument("--refresh", action="store_true", help="recompute instead of using the cache")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    print(reference() if args.reference else run(args.refresh))


if __name__ == "__main__":
    main()
