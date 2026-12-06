"""Does the PA + SMC + OB rating go with better results? (Research only.)

    python -m pa_scanner.rating_research          # writes output/rating_research.md

PRE-REGISTERED DESIGN (written before any result was looked at)
----------------------------------------------------------------
Data: today's Nifty 500 members with >= 250 bars, cleaned daily bars, costs
0.1% round trip. Splits by signal date: TRAIN 2017-2021, TEST 2022-2024.
2025-now was looked at in the edge research, so it is NOT a clean holdout:
it is reported, never used to decide anything. The forward paper journal is
the real test. Ratings and smc_ob rules are fixed (pa_scanner/ratings.py);
nothing is fitted, so TRAIN is shown for consistency only and TEST decides.

Trades (all signals with bar >= 60, each traded on its own):
  brooks   every Brooks setup signal, exit E2 (stop beyond the signal bar,
           target 2R, max hold 20)
  E4       Brooks signals whose signal bar sits in an OB, stop beyond the OB
           (ratings.ob_stop), target 2R of that risk, max hold 20; compared
           with E2 on the same signals
  smc_ob   smc_ob_long / smc_ob_short, exit E2 (target 2R, hold 20) and
           exit T3 (target T3, max hold 30)
  control  "same SMC/OB condition": every bar meeting the smc_ob condition
           without the up/down close trigger, same entry/stop/targets
  random   5% of bars after bar 60, long and short (as in the edge research),
           exits E2 and "3R, hold 30" (the baseline for the T3 exit); every
           random entry is rated too (PA counts filters only).

The combinations, 16 in total:
  C1-C4    brooks by TOTAL bucket 0-10 / 11-15 / 16-20 / 21-30
  C5-C10   brooks by each score alone: PA >= 7 vs <= 6, SMC >= 6 vs <= 5,
           OB >= 6 vs <= 5
  C11-C12  smc_ob_long, smc_ob_short, exit E2
  C13-C14  smc_ob_long, smc_ob_short, exit T3
  C15-C16  E4 long, E4 short (vs E2 on the same signals)
Controls: plain random entries (same direction and exit); random entries in
the same TOTAL bucket / score group (for C1-C10); the same-SMC/OB-condition
bars (for C11-C14).

Pre-registered answers, on TEST:
  "Higher TOTAL goes with better results" = YES only if
    (a) avg R does not fall from one bucket to the next by more than 0.02R
        (buckets with >= 100 trades),
    (b) the highest bucket with >= 100 trades beats the 0-10 bucket by >= 0.10R,
    (c) that highest bucket beats random entries in the same bucket by >= 0.05R
        (if there are >= 100 such random trades; otherwise beats plain random).
  Otherwise NO. A score alone "helps" if its high group beats its low group by
  >= 0.05R on TEST.
  smc_ob PASS (Prompt 15 rule): >= 150 trades, avg R >= +0.08, PF >= 1.15,
    positive in >= 2 of 2022/2023/2024, >= +0.05R over plain random AND over
    the same-condition control.
  E4 "helps" if its avg R beats E2 on the same signals by >= 0.05R.
No defaults change because of this study.
"""

from __future__ import annotations

import argparse
import logging

import numpy as np
import pandas as pd

from pa_scanner import ratings, research
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import load_universe
from pa_scanner.engine.backtest import simulate
from pa_scanner.engine.bars import prepare
from pa_scanner.engine.setups import find_signals
from pa_scanner.scanner import index_context, passed_filters

LOGGER = logging.getLogger(__name__)
OUT = research.OUT
CACHE = OUT / "rating_research_trades.parquet"
REPORT = OUT / "rating_research.md"
COST = 0.1
TICK = 0.05
KEYS = ["signal_bar", "setup", "direction"]
SPLITS = {"TRAIN": ("2017-01-01", "2021-12-31"), "TEST": ("2022-01-01", "2024-12-31"),
          "2025-now (seen)": ("2025-01-01", "2099-12-31")}


