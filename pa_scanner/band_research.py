"""Does the band + cloud pullback setup make money? (Research only.)

    python -m pa_scanner.band_research            # writes output/band_cloud_research.md
    python -m pa_scanner.band_research --refresh  # simulate again instead of using the cache

PRE-REGISTERED DESIGN (written before any result was looked at)
----------------------------------------------------------------
Data: today's Nifty 500 members with >= 250 bars, cleaned daily bars
(store.load, after any price break), costs 0.1% round trip. Splits by signal
date: TRAIN 2017-2021, TEST 2022-2024. 2025-now is reported separately: it is
no longer a clean holdout (it was seen in earlier research), so it decides
only the "positive on 2025+" condition below. Signals from bar 60 on, the last
bar left out. The rules are fixed (pa_scanner/engine/band_cloud.py); nothing
is fitted, so TRAIN is shown for consistency only and TEST decides.

The setup: band_cloud_pullback_long only (the short is the mirror and is not
tested here). 8 combinations IN TOTAL:
  EMA set {20-60, 40-120} x trendline break required {no, yes} x exit {2R, X}
  exit 2R: stop at the pullback low, target 2R, max hold 20 (the backtest's E2)
  exit X:  stop at the pullback low, no target; after a close below
           band_bottom, out at the next open; max hold 60 (close)
Fills and stops as in engine/backtest.py (stop order valid 1 bar, gap fills
at the open, stop first when a bar touches both).

Baselines, same exit and split:
  random   5% of bars after bar 60 (research.random_signals, long side): buy
           stop above the bar, stop below it (exit X uses the same EMA set's
           band).
  context  "does the context alone explain it?": every bar of a running
           band + cloud pullback (breakout, band green, a lower low seen, not
           cancelled, inside the 15-bar window; with the trendline break when
           the variant requires it), entered without the H1/H2 signal-bar
           condition, with the same entry rule, stop at the pullback low and
           the same exit. This is the average of a random pick of those bars.

PASS on TEST (Prompt 15 rule): >= 150 trades, avg R >= +0.08, PF >= 1.15,
avg R > 0 in >= 2 of 2022/2023/2024, and avg R >= random + 0.05R; also
required here: avg R >= context + 0.05R. A combination is enabled in the
default view only if it PASSES on TEST and its avg R on 2025-now is > 0;
otherwise the setup stays visible as a watchlist setup like the others.
"""

from __future__ import annotations

import argparse
import logging

import numpy as np
import pandas as pd

from pa_scanner import research
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import load_universe
from pa_scanner.engine import band_cloud
from pa_scanner.engine.backtest import simulate
from pa_scanner.engine.bars import prepare

LOGGER = logging.getLogger(__name__)
OUT = research.OUT
CACHE = OUT / "band_cloud_research_trades.parquet"
REPORT = OUT / "band_cloud_research.md"
COST = 0.1
TICK = 0.05
MIN_BARS = 250
FIRST_BAR = research.FIRST_BAR
EMA_SETS = ("20-60", "40-120")
TRENDLINE = (False, True)
EXITS = ("2R", "X")
X_MAX_HOLD = 60
SPLITS = {"TRAIN": ("2017-01-01", "2021-12-31"), "TEST": ("2022-01-01", "2024-12-31"),
          "2025-now": ("2025-01-01", "2099-12-31")}
TEST_YEARS = (2022, 2023, 2024)
MIN_TRADES, MIN_AVG_R, MIN_PF, MIN_EXCESS, MIN_YEARS = 150, 0.08, 1.15, 0.05, 2


