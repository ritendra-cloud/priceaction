"""Command line: ``python -m pa_scanner [scan|backtest|chart] ...``.

    python -m pa_scanner                          # = scan, prints everything to the terminal
    python -m pa_scanner scan --universe nifty50 --capital 1000000 --csv --html --open
    python -m pa_scanner zones --universe nifty500    # stocks in the LuxAlgo discount zone
    python -m pa_scanner backtest --universe nifty500
    python -m pa_scanner chart RELIANCE --open
    python -m pa_scanner journal report           # paper journal: update | mark SYMBOL take|skip ["note"] | report

The scan is a WATCHLIST: no setup passed validation (output/edge_research.md),
so all of them are shown for your own judgment, and every signal is recorded in
output/paper_journal.csv and tracked forward (see pa_scanner/journal.py).

--provider chooses the data refresh before running:
    yahoo    update the local history from Yahoo (default)
    nse      Yahoo, then fill the latest session from the NSE bhavcopy if Yahoo is late
    offline  use the stored history as it is
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path

import pandas as pd

from pa_scanner import cards, journal, zones
from pa_scanner.config import Settings, load_settings
from pa_scanner.data.calendar import latest_completed_session
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import UNIVERSES, load_universe
from pa_scanner.engine.backtest import TRADE_COLUMNS, simulate, summarize
from pa_scanner.engine.setups import find_signals
from pa_scanner.progress import Reporter
from pa_scanner.report import OUTPUT_ROOT, history_chart, write_csvs, write_html
from pa_scanner.scanner import scan
from pa_scanner.terminal import render, render_skipped

LOGGER = logging.getLogger("pa_scanner")
COMMANDS = ("scan", "zones", "backtest", "chart", "journal")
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
    for arg, field in (("min_price", "min_price"), ("min_turnover_cr", "min_avg_turnover_cr"),
                       ("min_bars", "min_bars")):
        if getattr(args, arg, None) is not None:
            setattr(settings, field, getattr(args, arg))
    return settings


MIN_BARS_FLOOR = 60          # setups need ~30 bars of EMA/ATR warm-up; 60 leaves room


def _min_bars(text: str) -> int:
    value = int(text)
    if value < MIN_BARS_FLOOR:
        raise argparse.ArgumentTypeError(f"must be at least {MIN_BARS_FLOOR}")
    return value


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

def use_color(args) -> bool:
    """ANSI colours unless --no-color, NO_COLOR is set, or stdout is not a terminal."""
    return not args.no_color and "NO_COLOR" not in os.environ and sys.stdout.isatty()


def _watchlist(settings: Settings, smc_ob_short: bool = False) -> Settings:
    if settings.disabled_source == "validation":
        # Watchlist: validation disables every setup, but the scan shows them all for the
        # reader to judge. A disabled_setups list written in config.toml still applies.
        settings.disabled_setups, settings.disabled_source = [], "watchlist"
    if not smc_ob_short and "smc_ob_short" not in settings.disabled_setups:
        # lost 0.24R per trade on TEST, like random shorts (output/rating_research.md)
        settings.disabled_setups = [*settings.disabled_setups, "smc_ob_short"]
    return settings


def cmd_scan(args) -> str:
    """Results to stdout, progress to stderr (so ``scan > today.txt`` keeps only the
    results); CSVs / HTML only when asked. Returns the results text.

    Default: one progress line, then short cards (pa_scanner/cards.py), BUY side only.
    --verbose shows the four phases and failure lists; --table the wide table."""
    settings = _watchlist(_settings(args), smc_ob_short=args.shorts and args.all_setups)
    store = _store(settings)
    reporter = Reporter(stream=sys.stderr, quiet=args.quiet, out_dir=args.out, compact=not args.verbose)
    args.reporter = reporter                    # main() asks it whether Ctrl+C was reported
    candidates, trades = scan(
        settings, lookback=args.lookback, update=args.provider != "offline",
        store=store, capital=args.capital, risk_per_trade_pct=args.risk_pct,
        patch_nse=args.provider == "nse", max_position_pct=args.max_position_pct,
        include_disabled=True,          # hidden unless --all, but countable
        reporter=reporter, refresh=args.refresh, bse_backfill=args.bse_backfill,
    )
    if not args.no_journal:
        path = Path(args.out) / journal.JOURNAL_FILE.name
        journal.update(store, path)                         # outcomes first, with today's bars
        added = journal.record(candidates, store, path)
        reporter.note(f"Journal: {added['signals']:,} new signals, {added['random']:,} random baseline, "
                      f"{added['duplicates']:,} already recorded ({path})")
        candidates.attrs["journal"] = journal.summary_line(path)
    fo = cards.load_fo_symbols() if args.shorts else None
    found = cards.counts(candidates, args.shorts, args.min_total, args.min_edge, args.all, fo)
    session = candidates.attrs["session"]
    day = cards.long_day(dt.date.fromisoformat(session))
    summary = (f"Scanned {candidates.attrs.get('scanned', 0):,} NSE stocks, data as of {day}, "
               f"{found['BUY']} buy setup{'s' if found['BUY'] != 1 else ''}"
               + (f", {found['SELL']} sell setup{'s' if found['SELL'] != 1 else ''}" if "SELL" in found else ""))
    reporter.finish(summary)
    color = use_color(args)
    sides = ("BUY", "SELL") if args.shorts else ("BUY",)
    if args.table:
        text = render(candidates, settings.universe, top=args.top, color=color,
                      risk_pct=args.risk_pct if args.capital else None,
                      max_position_pct=args.max_position_pct, min_edge=args.min_edge,
                      show_all=args.all, details=args.details, min_total=args.min_total, sides=sides, fo=fo)
        text += "\n" + cards.FOOTER
    else:
        text = cards.render_cards(candidates, top=args.top, color=color, capital=args.capital,
                                  risk_pct=args.risk_pct, max_position_pct=args.max_position_pct,
                                  shorts=args.shorts, details=args.details, min_total=args.min_total,
                                  min_edge=args.min_edge, show_all=args.all, fo=fo)
    print(text, flush=True)
    if args.show_skipped:
        rows = candidates.attrs.get("skipped_rows", [])
        path = Path(args.out) / f"skipped_{session}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows, columns=["symbol", "reason", "value", "detail"]).to_csv(path, index=False)
        print("\n" + render_skipped(rows, csv_path=path), flush=True)
    if args.csv:
        print(f"CSV : {write_csvs(candidates, trades, session, out_root=args.out)}", file=sys.stderr)
    if args.html or args.open:
        report = write_html(candidates, trades, store.load, session,
                            title=f"Price Action Scanner · {settings.universe}", out_root=args.out)
        print(f"HTML: {report}", file=sys.stderr)
        if args.open:
            _open(report)
    return text


# ---- zones -------------------------------------------------------------------------------------

def cmd_zones(args) -> str:
    """Stocks in the LuxAlgo discount / premium zone (pa_scanner/zones.py). Same data update,
    filters and progress line as scan; nothing goes to the paper journal."""
    settings = _watchlist(_settings(args))
    reporter = Reporter(stream=sys.stderr, quiet=args.quiet, out_dir=args.out, compact=not args.verbose)
    args.reporter = reporter
    rows, candidates = zones.collect(
        settings, swing_size=args.swing_size, update=args.provider != "offline", store=_store(settings),
        patch_nse=args.provider == "nse", include_disabled=False, reporter=reporter, refresh=args.refresh)
    session = dt.date.fromisoformat(candidates.attrs["session"])
    scanned = candidates.attrs.get("scanned", 0)
    a, b = zones.select(rows, args.zone)
    reporter.finish(f"Scanned {scanned:,} NSE stocks, data as of {cards.long_day(session)}, "
                    f"{len(a) + len(b)} in the {args.zone} zone")
    text = zones.render(rows, session, settings.universe, scanned, zone=args.zone, top=args.top,
                        falling=args.falling, details=args.details, color=use_color(args))
    print(text, flush=True)
    if args.csv:
        path = Path(args.out) / f"zones_{session.isoformat()}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        out = rows.sort_values("pos", kind="stable") if not rows.empty else rows
        if not out.empty:
            out = out.assign(group=[("A" if zones.turning(r, args.zone.startswith("discount")) else "B")
                                    for _, r in out.iterrows()])
        out.to_csv(path, index=False, float_format="%.4f")
        print(f"CSV : {path}", file=sys.stderr)
    return text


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


# ---- journal ----------------------------------------------------------------------------------

def cmd_journal(args) -> str:
    path = Path(args.out) / journal.JOURNAL_FILE.name
    if args.action == "update":
        counts = journal.update(_store(_settings(args)), path)
        text = ("Journal is empty: run a scan first." if not counts else
                "Journal updated: " + ", ".join(f"{n:,} {s}" for s, n in sorted(counts.items())))
    elif args.action == "mark":
        n = journal.mark(args.symbol, args.decision, args.note or "", day=args.date, path=path)
        text = f"Marked {n} row{'s' if n != 1 else ''} of {journal.bare(args.symbol)}: {args.decision}"
    else:
        text = journal.report(path)
    print(text)
    return text


# ---- parser ------------------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m pa_scanner", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="config.toml path (default: project root)")
    common.add_argument("--provider", choices=PROVIDERS, default="yahoo", help="data refresh (default yahoo)")
    common.add_argument("--target-r", type=float, help="profit target in R (default from settings)")
    common.add_argument("--out", default=str(OUTPUT_ROOT), help="output folder")
    common.add_argument("-v", "--verbose", action="store_true",
                        help="scan: the four phases, failed/skipped symbols and progress logging")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("scan", parents=[common], help="today's setups in the terminal (default)")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--lookback", type=int, default=1, help="signals from the last N bars (default 1)")
    p.add_argument("--capital", type=float, help="adds a qty column")
    p.add_argument("--risk-pct", type=float, default=1.0, help="risk per trade, %% of capital")
    p.add_argument("--max-position-pct", type=float, default=20.0,
                   help="cap one position at this %% of capital (default 20)")
    p.add_argument("--top", type=int, default=10, help="cards (or table rows) per side (default 10)")
    p.add_argument("--table", action="store_true", help="the full wide table instead of cards")
    p.add_argument("--shorts", action="store_true",
                   help="add SELL setups (F&O stocks only, universe/fo_symbols.csv)")
    p.add_argument("--all-setups", action="store_true",
                   help="with --shorts: also the SMC OB sell entry (off by default)")
    p.add_argument("--min-edge", type=float, default=None,
                   help="hide rows with HIST R below this, in R (default: off)")
    p.add_argument("--all", action="store_true", help="show weak and disabled setups too")
    p.add_argument("--min-total", type=int, default=0,
                   help="hide rows with a TOTAL rating (PA + SMC + OB, 0-30) below this (default 0)")
    p.add_argument("--no-journal", action="store_true",
                   help="do not update or append to output/paper_journal.csv")
    p.add_argument("--min-price", type=float, help="skip stocks below this close, rupees (default 50)")
    p.add_argument("--min-turnover-cr", type=float,
                   help="skip stocks below this 20-day average close x volume, crore (default 5)")
    p.add_argument("--min-bars", type=_min_bars, help="history needed, bars (default 250, at least 60)")
    p.add_argument("--bse-backfill", action="store_true",
                   help="for stocks with less NSE history than --min-bars, prepend BSE bars from "
                        "before the NSE listing (signals and stats only)")
    p.add_argument("--show-skipped", action="store_true",
                   help="list skipped stocks by reason; full list in output/skipped_<date>.csv")
    p.add_argument("--details", action="store_true",
                   help="all rating tags and stats (FILTERS, N, HIST WIN%%, HIST R, PA/SMC/OB) per card or row")
    p.add_argument("--csv", action="store_true", help="also write candidates/trades/setup_stats CSVs")
    p.add_argument("--html", action="store_true", help="also write the HTML report with charts")
    p.add_argument("--open", action="store_true", help="write the HTML report and open it")
    p.add_argument("--no-color", action="store_true", help="plain text, no ANSI colours")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="no live progress line, just the summary")
    p.add_argument("--refresh", action="store_true",
                   help="download symbols again even if already up to date")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("zones", parents=[common], help="stocks in the LuxAlgo discount / premium zone")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--zone", choices=zones.CHOICES, default="discount",
                   help="discount (default: Discount + Lower half), discount-band (pos <= 5%%), "
                        "premium, premium-band")
    p.add_argument("--swing-size", type=int, default=50, help="LuxAlgo swing length (default 50)")
    p.add_argument("--top", type=int, default=25, help="rows per section (default 25)")
    p.add_argument("--falling", action="store_true",
                   help="also list group B (in the zone, structure still against the turn)")
    p.add_argument("--details", action="store_true", help="a plain-English line under each row")
    p.add_argument("--csv", action="store_true", help="write output/zones_<date>.csv (all stocks, all columns)")
    p.add_argument("--no-color", action="store_true", help="plain text, no ANSI colours")
    p.add_argument("--min-price", type=float, help="skip stocks below this close, rupees (default 50)")
    p.add_argument("--min-turnover-cr", type=float,
                   help="skip stocks below this 20-day average close x volume, crore (default 5)")
    p.add_argument("--min-bars", type=_min_bars, help="history needed, bars (default 250, at least 60)")
    p.add_argument("-q", "--quiet", action="store_true", help="no live progress line, just the summary")
    p.add_argument("--refresh", action="store_true", help="download symbols again even if already up to date")
    p.set_defaults(func=cmd_zones)

    p = sub.add_parser("backtest", parents=[common], help="all-history backtest per setup")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--max-hold", type=int)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("chart", parents=[common], help="one symbol, every past signal and its result")
    p.add_argument("symbol")
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_chart)

    p = sub.add_parser("journal", help="paper journal: update, mark, report")
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("update", parents=[common], help="resolve open journal rows from the stored bars")
    m = actions.add_parser("mark", parents=[common], help="record your decision on today's signal(s) of a stock")
    m.add_argument("symbol")
    m.add_argument("decision", choices=("take", "skip"))
    m.add_argument("note", nargs="?", default="")
    m.add_argument("--date", help="the scan date of the rows (default: latest completed session)")
    actions.add_parser("report", parents=[common], help="results so far, by group")
    p.set_defaults(func=cmd_journal)
    return parser


def main(argv: list[str] | None = None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in COMMANDS and argv[0] not in ("-h", "--help")):
        argv.insert(0, "scan")
    args = build_parser().parse_args(argv)
    # scan keeps the terminal clean (warnings only); backtest/chart show progress
    quiet = args.command in ("scan", "zones") and not args.verbose
    logging.basicConfig(level=logging.WARNING if quiet else logging.INFO,
                        format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        return args.func(args)
    except ValueError as exc:
        if args.command != "journal":
            raise
        sys.stderr.write(f"{exc}\n")
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        reporter = getattr(args, "reporter", None)
        if reporter is None or not reporter.stopped:     # a progress bar already said so
            sys.stderr.write("\nStopped by user\n")
        sys.stderr.write("Files already downloaded are kept.\n")
        if threading.active_count() > 1:
            # yfinance's download threads are not daemons: Python would wait for them
            # before exiting. Every file is already saved (atomic writes), so quit now.
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(130)
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
