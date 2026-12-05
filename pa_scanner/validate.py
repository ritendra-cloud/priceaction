"""Walk-forward check of every setup: in-sample vs out-of-sample.

    python -m pa_scanner.validate [--universe nifty500]

Trades are split by signal date: in-sample up to IS_END, out-of-sample from
OOS_START. A setup is USABLE only if, at the configured target_r,
out-of-sample it has >= MIN_OOS_TRADES trades, avg_r > MIN_OOS_AVG_R (after
costs) and profit_factor > MIN_OOS_PF, AND its in-sample avg_r is > 0.
These thresholds were fixed before looking at the out-of-sample results;
do not tune them on that period. Writes output/validation.md and the
tables as CSV next to it.
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import replace
from pathlib import Path

import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.config import Settings, load_settings, save_validation
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import load_universe
from pa_scanner.engine.backtest import simulate, summarize
from pa_scanner.engine.setups import SETUPS, find_signals

LOGGER = logging.getLogger(__name__)

IS_END = pd.Timestamp("2021-12-31")
OOS_START = pd.Timestamp("2022-01-01")
TARGETS = (1.0, 1.5, 2.0)
MIN_OOS_TRADES = 50
MIN_OOS_AVG_R = 0.05
MIN_OOS_PF = 1.1


def collect_trades(settings: Settings, symbols: list[str], store: DailyStore, targets=TARGETS) -> pd.DataFrame:
    """Closed trades of every setup (none disabled) for each target_r."""
    frames = []
    for count, symbol in enumerate(symbols, 1):
        try:
            df = store.load(symbol)
        except FileNotFoundError:
            continue
        if len(df) < settings.min_bars:
            continue
        signals = find_signals(df, tick=settings.tick)
        for target in targets:
            trades = simulate(df, signals, target_r=target, max_hold=settings.max_hold, cost_pct=settings.cost_pct)
            frames.append(trades.assign(symbol=symbol, target_r=target))
        if count % 100 == 0 or count == len(symbols):
            LOGGER.info("%d/%d symbols", count, len(symbols))
    trades = pd.concat(frames, ignore_index=True)
    trades = trades[trades["exit_reason"] != "open"]
    trades["period"] = (trades["signal_date"] > IS_END).map({False: "in_sample", True: "out_of_sample"})
    return trades


def period_stats(trades: pd.DataFrame) -> pd.DataFrame:
    """Rows (target_r, period, setup) with summarize() columns."""
    parts = []
    for (target, period), group in trades.groupby(["target_r", "period"]):
        stats = summarize(group)
        stats.insert(0, "period", period)
        stats.insert(0, "target_r", target)
        parts.append(stats.reset_index())
    return pd.concat(parts, ignore_index=True)


def decide(stats: pd.DataFrame, target_r: float) -> pd.DataFrame:
    """USABLE / DISABLED per setup at ``target_r`` with the failed conditions."""
    at = stats[stats["target_r"] == target_r].set_index(["period", "setup"])
    rows = []
    for setup in SETUPS:
        ins = at.loc[("in_sample", setup)] if ("in_sample", setup) in at.index else None
        oos = at.loc[("out_of_sample", setup)] if ("out_of_sample", setup) in at.index else None
        failed = []
        if oos is None or oos["trades"] < MIN_OOS_TRADES:
            failed.append(f"OOS trades {0 if oos is None else int(oos['trades'])} < {MIN_OOS_TRADES}")
        if oos is None or not oos["avg_r"] > MIN_OOS_AVG_R:
            failed.append(f"OOS avg_r {oos['avg_r']:+.3f} <= {MIN_OOS_AVG_R}" if oos is not None else "no OOS avg_r")
        if oos is None or not oos["profit_factor"] > MIN_OOS_PF:
            failed.append(f"OOS PF {oos['profit_factor']:.2f} <= {MIN_OOS_PF}" if oos is not None else "no OOS PF")
        if ins is None or not ins["avg_r"] > 0:
            failed.append(f"IS avg_r {ins['avg_r']:+.3f} <= 0" if ins is not None else "no IS trades")
        rows.append({
            "setup": setup,
            "is_trades": None if ins is None else int(ins["trades"]),
            "is_avg_r": None if ins is None else ins["avg_r"],
            "oos_trades": None if oos is None else int(oos["trades"]),
            "oos_avg_r": None if oos is None else oos["avg_r"],
            "oos_pf": None if oos is None else oos["profit_factor"],
            "verdict": "USABLE" if not failed else "DISABLED",
            "why": "passes all four rules" if not failed else "; ".join(failed),
        })
    return pd.DataFrame(rows)


def _md(frame: pd.DataFrame, floatfmt: str = ".3f") -> str:
    """Small markdown table without extra dependencies."""
    cols = list(frame.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for row in frame.itertuples(index=False):
        cells = []
        for v in row:
            if isinstance(v, float):
                cells.append("" if pd.isna(v) else format(v, floatfmt))
            else:
                cells.append("" if v is None else str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def run(universe: str = "nifty500", out: Path = PROJECT_ROOT / "output") -> tuple[pd.DataFrame, pd.DataFrame]:
    settings = replace(load_settings(), universe=universe, disabled_setups=[])
    store = DailyStore(root=settings.store_root, history_start=settings.history_start)
    symbols = load_universe(universe)
    trades = collect_trades(settings, symbols, store)
    stats = period_stats(trades)
    decision = decide(stats, settings.target_r)
    out.mkdir(parents=True, exist_ok=True)
    stats.to_csv(out / "validation_stats.csv", index=False)
    decision.to_csv(out / "validation_decision.csv", index=False)
    disabled = decision.loc[decision["verdict"] != "USABLE", "setup"].tolist()
    save_validation(disabled, out / "validation.json", source="validation_decision.csv",
                    target_r=settings.target_r)
    return stats, decision


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--universe", default="nifty500")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    stats, decision = run(args.universe)
    pd.set_option("display.width", 220)
    for target in TARGETS:
        wide = stats[stats["target_r"] == target].pivot(index="setup", columns="period",
                                                        values=["trades", "avg_r", "profit_factor"])
        print(f"\n=== target_r {target} ===")
        print(wide.round(3).to_string())
    print("\n=== decision ===")
    print(decision.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
