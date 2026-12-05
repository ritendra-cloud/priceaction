"""Command line: ``python -m pa_scanner [scan|backtest|chart] ...``.

    python -m pa_scanner                          # = scan with config.toml settings
    python -m pa_scanner scan --universe nifty50 --capital 1000000 --open
    python -m pa_scanner backtest --universe nifty500
    python -m pa_scanner chart RELIANCE --open

--provider chooses the data refresh before running:
    yahoo    update the local history from Yahoo (default)
    nse      Yahoo, then fill the latest session from the NSE bhavcopy if Yahoo is late
    offline  use the stored history as it is
"""

from __future__ import annotations

import argparse
import logging
import sys
import webbrowser
from pathlib import Path

import pandas as pd

from pa_scanner.config import Settings, load_settings
from pa_scanner.data.calendar import latest_completed_session
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import UNIVERSES, load_universe
from pa_scanner.engine.backtest import TRADE_COLUMNS, simulate, summarize
from pa_scanner.engine.setups import find_signals
from pa_scanner.report import OUTPUT_ROOT, history_chart, write_report
from pa_scanner.scanner import scan

LOGGER = logging.getLogger("pa_scanner")
COMMANDS = ("scan", "backtest", "chart")
PROVIDERS = ("yahoo", "nse", "offline")

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 40)


def _settings(args) -> Settings:
    settings = load_settings(args.config) if args.config else load_settings()
    if getattr(args, "universe", None):
        settings.universe = args.universe
    if getattr(args, "target_r", None) is not None:
        settings.target_r = args.target_r
    if getattr(args, "max_hold", None) is not None:
        settings.max_hold = args.max_hold
    return settings


def _store(settings: Settings) -> DailyStore:
    return DailyStore(root=settings.store_root, history_start=settings.history_start)


def _refresh(store: DailyStore, symbols: list[str], provider: str) -> None:
    if provider in ("yahoo", "nse"):
        store.update(symbols)
    if provider == "nse":
        store.patch_latest_from_nse_eod(symbols)


def _open(path: Path) -> None:
    webbrowser.open(path.resolve().as_uri())


# ---- scan ---------------------------------------------------------------------------------

def cmd_scan(args) -> Path:
    settings = _settings(args)
    store = _store(settings)
    candidates, trades = scan(
        settings, lookback=args.lookback, update=args.provider != "offline",
        store=store, capital=args.capital, risk_per_trade_pct=args.risk_pct,
        patch_nse=args.provider == "nse",
    )
    session = candidates.attrs["session"]
    report = write_report(
        candidates, trades, store.load, session,
        title=f"Price Action Scanner · {settings.universe}", out_root=args.out,
    )
    show = ["symbol", "setup", "side", "entry_stop", "stop_loss", "target", "risk_pct", "trend",
            "stock_trades", "stock_avg_r", "universe_avg_r", "score"] + (["qty"] if args.capital else [])
    print(f"\n{settings.universe}: {len(candidates)} candidates for {session}"
          f" (skipped: {candidates.attrs['skipped'] or 'none'})")
    if not candidates.empty:
        print(candidates[show].head(args.top).round(2).to_string(index=False))
    print(f"\nReport: {report}")
    if args.open:
        _open(report)
    return report


# ---- backtest -------------------------------------------------------------------------------

def backtest_universe(settings: Settings, symbols: list[str], store: DailyStore) -> pd.DataFrame:
    """Simulate every signal of every symbol with at least min_bars bars.

    All setups are tested, including disabled ones: this is the research view.
    """
    frames = []
    for count, symbol in enumerate(symbols, 1):
        try:
            df = store.load(symbol)
            if len(df) < settings.min_bars:
                continue
            signals = find_signals(df, tick=settings.tick)
            trades = simulate(df, signals, target_r=settings.target_r, max_hold=settings.max_hold,
                              cost_pct=settings.cost_pct)
            if not trades.empty:
                frames.append(trades.assign(symbol=symbol))
        except FileNotFoundError:
            continue
        except Exception as exc:
            LOGGER.warning("%s failed: %s", symbol, exc)
        if count % 50 == 0 or count == len(symbols):
            LOGGER.info("%d/%d symbols", count, len(symbols))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=[*TRADE_COLUMNS, "symbol"])


def cmd_backtest(args) -> Path:
    settings = _settings(args)
    store = _store(settings)
    symbols = load_universe(settings.universe)
    _refresh(store, symbols, args.provider)
    trades = backtest_universe(settings, symbols, store)
    closed = trades[trades["exit_reason"] != "open"]
    stats = summarize(closed).sort_values("avg_r", ascending=False)
    disabled = set(settings.disabled_setups)
    stats["status"] = ["" if name == "ALL" else "disabled" if name in disabled else "enabled"
                       for name in stats.index]
    session = latest_completed_session(store.clock()).isoformat()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"backtest_{session}.csv"
    stats.to_csv(path)
    trades.to_csv(out / f"backtest_trades_{session}.csv", index=False)
    print(f"\n{settings.universe}: {len(closed)} closed trades, {trades['symbol'].nunique()} symbols, "
          f"target {settings.target_r}R, max hold {settings.max_hold}, cost {settings.cost_pct}%")
    print(stats.round(3).to_string())
    if disabled:
        print(f"Disabled for scanning (Settings.disabled_setups): {', '.join(sorted(disabled))}")
    print(f"\nSaved: {path}")
    return path


# ---- chart ----------------------------------------------------------------------------------

def cmd_chart(args) -> Path:
    settings = _settings(args)
    store = _store(settings)
    symbol = args.symbol.upper()
    _refresh(store, [symbol], args.provider)
    df = store.load(symbol)
    signals = find_signals(df, tick=settings.tick)   # every setup, disabled ones included
    trades = simulate(df, signals, target_r=settings.target_r, max_hold=settings.max_hold,
                      cost_pct=settings.cost_pct)
    fig = history_chart(df, signals, trades, symbol)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"chart_{symbol}_{df.index[-1].date()}.html"
    fig.write_html(path, include_plotlyjs=True)
    closed = trades[trades["exit_reason"] != "open"]
    if not closed.empty:
        print(summarize(closed).round(3).to_string())
    print(f"\n{symbol}: {len(signals)} signals, {len(trades)} trades. Chart: {path}")
    if args.open:
        _open(path)
    return path


# ---- parser ------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m pa_scanner", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="config.toml path (default: project root)")
    common.add_argument("--provider", choices=PROVIDERS, default="yahoo", help="data refresh (default yahoo)")
    common.add_argument("--target-r", type=float, help="profit target in R (default from settings)")
    common.add_argument("--out", default=str(OUTPUT_ROOT), help="output folder")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("scan", parents=[common], help="today's candidates + HTML report (default)")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--lookback", type=int, default=1, help="signals from the last N bars (default 1)")
    p.add_argument("--capital", type=float, help="adds a qty column")
    p.add_argument("--risk-pct", type=float, default=1.0, help="risk per trade, %% of capital")
    p.add_argument("--top", type=int, default=30, help="rows to print")
    p.add_argument("--open", action="store_true", help="open the HTML report when done")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("backtest", parents=[common], help="all-history backtest per setup")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--max-hold", type=int)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("chart", parents=[common], help="one symbol, every past signal and its result")
    p.add_argument("symbol")
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_chart)
    return parser


def main(argv: list[str] | None = None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help")):
        argv.insert(0, "scan")
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    return args.func(args)


if __name__ == "__main__":
    main()