def simulate_x(df: pd.DataFrame, signals: pd.DataFrame, band_bottom: np.ndarray, max_hold: int = X_MAX_HOLD,
               cost_pct: float = COST) -> pd.DataFrame:
    """Exit X for long signals: stop, or the next open after a close below band_bottom, or the
    close ``max_hold`` bars after the entry bar. Same fills as engine.backtest.simulate."""
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    n, rows = len(df), []
    for sig in signals.itertuples(index=False):
        j = int(sig.bar) + 1
        if j >= n or h[j] < sig.entry:
            continue
        fill, stop = max(o[j], float(sig.entry)), float(sig.stop)
        risk = fill - stop
        if risk <= 0:
            continue
        exit_bar, price, reason = n - 1, c[n - 1], "open"
        if l[j] <= stop:
            exit_bar, price, reason = j, stop, "stop"
        else:
            leave = c[j] < band_bottom[j]
            for k in range(j + 1, n):
                if leave:
                    exit_bar, price, reason = k, o[k], "band"
                    break
                if o[k] <= stop:
                    exit_bar, price, reason = k, o[k], "gap_stop"
                    break
                if l[k] <= stop:
                    exit_bar, price, reason = k, stop, "stop"
                    break
                if k == j + max_hold:
                    exit_bar, price, reason = k, c[k], "max_hold"
                    break
                leave = c[k] < band_bottom[k]
        pnl = price - fill - cost_pct / 100 * fill
        rows.append({"setup": sig.setup, "direction": 1, "signal_bar": int(sig.bar),
                     "signal_date": df.index[int(sig.bar)], "exit_reason": reason, "r": pnl / risk})
    return pd.DataFrame(rows, columns=["setup", "direction", "signal_bar", "signal_date", "exit_reason", "r"])


def _closed(t: pd.DataFrame) -> pd.DataFrame:
    return t[t["exit_reason"] != "open"][["signal_date", "r"]] if len(t) else pd.DataFrame(columns=["signal_date", "r"])


def symbol_trades(store: DailyStore, symbol: str) -> pd.DataFrame:
    df = store.load(symbol)
    if len(df) < MIN_BARS:
        return pd.DataFrame()
    p = prepare(df)
    last = len(p) - 1
    keep = lambda s: s[(s["bar"] >= FIRST_BAR) & (s["bar"] < last)].reset_index(drop=True)  # noqa: E731
    rnd = research.random_signals(p, symbol)
    rnd = keep(rnd[rnd["direction"] == 1])
    frames = []

    def add(trades, ema_set, tl, exit_name, kind):
        t = _closed(trades)
        if len(t):
            frames.append(t.assign(ema_set=ema_set or "", trendline="" if tl is None else ("yes" if tl else "no"),
                                   exit=exit_name, kind=kind))

    for ema_set in EMA_SETS:
        f = band_cloud.features(p, ema_set, mtf=False)
        bottom = f["band_bottom"].to_numpy(float)
        for tl in TRENDLINE:
            sig = keep(band_cloud.signals(p, f, TICK, trendline_required=tl, directions=(1,), start=FIRST_BAR))
            ctl = keep(band_cloud.signals(p, f, TICK, trendline_required=tl, require_trigger=False,
                                          directions=(1,), start=FIRST_BAR))
            for kind, s in (("setup", sig), ("context", ctl)):
                if len(s):
                    add(simulate(df, s, target_r=2.0, max_hold=20, cost_pct=COST), ema_set, tl, "2R", kind)
                    add(simulate_x(df, s, bottom), ema_set, tl, "X", kind)
        add(simulate_x(df, rnd, bottom), ema_set, None, "X", "random")
    add(simulate(df, rnd, target_r=2.0, max_hold=20, cost_pct=COST), None, None, "2R", "random")
    return pd.concat(frames, ignore_index=True).assign(symbol=symbol) if frames else pd.DataFrame()


def collect(symbols: list[str], store: DailyStore) -> pd.DataFrame:
    frames = []
    for n, symbol in enumerate(symbols, 1):
        try:
            frames.append(symbol_trades(store, symbol))
        except FileNotFoundError:
            continue
        except Exception as exc:
            LOGGER.warning("%s failed: %s", symbol, exc)
        if n % 50 == 0:
            LOGGER.info("%d/%d symbols", n, len(symbols))
    t = pd.concat(frames, ignore_index=True)
    t["signal_date"] = pd.to_datetime(t["signal_date"])
    t["split"] = ""
    for name, (a, b) in SPLITS.items():
        t.loc[t["signal_date"].between(a, b), "split"] = name
    return t