def _rated(sig: pd.DataFrame, F: dict, flags, brooks: bool) -> pd.DataFrame:
    if sig.empty:
        return sig.assign(pa=[], smc=[], ob=[], total=[])
    conf = sig.groupby(["bar", "direction"])["setup"].transform("size") if brooks else pd.Series(0, index=sig.index)
    out = []
    for row, c in zip(sig.itertuples(index=False), conf):
        nf = len(passed_filters(flags, int(row.bar), int(row.direction), row.setup)) if flags is not None else 0
        r = ratings.rate(F, int(row.bar), int(row.direction), float(row.entry), float(row.stop),
                         fires=brooks, confluence=int(c), n_filters=nf)
        out.append((r["pa"], r["smc"], r["ob"], r["total"]))
    return sig.assign(pa=[x[0] for x in out], smc=[x[1] for x in out], ob=[x[2] for x in out],
                      total=[x[3] for x in out])


def _trades(df, sig, kind, exit_name, **rules) -> pd.DataFrame:
    if sig.empty:
        return pd.DataFrame()
    t = simulate(df, sig, cost_pct=COST, **rules)
    if t.empty:
        return t
    extra = sig.rename(columns={"bar": "signal_bar"})[KEYS + ["pa", "smc", "ob", "total"]]
    t = t.merge(extra.drop_duplicates(KEYS), on=KEYS, how="left")
    return t[t.exit_reason != "open"].assign(kind=kind, exit=exit_name)[
        ["setup", "direction", "signal_date", "r", "pa", "smc", "ob", "total", "kind", "exit"]]


def symbol_trades(store: DailyStore, symbol: str, ctx: pd.DataFrame) -> pd.DataFrame:
    df = store.load(symbol)
    if len(df) < 250:
        return pd.DataFrame()
    p = prepare(df)
    F, flags = ratings.stock_features(p, ctx)
    last = len(p) - 1
    keep = lambda s: s[(s["bar"] >= research.FIRST_BAR) & (s["bar"] < last)].reset_index(drop=True)  # noqa: E731
    brooks = _rated(keep(find_signals(p, tick=TICK, prepared=True)), F, flags, True)
    smc = _rated(keep(ratings.smc_ob_signals(F, p.index, TICK)), F, flags, False)
    ctrl = _rated(keep(ratings.smc_ob_signals(F, p.index, TICK, require_trigger=False)), F, flags, False)
    rnd = _rated(keep(research.random_signals(p, symbol)), F, flags, False)
    e4 = brooks.assign(stop=[ratings.ob_stop(F, int(b), int(d), TICK) for b, d in zip(brooks.bar, brooks.direction)])
    e4 = e4[e4.stop.notna() & ((e4.entry - e4.stop) * e4.direction > 0)]
    frames = [
        _trades(df, brooks, "brooks", "E2", target_r=2.0, max_hold=20),
        _trades(df, e4, "brooks_in_ob", "E4", target_r=2.0, max_hold=20),
        _trades(df, brooks[brooks.set_index(["bar", "setup", "direction"]).index.isin(
            e4.set_index(["bar", "setup", "direction"]).index)], "brooks_in_ob", "E2", target_r=2.0, max_hold=20),
        _trades(df, smc, "smc_ob", "E2", target_r=2.0, max_hold=20),
        _trades(df, smc.assign(target_price=smc.t3), "smc_ob", "T3", target_r=3.0, max_hold=30),
        _trades(df, ctrl, "control", "E2", target_r=2.0, max_hold=20),
        _trades(df, ctrl.assign(target_price=ctrl.t3), "control", "T3", target_r=3.0, max_hold=30),
        _trades(df, rnd, "random", "E2", target_r=2.0, max_hold=20),
        _trades(df, rnd, "random", "T3", target_r=3.0, max_hold=30),
    ]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True).assign(symbol=symbol) if frames else pd.DataFrame()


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
    t["split"] = ""
    for name, (a, b) in SPLITS.items():
        t.loc[t.signal_date.between(a, b), "split"] = name
    t["bucket"] = t.total.map(ratings.bucket)
    return t


# ---- statistics ------------------------------------------------------------------------------

def stats(g: pd.DataFrame) -> dict:
    r = g["r"]
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    day = g.groupby("signal_date")["r"].mean()
    t = day.mean() / (day.std(ddof=1) / np.sqrt(len(day))) if len(day) > 2 and day.std(ddof=1) > 0 else np.nan
    return {"trades": len(r), "win": (r > 0).mean() if len(r) else np.nan, "avg_r": r.mean() if len(r) else np.nan,
            "pf": gains / losses if losses > 0 else np.nan, "t_day": t}


