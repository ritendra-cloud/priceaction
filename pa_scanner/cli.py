"""Command line: ``pa`` (or ``python -m pa_scanner``) [daily|take|skip|stock|journal|help|scan|zones|...].

    pa                                            # the daily run (pa_scanner/daily.py), settings in config.toml
    pa take RELIANCE "clean H2"   /   pa skip RELIANCE
    pa stock RELIANCE                             # one stock: every detail (cards, zone, OBs, MTF, footprints)
    pa journal                                    # the journal report
    pa curated [add SYMBOL [theme] [style] | remove SYMBOL]   # your curated list (section 0 of pa)
    pa list [NAME [add SYMBOL [call] | remove SYMBOL]]        # every watch list, one list, edit one
    pa dips                                       # limit orders for sharp dips in strong stocks (paper test)
    pa strength                                   # the strongest stocks, and a paper test of holding them
    pa help                                       # cheat sheet

Power use (every default comes from config.toml [daily]; a flag overrides it):
    python -m pa_scanner --universe nifty500      # flags without a command = scan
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
import contextlib
import datetime as dt
import logging
import os
import sys
import threading
import webbrowser
from pathlib import Path

import pandas as pd

from pa_scanner import cards, curated, daily, dips, early, journal, lists, scorecard, strength, tables, themes, zones
from pa_scanner.config import (
    DAILY_DEFAULTS, Settings, ensure_config, load_curated, load_daily, load_footprints, load_section,
    load_settings, load_view,
)
from pa_scanner.data.calendar import latest_completed_session
from pa_scanner.data.store import MASTER_INDEX, DailyStore
from pa_scanner.data.universe import UNIVERSES, load_universe
from pa_scanner.engine.backtest import TRADE_COLUMNS, simulate, summarize
from pa_scanner.engine.setups import find_signals
from pa_scanner.progress import Reporter
from pa_scanner.report import OUTPUT_ROOT, history_chart, write_csvs, write_html
from pa_scanner.scanner import scan, worker_count
from pa_scanner.terminal import render, render_skipped

LOGGER = logging.getLogger("pa_scanner")
COMMANDS = ("daily", "band", "take", "skip", "stock", "help", "scan", "zones", "backtest", "chart", "journal",
            "curated", "list", "strength", "dips")
PROVIDERS = ("yahoo", "nse", "offline")

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 40)


def _daily(args) -> dict | None:
    """config.toml [daily] (None without that section: the built-in defaults apply)."""
    if not hasattr(args, "_daily"):
        args._daily = load_daily(getattr(args, "config", None))
    return args._daily


OLD_DEFAULTS = {"capital": None, "risk_pct": 1.0, "max_position_pct": 20.0}


def apply_defaults(args) -> None:
    """Fill every flag left out from config.toml [daily] (flags win)."""
    d = _daily(args)
    for name, old in OLD_DEFAULTS.items():
        if hasattr(args, name) and getattr(args, name) is None:
            setattr(args, name, d[name] if d else old)
    if hasattr(args, "top") and args.top is None:
        if args.command == "zones":
            args.top = d["top_zones"] if d else 25
        elif args.command == "band":
            args.top = 0                     # 0 = every band + cloud setup
        else:
            args.top = d["top_buys"] if d else 10
    if hasattr(args, "shorts"):
        args.shorts = bool(args.shorts or (d and d["show_shorts"]))
    if hasattr(args, "falling"):
        args.falling = bool(args.falling or (d and d["show_falling"]))


def _settings(args) -> Settings:
    settings = load_settings(getattr(args, "config", None))
    d = _daily(args)
    if d:
        settings.universe = d["universe"]
        settings.min_price, settings.min_avg_turnover_cr, settings.min_bars = (
            d["min_price"], d["min_turnover_cr"], d["min_bars"])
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
        jobs=worker_count(),
    )
    if not args.no_journal:
        path = Path(args.out) / journal.JOURNAL_FILE.name
        cfg = getattr(args, "config", None)
        levels_cfg = load_section("levels", cfg)
        journal.update(store, path, expiry_bars=load_section("journal", cfg)["expiry_bars"],
                       levels_cfg=levels_cfg)               # outcomes first, with today's bars
        added = journal.record(candidates, store, path, levels_cfg=levels_cfg)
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


# ---- daily run and short commands -------------------------------------------------------------

def cmd_daily(args) -> str:
    """The whole routine (pa_scanner/daily.py): one permanent ✓ / ✗ line per step on
    stderr, then the text to stdout and to output/daily_<date>.txt."""
    settings = _watchlist(_settings(args))
    d = {**DAILY_DEFAULTS, **(_daily(args) or {})}
    d.update(show_shorts=args.shorts, risk_pct=args.risk_pct,
             max_position_pct=args.max_position_pct, capital=args.capital or d["capital"],
             view=load_view(getattr(args, "config", None)))
    store = _store(settings)
    reporter = Reporter(stream=sys.stderr, quiet=args.quiet, out_dir=args.out, compact=not args.verbose)
    args.reporter = reporter
    out = Path(args.out)
    result = daily.run(settings, d, store, reporter, out, update=args.provider != "offline",
                       patch_nse=args.provider == "nse", refresh=args.refresh, fresh=args.fresh,
                       journal_cfg=load_section("journal", getattr(args, "config", None)))
    c = result.candidates
    session = dt.date.fromisoformat(c.attrs["session"])
    reporter.blank()                     # the step lines stay; the report starts below them
    fo = cards.load_fo_symbols() if d["show_shorts"] else None
    text = daily.render(result, d, settings.universe, color=use_color(args), fo=fo)
    print(text, flush=True)
    path = out / f"daily_{session.isoformat()}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(daily.render(result, d, settings.universe, color=False, fo=fo) + "\n", encoding="utf-8")
    folder = tables.write_csvs(result, d, out, fo=fo)
    print(f"Saved: {path} and {folder}/ (one CSV per section)", file=sys.stderr)
    try:                                 # once a month: the picks of the forward paper test
        today = strength.today_ist(store)
        with reporter.step("Strength picks") if strength.due(store, out / strength.FILE, today) is not None \
                else contextlib.nullcontext() as step:
            saved = strength.save_due(store, load_universe("all_nse"), out / strength.FILE, today)
            if step is not None:
                step.ok(saved)
    except (OSError, ValueError) as exc:           # never spoils the daily run
        LOGGER.debug("Strength picks: %s", exc)
    try:                                 # printed last, and added to the day's text file
        with reporter.step("Dips in strong stocks") as step:
            block = dips.report(store, load_universe("all_nse"), out / dips.FILE, _listed(args), capital=d["capital"],
                                risk_pct=args.risk_pct, max_position_pct=args.max_position_pct)
            step.ok("below")
        print("\n" + block, flush=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write("\n" + block + "\n")
        text += "\n\n" + block
    except (OSError, ValueError, KeyError) as exc:
        LOGGER.warning("Dips in strong stocks: %s", exc)
    return text


def _listed(args) -> set[str]:
    """Every name in your watch lists."""
    try:
        return {e.name for w in lists.load(getattr(args, "config", None)) if w.path.exists()
                for e in curated.read_list(w.path)}
    except ValueError:
        return set()


def cmd_dips(args) -> str:
    """Limit orders for sharp dips in strong stocks and their paper test (pa_scanner/dips.py). Stored bars only."""
    d = {**DAILY_DEFAULTS, **(_daily(args) or {})}
    text = dips.report(_store(_settings(args)), load_universe("all_nse"), Path(args.out) / dips.FILE, _listed(args),
                       capital=d["capital"], risk_pct=d["risk_pct"], max_position_pct=d["max_position_pct"])
    print(text, flush=True)
    return text


def cmd_strength(args) -> str:
    """The strongest stocks now and the forward paper test (pa_scanner/strength.py). Stored bars only."""
    store = _store(_settings(args))
    text = strength.report(store, load_universe("all_nse"), Path(args.out) / strength.FILE,
                           strength.today_ist(store), _listed(args))
    print(text, flush=True)
    return text


def cmd_band(args) -> str:
    """Every band + Ichimoku cloud pullback setup today as cards (same data and cache as `pa`)."""
    settings = _watchlist(_settings(args))
    d = {**DAILY_DEFAULTS, **(_daily(args) or {})}
    d.update(show_shorts=args.shorts, risk_pct=args.risk_pct, max_position_pct=args.max_position_pct,
             capital=args.capital or d["capital"])
    store = _store(settings)
    reporter = Reporter(stream=sys.stderr, quiet=args.quiet, out_dir=args.out, compact=not args.verbose)
    args.reporter = reporter
    result = daily.run(settings, d, store, reporter, Path(args.out), update=args.provider != "offline",
                       patch_nse=args.provider == "nse", refresh=args.refresh, fresh=args.fresh)
    c = daily.band_candidates(result.candidates)
    session = dt.date.fromisoformat(c.attrs["session"])
    reporter.finish(f"{'Reusing results from ' + (result.saved_at or 'earlier') + ': ' if result.reused else ''}"
                    f"{c.attrs.get('scanned', 0):,} NSE stocks, data as of {cards.long_day(session)}")
    color = use_color(args)
    out = [f"BAND + ICHIMOKU CLOUD PULLBACK  |  {cards.long_day(session)}  |  EMA set {settings.band_ema_set}"
           + ("  |  trendline break required" if settings.band_trendline_required else ""),
           "Not proven: none of the 8 tested variants passed 2022-2024 (output/band_cloud_research.md).", ""]
    sides = [("BUY", None)] + ([("SELL", cards.load_fo_symbols())] if args.shorts else [])
    for side, fo in sides:
        rows = cards.side_rows(c, side, fo=fo)
        out.append(f"{'BUY' if side == 'BUY' else 'SELL (F&O only)'}: {len(rows)}")
        out += cards.side_lines(rows, session, side, args.top or len(rows) or 1, color, d["max_position_pct"],
                                more="pa band --top {n}") + [""]
    text = "\n".join(out).rstrip()
    print(text, flush=True)
    return text


def cmd_mark(args) -> str:
    """pa take / pa skip SYMBOL [note] = journal mark."""
    path = Path(args.out) / journal.JOURNAL_FILE.name
    n = journal.mark(args.symbol, args.command, args.note or "", day=args.date, path=path)
    text = f"Marked {n} row{'s' if n != 1 else ''} of {journal.bare(args.symbol)}: {args.command}"
    print(text)
    return text


def cmd_stock(args) -> str:
    """Everything about one stock today, even if nothing fires."""
    import dataclasses
    from pa_scanner.scanner import skip_check
    settings = _watchlist(_settings(args))
    relaxed = dataclasses.replace(settings, min_price=0.0, min_avg_turnover_cr=0.0,
                                  min_bars=min(settings.min_bars, MIN_BARS_FLOOR),
                                  disabled_source=settings.disabled_source)
    store = _store(settings)
    symbol = args.symbol.upper()
    early_cfg = load_footprints(getattr(args, "config", None))
    levels_cfg = load_section("levels", getattr(args, "config", None))
    rows, candidates = zones.collect(
        relaxed, symbols=[symbol], backtest=True, update=args.provider != "offline", store=store,
        capital=args.capital, risk_per_trade_pct=args.risk_pct, max_position_pct=args.max_position_pct,
        patch_nse=args.provider == "nse", include_disabled=False, early_cfg=early_cfg, events_for=[symbol],
        levels_cfg=levels_cfg)
    note = None
    try:
        check = skip_check(store.load(symbol), settings,
                           dt.date.fromisoformat(candidates.attrs["session"]))
        note = check[2] if check else None
    except FileNotFoundError:
        pass
    trend = fps = None
    try:
        from pa_scanner.engine.bars import prepare
        prepared = prepare(store.load(symbol))
        trend = daily.trend_lines(prepared, settings.band_ema_set)
        try:
            index_close = store.load(MASTER_INDEX)["close"]
        except FileNotFoundError:
            index_close = None
        fps = early.stock_lines(symbol, prepared, index_close, early_cfg, settings.tick)
    except (FileNotFoundError, ValueError, IndexError):
        pass
    try:
        mine = lists.stock_lines(symbol, lists.load(getattr(args, "config", None)))
    except ValueError:
        mine = []
    text = daily.stock_report(symbol, rows, candidates, color=use_color(args),
                              max_position_pct=args.max_position_pct, skip_note=note, trend=trend,
                              footprints=fps, capital=args.capital, risk_pct=args.risk_pct, levels_cfg=levels_cfg,
                              list_lines=mine)
    print(text, flush=True)
    return text


def cmd_curated(args) -> str:
    """pa curated: the list and each stock's stored data; add / remove edit the file."""
    cfg = load_curated(getattr(args, "config", None))
    path = curated.list_path(cfg)
    if args.action in ("add", "remove"):
        if not args.symbol:
            raise ValueError(f"pa curated {args.action} needs a SYMBOL")
        text = (curated.add(path, args.symbol, args.note or "", args.theme or "", args.style or "")
                if args.action == "add" else curated.remove(path, args.symbol))
        print(text)
        return text
    if not path.exists():
        text = f"No curated list at {path}: pa curated add SYMBOL [theme] [style] starts one."
        print(text)
        return text
    store = _store(_settings(args))
    entries = curated.read_list(path)
    hints = curated.store_series(store, [e.name for e in entries])
    resolved = curated.resolve(entries, store, download=False, series=hints)
    rules = themes.load_rules(themes.groups_path(cfg))
    text = curated.show(resolved, path, latest_completed_session(store.clock()), rules)
    print(text)
    return text