# ---- statistics ---------------------------------------------------------------------------------

def stats(r: pd.Series) -> dict:
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    return {"trades": int(len(r)), "win": float((r > 0).mean()) if len(r) else np.nan,
            "avg_r": float(r.mean()) if len(r) else np.nan,
            "pf": float(gains / losses) if losses > 0 else np.nan}


def analyse(t: pd.DataFrame) -> pd.DataFrame:
    """One row per combination x split, with both baselines and the TEST verdict."""
    rows = []
    for ema_set in EMA_SETS:
        for tl in TRENDLINE:
            for exit_name in EXITS:
                for split in SPLITS:
                    part = t[t["split"] == split]
                    label = "yes" if tl else "no"
                    mine = part[(part["kind"] == "setup") & (part["ema_set"] == ema_set)
                                & (part["trendline"] == label) & (part["exit"] == exit_name)]
                    ctx = part[(part["kind"] == "context") & (part["ema_set"] == ema_set)
                               & (part["trendline"] == label) & (part["exit"] == exit_name)]
                    rnd = part[(part["kind"] == "random") & (part["exit"] == exit_name)]
                    if exit_name == "X":
                        rnd = rnd[rnd["ema_set"] == ema_set]
                    s = stats(mine["r"])
                    years = mine.groupby(mine["signal_date"].dt.year)["r"].mean()
                    row = {"ema_set": ema_set, "trendline": "yes" if tl else "no", "exit": exit_name,
                           "split": split, **s, "random": rnd["r"].mean(), "context": ctx["r"].mean(),
                           "context_n": len(ctx)}
                    if split == "TEST":
                        pos = int(sum(years.get(y, -1) > 0 for y in TEST_YEARS))
                        checks = {
                            f"trades>={MIN_TRADES}": s["trades"] >= MIN_TRADES,
                            f"avgR>={MIN_AVG_R}": s["avg_r"] >= MIN_AVG_R,
                            f"PF>={MIN_PF}": (s["pf"] or 0) >= MIN_PF,
                            f"{MIN_YEARS}of3 years>0": pos >= MIN_YEARS,
                            "beats random+0.05": s["avg_r"] - row["random"] >= MIN_EXCESS,
                            "beats context+0.05": s["avg_r"] - row["context"] >= MIN_EXCESS,
                        }
                        row.update(years_positive=f"{pos}/3", failed=", ".join(k for k, v in checks.items() if not v),
                                   result="PASS" if all(checks.values()) else "FAIL")
                    rows.append(row)
    out = pd.DataFrame(rows)
    test = out[out["split"] == "TEST"].set_index(["ema_set", "trendline", "exit"])
    recent = out[out["split"] == "2025-now"].set_index(["ema_set", "trendline", "exit"])
    out["enable"] = ""
    for key, r in test.iterrows():
        ok = r["result"] == "PASS" and recent.loc[key, "avg_r"] > 0
        mask = (out["ema_set"] == key[0]) & (out["trendline"] == key[1]) & (out["exit"] == key[2])
        out.loc[mask, "enable"] = "yes" if ok else "no"
    return out


def _fmt(v, col) -> str:
    if isinstance(v, (float, np.floating)):
        if np.isnan(v):
            return "-"
        if col == "win":
            return f"{v:.0%}"
        if col in ("avg_r", "random", "context"):
            return f"{v:+.3f}"
        return f"{v:.2f}"
    return str(v)


def table(df: pd.DataFrame, cols: list[str]) -> str:
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        out.append("| " + " | ".join(_fmt(r[c], c) for c in cols) + " |")
    return "\n".join(out)