def table(rows: list[dict]) -> str:
    if not rows:
        return "(none)"
    df = pd.DataFrame(rows)
    cols = list(df.columns)
    fmt = []
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r[c]
            if isinstance(v, float):
                cells.append("" if np.isnan(v) else (f"{v:.0%}" if c == "win" else f"{v:+.3f}" if c in
                             ("avg_r", "random_same", "random_plain", "control", "e2_same", "diff") else f"{v:.2f}"))
            else:
                cells.append(str(v))
        fmt.append(cells)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(r) + " |" for r in fmt]
    return "\n".join(out)


def analyse(t: pd.DataFrame) -> dict:
    res = {}
    br = t[(t.kind == "brooks") & (t.exit == "E2")]
    rnd = t[t.kind == "random"]

    def plain(split, direction, exit_name="E2"):
        g = rnd[(rnd.split == split) & (rnd.exit == exit_name)]
        if direction is not None:
            g = g[g.direction == direction]
        return g.r.mean()

    for split in SPLITS:
        rows = []
        b = br[br.split == split]
        r2 = rnd[(rnd.split == split) & (rnd.exit == "E2")]
        for _, _, name in ratings.BUCKETS:
            s = stats(b[b.bucket == name])
            same = r2[r2.bucket == name]
            rows.append({"bucket": name, **s, "random_same": same.r.mean() if len(same) else np.nan,
                         "random_same_n": len(same), "random_plain": r2.r.mean()})
        res[("bucket", split)] = rows
        groups = []
        for score, cut in (("pa", 7), ("smc", 6), ("ob", 6)):
            for label, mask_b, mask_r in ((f"{score.upper()} >= {cut}", b[score] >= cut, r2[score] >= cut),
                                          (f"{score.upper()} <= {cut - 1}", b[score] < cut, r2[score] < cut)):
                s = stats(b[mask_b])
                same = r2[mask_r]
                groups.append({"group": label, **s, "random_same": same.r.mean() if len(same) else np.nan,
                               "random_same_n": len(same)})
        res[("scores", split)] = groups
        smc_rows = []
        for exit_name in ("E2", "T3"):
            for d, setup in ((1, "smc_ob_long"), (-1, "smc_ob_short")):
                g = t[(t.kind == "smc_ob") & (t.exit == exit_name) & (t.split == split) & (t.setup == setup)]
                ctrl = t[(t.kind == "control") & (t.exit == exit_name) & (t.split == split) & (t.direction == d)]
                s = stats(g)
                years = g.groupby(g.signal_date.dt.year).r.mean()
                smc_rows.append({"signal": setup, "exit": exit_name, **s,
                                 "random_plain": plain(split, d, exit_name), "control": ctrl.r.mean(),
                                 "control_n": len(ctrl),
                                 "years_positive": f"{int((years > 0).sum())}/{len(years)}"})
        res[("smc", split)] = smc_rows
        e4_rows = []
        for d, name in ((1, "long"), (-1, "short")):
            e4 = t[(t.kind == "brooks_in_ob") & (t.exit == "E4") & (t.split == split) & (t.direction == d)]
            e2 = t[(t.kind == "brooks_in_ob") & (t.exit == "E2") & (t.split == split) & (t.direction == d)]
            s = stats(e4)
            e4_rows.append({"E4": name, **s, "e2_same": e2.r.mean(), "e2_same_n": len(e2),
                            "diff": s["avg_r"] - e2.r.mean()})
        res[("e4", split)] = e4_rows
    return res


def verdicts(res: dict) -> dict:
    rows = [r for r in res[("bucket", "TEST")] if r["trades"] >= 100]
    a = all(nxt["avg_r"] >= prev["avg_r"] - 0.02 for prev, nxt in zip(rows, rows[1:]))
    low = next((r for r in res[("bucket", "TEST")] if r["bucket"] == "0-10"), None)
    top = rows[-1] if rows else None
    b = bool(top and low and top is not low and low["trades"] >= 100 and top["avg_r"] - low["avg_r"] >= 0.10)
    if top is not None:
        ref = top["random_same"] if top["random_same_n"] >= 100 else top["random_plain"]
        c = bool(top["avg_r"] - ref >= 0.05)
    else:
        c = False
    scores = {}
    groups = res[("scores", "TEST")]
    for k in range(0, len(groups), 2):
        hi, lo = groups[k], groups[k + 1]
        scores[hi["group"].split()[0]] = (hi["avg_r"] - lo["avg_r"], hi["avg_r"] - lo["avg_r"] >= 0.05)
    smc_pass = {}
    for r in res[("smc", "TEST")]:
        pos = int(r["years_positive"].split("/")[0])
        ok = (r["trades"] >= 150 and r["avg_r"] >= 0.08 and (r["pf"] or 0) >= 1.15 and pos >= 2
              and r["avg_r"] - r["random_plain"] >= 0.05 and r["avg_r"] - r["control"] >= 0.05)
        smc_pass[(r["signal"], r["exit"])] = ok
    e4 = {r["E4"]: (r["diff"], r["diff"] >= 0.05) for r in res[("e4", "TEST")]}
    return {"monotone": a, "spread": b, "beats_random": c, "total_yes": a and b and c, "top": top, "low": low,
            "scores": scores, "smc_pass": smc_pass, "e4": e4}