LIST_USAGE = 'pa list [NAME [add SYMBOL [call] | remove SYMBOL]]   e.g. pa list "Video picks" add KMEW BUY'


def cmd_list(args) -> str:
    """pa list: every watch list and its counts; pa list NAME: one list and each stock's data
    (stored files only); pa list NAME add SYMBOL [call] / remove SYMBOL: edit its file."""
    words = list(args.words or [])
    watch = lists.load(getattr(args, "config", None))
    store = _store(_settings(args))
    if not words:
        table = [["#", "LIST", "FILE", "SHOW", "STOCKS", "RESOLVED", "NOT FOUND"]]
        for n, wl in enumerate(watch, 1):
            entries = curated.read_list(wl.path) if wl.path.exists() else []
            resolved = (lists.resolve_list(wl, store, download=False, write=False)[0] if entries else [])
            missing = [r.entry.name for r in resolved if not r.ticker]
            rel = wl.path.relative_to(daily.PROJECT_ROOT) if wl.path.is_relative_to(daily.PROJECT_ROOT) else wl.path
            table.append([f"{wl.label}", wl.name, str(rel) + ("" if wl.path.exists() else " (missing)"), wl.show,
                          str(len(entries)), str(sum(1 for r in resolved if r.ticker)), ", ".join(missing) or "-"])
        widths = [max(len(r[k]) for r in table) for k in range(len(table[0]))]
        out = ["WATCH LISTS (config.toml [[lists]]; [curated] is the first unless a list names its file)"]
        out += ["  ".join(c.rjust(w) if k in (4, 5) else c.ljust(w) for k, (c, w) in enumerate(zip(r, widths))).rstrip()
                for r in table]
        out += ["Data: stored files only (`pa` downloads what is missing). " + LIST_USAGE]
        text = "\n".join(out)
        print(text)
        return text
    wl = lists.find(watch, words[0])
    rest = words[1:]
    if rest and rest[0].lower() in ("add", "remove"):
        if len(rest) < 2:
            raise ValueError(f"pa list \"{wl.name}\" {rest[0]} needs a SYMBOL")
        if rest[0].lower() == "add":
            call = rest[2] if len(rest) > 2 else ""
            if len(rest) > 3:
                raise ValueError(LIST_USAGE)
            text = curated.add(wl.path, rest[1], call=call)
        else:
            text = curated.remove(wl.path, rest[1])
        print(text)
        return text
    if rest:
        raise ValueError(LIST_USAGE)
    if not wl.path.exists():
        text = f"No list file at {wl.path}: pa list \"{wl.name}\" add SYMBOL starts one."
        print(text)
        return text
    resolved, _ = lists.resolve_list(wl, store, download=False, write=False)
    rules = themes.load_rules(themes.groups_path({"theme_groups": wl.theme_groups}))
    footer = [f"{wl.name}: {lists.summary(resolved)}"]
    for r in resolved:
        notes = [x for x in (f"symbol {r.renamed_from} -> {lists.written_symbol(r)}" if r.renamed_from else "",
                             f"name {r.name_check}" + (f" ({r.listed})" if r.listed and r.name_check == "confirmed"
                                                      else "") if r.name_check else "",
                             r.splice if (r.bse_rows or r.former_rows or r.splice.startswith("not")) else "",
                             f"price break {r.price_break}" if r.price_break else "") if x]
        if notes:
            footer.append(f"  {r.entry.name}: " + "; ".join(notes))
    footer.append("Data: stored files only (`pa` downloads what is missing and writes confirmed symbols back). "
                  f'Edit: pa list "{wl.name}" add SYMBOL [call] | pa list "{wl.name}" remove SYMBOL')
    text = curated.show(resolved, wl.path, latest_completed_session(store.clock()), rules,
                        title=lists.list_title_text(wl), footer=footer)
    print(text)
    return text