def conclusion(res: pd.DataFrame) -> list[str]:
    test = res[res["split"] == "TEST"]
    passed = test[test["result"] == "PASS"]
    enabled = res[(res["split"] == "TEST") & (res["enable"] == "yes")]
    best = test.sort_values("avg_r", ascending=False).iloc[0]
    lines = []
    if len(enabled):
        names = ", ".join(f"EMA {r.ema_set}, trendline {r.trendline}, exit {r.exit}" for r in enabled.itertuples())
        lines.append(f"**{len(enabled)} of 8 combinations pass on TEST and are positive on 2025-now: {names}.**")
    elif len(passed):
        lines.append(f"**{len(passed)} of 8 combinations pass on TEST but none is positive on 2025-now, "
                     "so nothing is enabled.**")
    else:
        lines.append("**None of the 8 combinations passes on TEST (2022-2024).** The setup stays a watchlist "
                     "setup like the others: shown, not proven.")
    ctx_gap = (test["avg_r"] - test["context"]).mean()
    rnd_gap = (test["avg_r"] - test["random"]).mean()
    lines.append("")
    lines.append(f"- Best on TEST: EMA {best.ema_set}, trendline {best.trendline}, exit {best.exit}: "
                 f"{best.trades:,} trades, {best.win:.0%} winners, avg {best.avg_r:+.3f}R, PF {best.pf:.2f} "
                 f"(random {best.random:+.3f}R, same context {best.context:+.3f}R).")
    lines.append(f"- On average over the 8 combinations the setup is {rnd_gap:+.3f}R per trade against random "
                 f"entries and {ctx_gap:+.3f}R against entering anywhere in the same band + cloud pullback, "
                 "so " + ("the H1/H2 entry adds something beyond the context." if ctx_gap >= MIN_EXCESS
                         else "the context explains about as much as the H1/H2 entry does." if abs(ctx_gap) < MIN_EXCESS
                         else "the H1/H2 entry does worse than a random bar of the same pullback."))
    return lines


def write_report(t: pd.DataFrame, res: pd.DataFrame) -> str:
    cols = ["ema_set", "trendline", "exit", "trades", "win", "avg_r", "pf", "random", "context", "context_n"]
    lines = ["# Band + Ichimoku cloud pullback: validation", "",
             f"Run on {pd.Timestamp.today().date()}. Design (pre-registered, 8 combinations): "
             "`pa_scanner/band_research.py` docstring; rules: `pa_scanner/engine/band_cloud.py`. "
             "Nifty 500, costs 0.1% round trip, long side only.", "", "## Answer", ""]
    lines += conclusion(res)
    lines += ["", "## TEST 2022-2024 (decides)", "",
              table(res[res["split"] == "TEST"], cols + ["years_positive", "result", "failed", "enable"]), ""]
    for split in ("TRAIN", "2025-now"):
        note = " (not a clean holdout: only the 'positive' condition uses it)" if split == "2025-now" else \
            " (rules fixed, nothing fitted: for consistency only)"
        lines += [f"## {split}{note}", "", table(res[res["split"] == split], cols), ""]
    lines += ["## Columns", "",
              "`avg_r` after 0.1% costs; `random` random long entries, same exit; `context` every bar of the "
              "same band + cloud pullback without the H1/H2 signal bar, same entry/stop/exit (`context_n` "
              "trades); `enable` = PASS on TEST and avg R > 0 on 2025-now.", "",
              f"Trades simulated: {len(t):,} over {t['symbol'].nunique()} stocks.", ""]
    text = "\n".join(lines)
    REPORT.write_text(text, encoding="utf-8")
    return text


def run(refresh: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    if CACHE.exists() and not refresh:
        t = pd.read_parquet(CACHE)
    else:
        t = collect(load_universe("nifty500"), DailyStore())
        OUT.mkdir(exist_ok=True)
        t.to_parquet(CACHE)
    res = analyse(t)
    write_report(t, res)
    return t, res


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="simulate again instead of using the cache")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    run(args.refresh)
    print(REPORT.read_text())


if __name__ == "__main__":
    main()