def write_report(t: pd.DataFrame, res: dict, v: dict) -> str:
    yes = "YES" if v["total_yes"] else "NO"
    top, low = v["top"], v["low"]
    lines = [
        "# Rating research: does PA + SMC + OB go with better results?", "",
        f"Run on {pd.Timestamp.today().date()}. Research only: no default was changed. "
        "Design (pre-registered, 16 combinations): `pa_scanner/rating_research.py` docstring; "
        "rules: `pa_scanner/ratings.py`.", "",
        "## Answer", "",
        f"**Does a higher TOTAL go with better results on TEST (2022-2024)? {yes}.**", "",
        f"- (a) no bucket falls by more than 0.02R: {'yes' if v['monotone'] else 'no'}",
        f"- (b) top bucket ({top['bucket'] if top else '-'}) beats 0-10 by >= 0.10R: "
        f"{'yes' if v['spread'] else 'no'}"
        + (f" ({top['avg_r'] - low['avg_r']:+.3f}R)" if top and low else ""),
        f"- (c) top bucket beats random entries with the same rating by >= 0.05R: "
        f"{'yes' if v['beats_random'] else 'no'}", "",
        "Each score alone, high group minus low group on TEST (helps if >= +0.05R): "
        + ", ".join(f"{k} {d:+.3f}R ({'helps' if ok else 'does not help'})" for k, (d, ok) in v["scores"].items()),
        "",
        "smc_ob on TEST (Prompt 15 PASS rule incl. beating the same-condition control): "
        + ", ".join(f"{s} {e}: {'PASS' if ok else 'FAIL'}" for (s, e), ok in v["smc_pass"].items()), "",
        "E4 (OB stop) vs E2 on the same Brooks signals, TEST: "
        + ", ".join(f"{k} {d:+.3f}R ({'helps' if ok else 'does not help'})" for k, (d, ok) in v["e4"].items()), "",
        "2025-now was already seen in the edge research; it is shown below but decides nothing. "
        "The forward paper journal (TOTAL is recorded on every row) is the real test.", "",
    ]
    for split in SPLITS:
        lines += [f"## {split}", "", "### Brooks signals by TOTAL bucket (exit E2)", "",
                  table(res[("bucket", split)]), "",
                  "### Brooks signals by each score alone (exit E2)", "", table(res[("scores", split)]), "",
                  "### smc_ob signals", "", table(res[("smc", split)]), "",
                  "### E4: OB stop vs E2 on the same Brooks signals", "", table(res[("e4", split)]), ""]
    lines += ["## Columns", "",
              "`avg_r` after 0.1% costs; `t_day` t-stat of per-day averages; `random_same` random entries "
              "with the same rating (PA = filters only, so random entries rarely reach the top buckets); "
              "`random_plain` all random entries, same direction/exit; `control` bars meeting the smc_ob "
              "condition without the close trigger; `e2_same` E2 on the signals E4 applies to.", "",
              f"Trades simulated: {len(t):,} over {t.symbol.nunique()} stocks.", ""]
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    return "\n".join(lines)


def run(refresh: bool = False) -> tuple[pd.DataFrame, dict, dict]:
    if CACHE.exists() and not refresh:
        t = pd.read_parquet(CACHE)
    else:
        t = collect(load_universe("nifty500"), DailyStore())
        t.to_parquet(CACHE)
    res = analyse(t)
    v = verdicts(res)
    write_report(t, res, v)
    return t, res, v


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="simulate again instead of using the cache")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    run(args.refresh)
    print(REPORT.read_text())


if __name__ == "__main__":
    main()