def cmd_help(args) -> str:
    print(daily.HELP)
    return daily.HELP


# ---- zones -------------------------------------------------------------------------------------

def cmd_zones(args) -> str:
    """Stocks in the LuxAlgo discount / premium zone (pa_scanner/zones.py). Same data update,
    filters and progress line as scan; nothing goes to the paper journal."""
    settings = _watchlist(_settings(args))
    reporter = Reporter(stream=sys.stderr, quiet=args.quiet, out_dir=args.out, compact=not args.verbose)
    args.reporter = reporter
    rows, candidates = zones.collect(
        settings, swing_size=args.swing_size, update=args.provider != "offline", store=_store(settings),
        patch_nse=args.provider == "nse", include_disabled=False, reporter=reporter, refresh=args.refresh,
        jobs=worker_count())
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
        cfg = getattr(args, "config", None)
        counts = journal.update(_store(_settings(args)), path, levels_cfg=load_section("levels", cfg),
                                expiry_bars=load_section("journal", cfg)["expiry_bars"])
        text = ("Journal is empty: run a scan first." if not counts else
                "Journal updated: " + ", ".join(f"{n:,} {s}" for s, n in sorted(counts.items())))
    elif args.action == "mark":
        n = journal.mark(args.symbol, args.decision, args.note or "", day=args.date, path=path)
        text = f"Marked {n} row{'s' if n != 1 else ''} of {journal.bare(args.symbol)}: {args.decision}"
    else:                                   # report (also `pa journal` with no action)
        try:
            configured = lists.load(getattr(args, "config", None))
        except ValueError:                  # a broken [[lists]]: the report without those groups
            configured = []
        watch, plans = [w.name for w in configured if not w.curated], [w.name for w in configured if w.show == "all"]
        settings = _settings(args)
        store, cfg = _store(settings), getattr(args, "config", None)
        expiry = load_section("journal", cfg)["expiry_bars"]

        def card(rows) -> str:
            """The trades against the same bets on random stocks; never stops the report."""
            try:
                return scorecard.build(rows, store, load_universe(settings.universe), watch, plans,
                                       min_price=settings.min_price, min_turnover_cr=settings.min_avg_turnover_cr,
                                       min_bars=settings.min_bars,
                                       expiry_bars=expiry)
            except (FileNotFoundError, ValueError) as exc:
                return f"SCORECARD: not available ({exc})"
        text = journal.report(path, watch=watch, plans=plans, scorecard=card, store=store, expiry_bars=expiry)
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
    p.add_argument("--capital", type=float, help="adds a qty column (default: config.toml [daily] capital)")
    p.add_argument("--risk-pct", type=float, help="risk per trade, %% of capital (default: config, 1)")
    p.add_argument("--max-position-pct", type=float,
                   help="cap one position at this %% of capital (default: config, 20)")
    p.add_argument("--top", type=int, help="cards (or table rows) per side (default: config top_buys, 10)")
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
    p.add_argument("--top", type=int, help="rows per section (default: config top_zones)")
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

    money = argparse.ArgumentParser(add_help=False)
    money.add_argument("--capital", type=float, help="rupees (default: config.toml [daily])")
    money.add_argument("--risk-pct", type=float, help="risk per trade, %% of capital (default: config)")
    money.add_argument("--max-position-pct", type=float, help="one position at most this %% (default: config)")

    p = sub.add_parser("daily", parents=[common, money],
                       help="the daily shortlist, one table per module (also: no arguments at all)")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--shorts", action="store_true", help="also sell setups (default: config show_shorts)")
    p.add_argument("--no-color", action="store_true", help="plain text, no ANSI colours")
    p.add_argument("-q", "--quiet", action="store_true", help="no live progress line, just the summary")
    p.add_argument("--fresh", action="store_true", help="rescan even if today's results could be reused")
    p.add_argument("--refresh", action="store_true", help="download every symbol again, then rescan")
    p.set_defaults(func=cmd_daily)

    p = sub.add_parser("band", parents=[common, money],
                       help="every band + Ichimoku cloud pullback setup today, as cards")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--top", type=int, help="cards per side (default: all)")
    p.add_argument("--shorts", action="store_true", help="also the sell setups (F&O stocks only)")
    p.add_argument("--no-color", action="store_true", help="plain text, no ANSI colours")
    p.add_argument("-q", "--quiet", action="store_true", help="no live progress line, just the summary")
    p.add_argument("--fresh", action="store_true", help="rescan even if today's results could be reused")
    p.add_argument("--refresh", action="store_true", help="download every symbol again, then rescan")
    p.set_defaults(func=cmd_band)

    for decision in ("take", "skip"):
        p = sub.add_parser(decision, parents=[common], help=f"journal: you {'took' if decision == 'take' else 'passed on'}"
                                                            " today's trade in SYMBOL")
        p.add_argument("symbol")
        p.add_argument("note", nargs="?", default="")
        p.add_argument("--date", help="the scan date of the rows (default: latest completed session)")
        p.set_defaults(func=cmd_mark)

    p = sub.add_parser("stock", parents=[common, money], help="one stock: setups, zone, order blocks, structure")
    p.add_argument("symbol")
    p.add_argument("--no-color", action="store_true", help="plain text, no ANSI colours")
    p.set_defaults(func=cmd_stock)

    p = sub.add_parser("curated", parents=[common],
                       help="your curated list: show, add SYMBOL [theme] [style], remove SYMBOL")
    p.add_argument("action", nargs="?", choices=("add", "remove"), help="omit to show the list")
    p.add_argument("symbol", nargs="?")
    p.add_argument("theme", nargs="?", default="", help="a fine theme, e.g. defence_electronics")
    p.add_argument("style", nargs="?", default="", help="e.g. high_momentum_growth, sme_high_risk")
    p.add_argument("--note", default="", help="a note (NOTE column)")
    p.set_defaults(func=cmd_curated)

    p = sub.add_parser("list", parents=[common],
                       help='your watch lists: show all, NAME, NAME add SYMBOL [call], NAME remove SYMBOL')
    p.add_argument("words", nargs="*", help='e.g. "Video picks" add KMEW BUY')
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("dips", parents=[common], help="limit orders for sharp dips in strong stocks (paper test)")
    p.set_defaults(func=cmd_dips)

    p = sub.add_parser("strength", parents=[common],
                       help="the strongest stocks now, and a forward paper test of holding them")
    p.set_defaults(func=cmd_strength)

    p = sub.add_parser("help", help="a short cheat sheet")
    p.set_defaults(func=cmd_help)

    p = sub.add_parser("backtest", parents=[common], help="all-history backtest per setup")
    p.add_argument("--universe", choices=UNIVERSES)
    p.add_argument("--max-hold", type=int)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("chart", parents=[common], help="one symbol, every past signal and its result")
    p.add_argument("symbol")
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_chart)

    p = sub.add_parser("journal", help="paper journal: report (default), update, mark")
    p.set_defaults(out=str(OUTPUT_ROOT), config=None, provider="yahoo", verbose=False)
    actions = p.add_subparsers(dest="action")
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
    from_shell = argv is None          # `pa` / python -m: return nothing (sys.exit would print it)
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] == "--fresh":            # pa --fresh [daily flags]
        argv = ["daily", *argv]
    elif argv[0] not in COMMANDS and argv[0] not in ("-h", "--help"):
        argv.insert(0, "scan")
    args = build_parser().parse_args(argv)
    if getattr(args, "config", None) is None:
        ensure_config()                 # config.toml with the [daily] defaults, if missing
    apply_defaults(args)
    # scan keeps the terminal clean (warnings only); backtest/chart show progress
    quiet = args.command in ("daily", "band", "stock", "scan", "zones", "help", "take", "skip",
                             "curated", "list", "strength", "dips") and not getattr(args, "verbose", False)
    logging.basicConfig(level=logging.WARNING if quiet else logging.INFO,
                        format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        result = args.func(args)
        return None if from_shell else result
    except ValueError as exc:
        if args.command not in ("journal", "take", "skip", "curated", "list"):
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
