"""`pa`: the whole daily routine in one command, settings from config.toml [daily].

    0) watch lists        (pa_scanner/lists.py: config [[lists]], [curated] first; each
                          stock's ticker found, by company name when its symbol has no
                          data; one step line per list: "Curated", "Video picks")
    a) data update        (the scan's own update: pa_scanner.scanner.scan; the curated
                          stocks are always scanned, without the price / turnover filters)
    b) journal update     (outcomes of earlier signals; today's signals recorded, rows of
                          curated stocks with curated = true; ZONE / EVENT provisional levels
                          as kind "provisional")
    c) one compact table per module (pa_scanner/tables.py): 0 my curated stocks (and
       0b, 0c, ... one section per other watch list), 1 price action + SMC setups, 2 early accumulation, 3 band + cloud pullbacks,
       4 discount zones turning up, 5 journal (2 lines); each section also as CSV in
       output/<date>/

One scan does a), c) and d) together. Its results are cached per session in
output/daily_cache_<date>.pkl and reused (no download, no rescan) only when
ALL of these match (``cache_key``): the session, every effective scan setting
(config.toml + flags, after defaults: Settings fields, capital, risk, position
cap), the universe's symbol list (hash), the curated stocks scanned (their
tickers) and the code (hash of pa_scanner/*.py).
Display settings (top_buys, top_zones, show_shorts, show_falling) are not part
of it: changing them re-renders the saved results. Incomplete data (more than
5% of stocks without the session's bar) is never reused. `pa --fresh` forces
a rescan; `pa daily --refresh` also downloads again.
The whole text also goes to output/daily_<date>.txt.

Also here: ``stock_report`` (`pa stock SYMBOL`, the one place with the full cards)
and ``HELP`` (`pa help`).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import pickle
import textwrap
from pathlib import Path

import pandas as pd

from pa_scanner import (PROJECT_ROOT, cards, curated, early, journal, lists, provisional, tables, themes,
                        watch_plan, zones)
from pa_scanner.config import load_curated, load_footprints, load_section, load_view
from pa_scanner.data.bse import bse_ticker
from pa_scanner.data.universe import load_universe
from pa_scanner.data.calendar import latest_completed_session
from pa_scanner.scanner import worker_count
from pa_scanner.terminal import (
    BOLD, RESET, STALE_WARN_SHARE, YELLOW, fmt_inr, stock,
)

WIDTH = 78
HELP = """\
pa                      the daily shortlist: TODAY'S FOCUS, then one table per module (CSV in output/<date>/)
pa --fresh              the same, rescanning even if today's results could be reused
pa stock SYMBOL         every detail of one stock: entry, stop, targets, quantity, why,
                        watch out, trend, zone, order blocks, MTF grid, footprints
pa take SYMBOL [note]   record that you took today's trade in SYMBOL
pa skip SYMBOL [note]   record that you passed on it
pa journal              did the picks beat the same bets on random stocks? (scorecard, then detail)
pa dips                 limit orders for sharp dips, and their paper test (not for real money)
pa strength             the 25 strongest stocks, and a paper test of holding them month by month
pa curated              your curated list (config.toml [curated] file) and each stock's data
pa curated add SYMBOL [theme] [style]   /   pa curated remove SYMBOL
pa list                 every watch list (config.toml [[lists]]) and its counts
pa list "Video picks"   one list and each stock's data
pa list "Video picks" add SYMBOL [call]   /   pa list "Video picks" remove SYMBOL
pa help                 this sheet
Settings (rows per section, capital, universe, level check, focus block, ...) live in config.toml
in the project folder: [daily], [levels], [early], [focus], [journal], [curated], [[lists]], [footprints]."""


@dataclasses.dataclass
class DailyResult:
    candidates: pd.DataFrame
    zone_rows: pd.DataFrame
    journal: dict
    reused: bool = False
    saved_at: str | None = None


# ---- run --------------------------------------------------------------------------------

COMPUTE_KEYS = ("capital", "risk_pct", "max_position_pct")     # [daily] values that change the results


def code_version() -> str:
    """Hash of every pa_scanner source file: any code change means a rescan."""
    digest = hashlib.sha256()
    for path in sorted((PROJECT_ROOT / "pa_scanner").rglob("*.py")):
        digest.update(str(path.relative_to(PROJECT_ROOT)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def universe_hash(name: str) -> str:
    return hashlib.sha256("\n".join(load_universe(name)).encode()).hexdigest()[:16]


def cache_key(settings, daily: dict, session: dt.date, early_cfg: dict | None = None,
              always: list[str] | None = None, splice: list[str] | None = None,
              levels_cfg: dict | None = None) -> dict:
    fields = {k: v for k, v in dataclasses.asdict(settings).items() if k != "disabled_source"}
    fields["disabled_setups"] = sorted(fields["disabled_setups"] or [])
    return json.loads(json.dumps({
        "session": session.isoformat(), "settings": fields,
        "daily": {k: daily[k] for k in COMPUTE_KEYS}, "footprints": early_cfg, "levels": levels_cfg,
        "universe": universe_hash(settings.universe), "curated": sorted(always or []),
        "spliced": sorted(splice or []), "code": code_version(),
    }, default=str))


def resolve_lists(store, reporter, watch: list, download: bool) -> tuple[list, dict, list[dict]]:
    """(resolved stocks of every list, the curated list's info, one info per list) for the
    watch lists ``watch`` (lists.load): one step line per list with a file ("Curated" for
    the curated list, else its name). A stock's theme comes from any list that has one."""
    directory = None
    infos, resolved_all = [], []
    for wl in watch:
        path = wl.path
        info = {"file": str(path), "entries": [], "summary": "", "max_rows": wl.max_rows, "name": wl.name,
                "show": wl.show, "show_watch": wl.show_watch, "about": wl.about, "points": wl.points,
                "why": wl.why, "curated": wl.curated, "label": wl.label, "key": wl.key}
        infos.append(info)
        if not path.exists():
            continue
        with reporter.step("Curated" if wl.curated else wl.name) as step:
            entries = curated.read_list(path)
            if directory is None and any(e.company for e in entries):
                directory = lists.make_directory(download)
            resolved, written = lists.resolve_list(wl, store, download=download, directory=directory)
            info["resolved"] = resolved
            info["summary"] = lists.summary(resolved, curated_style=wl.curated, written=written)
            resolved_all += resolved
            step.ok(info["summary"])
    themes_by = {}
    for info in infos:
        for r in info.get("resolved") or []:
            if r.symbol and r.entry.theme:
                themes_by.setdefault(r.symbol, r.entry.theme)
    rules = None
    for wl, info in zip(watch, infos):
        resolved = info.pop("resolved", None) or []
        if rules is None:
            rules = themes.load_rules(themes.groups_path({"theme_groups": wl.theme_groups}))
        for r in resolved:
            if not r.entry.theme and r.symbol in themes_by:
                r.entry.theme = themes_by[r.symbol]
        info["entries"] = curated.with_groups([r.as_dict() for r in resolved], rules)
    cur = next((i for i in infos if i["curated"]), None)
    return resolved_all, cur or {"file": "", "entries": [], "summary": "", "max_rows": 0}, infos


def resolve_curated(store, reporter, cfg: dict, download: bool) -> tuple[list, dict]:
    """(resolved entries, attrs["curated"]) for the list in ``cfg`` (config [curated]); one
    "Curated" step line. No file: no line, an empty list."""
    path = curated.list_path(cfg)
    info = {"file": str(path), "entries": [], "summary": "", "max_rows": int(cfg.get("max_rows", 0))}
    if not path.exists():
        return [], info
    with reporter.step("Curated") as step:
        entries = curated.read_list(path)
        hints = curated.store_series(store, [e.name for e in entries])
        resolved = curated.resolve(entries, store, download=download, series=hints)
        info["summary"] = curated.summary(resolved)
        rules = themes.load_rules(themes.groups_path(cfg))
        info["entries"] = curated.with_groups([r.as_dict() for r in resolved], rules)
        step.ok(info["summary"])
    return resolved, info


def cache_path(out_dir: Path, session: dt.date) -> Path:
    return Path(out_dir) / f"daily_cache_{session.isoformat()}.pkl"


def load_cache(path: Path, key: dict):
    """(candidates, zone rows, saved at) if ``path`` was written with ``key`` from complete data,
    else None."""
    if not path.exists():
        return None
    try:
        with path.open("rb") as handle:
            saved = pickle.load(handle)
    except Exception:
        return None
    if saved.get("key") != key:
        return None
    candidates, rows = saved["candidates"], saved["zone_rows"]
    candidates.attrs = saved["attrs"]
    a = candidates.attrs
    late = (a.get("stale") or 0) > STALE_WARN_SHARE * (a.get("with_data") or 0)   # a few suspended stocks are fine
    if a.get("data_as_of") != a.get("session") or late:
        return None                       # the data was late: try the update again
    return candidates, rows, saved.get("saved_at")


def save_cache(path: Path, key: dict, candidates: pd.DataFrame, rows: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as handle:
        pickle.dump({"key": key, "candidates": candidates, "attrs": dict(candidates.attrs),
                     "zone_rows": rows, "saved_at": dt.datetime.now().strftime("%H:%M")}, handle)
    tmp.replace(path)


def journal_changes(before: list[dict], after: list[dict]) -> dict:
    """Signal rows only: open / waiting now, and what changed between the two reads
    (filled, T1 hit, T2 hit, stopped = the T1 run closed at a loss)."""
    old = {journal.key(r): r for r in before}
    out = dict(open=0, waiting=0, filled=0, t1=0, t2=0, stopped=0, closed=0)
    for r in after:
        if r["kind"] != "signal" or journal.is_invalid(r):
            continue
        out["open"] += r["status"] == "open"
        out["waiting"] += r["status"] in ("", "pending")
        out["closed"] += bool(r["r_scaled"])
        prev = old.get(journal.key(r), {})
        if r["fill_date"] and not prev.get("fill_date"):
            out["filled"] += 1
        if r["r_t1"] and not prev.get("r_t1"):
            if float(r["r_t1"]) > 0:
                out["t1"] += 1
            else:
                out["stopped"] += 1
        if r["r_t2"] and not prev.get("r_t2") and float(r["r_t2"]) > 0:
            out["t2"] += 1
    return out


def run(settings, daily: dict, store, reporter, out_dir: Path, update: bool = True, patch_nse: bool = False,
        refresh: bool = False, journal_path: Path | None = None, record: bool = True,
        fresh: bool = False, early_cfg: dict | None = None, curated_cfg: dict | None = None,
        journal_cfg: dict | None = None, lists_cfg: list | None = None) -> DailyResult:
    """0) the watch lists, a) + c) + d) in one scan (or the cache), then b) the journal.
    ``fresh``: ignore the cache; ``refresh``: also download every symbol again. ``early_cfg``:
    config [footprints], ``curated_cfg``: config [curated], ``lists_cfg``: the watch lists
    (lists.load; from config.toml with ``curated_cfg`` as [curated] if None), ``journal_cfg``:
    config [journal], ``daily["view"]``: config.load_view() (each read from config.toml if None)."""
    out_dir = Path(out_dir)
    session = latest_completed_session(store.clock())
    early_cfg = load_footprints() if early_cfg is None else early_cfg
    curated_cfg = load_curated() if curated_cfg is None else curated_cfg
    watch = lists.load(curated_cfg=curated_cfg) if lists_cfg is None else lists_cfg
    journal_cfg = load_section("journal") if journal_cfg is None else journal_cfg
    view = daily.get("view") or load_view()
    levels_cfg = view["levels"]
    resolved, curated_info, list_infos = resolve_lists(store, reporter, watch, download=update)
    always = list(dict.fromkeys(r.symbol for r in resolved if r.status == "ok"))
    splice = {r.symbol: (r.former or bse_ticker(r.symbol)) for r in resolved
              if r.status == "ok" and (r.bse_rows or r.former_rows)}
    key = cache_key(settings, daily, session, early_cfg, always,
                    [s if v == bse_ticker(s) else f"{s}<{v}" for s, v in splice.items()], levels_cfg)
    path = cache_path(out_dir, session)
    started = reporter.clock()
    cached = None if (refresh or fresh) else load_cache(path, key)
    saved_at = None
    if cached is not None:
        candidates, rows, saved_at = cached
        candidates.attrs["curated"] = curated_info
        candidates.attrs["lists"] = list_infos
    else:
        failures_before = reporter.failures_shown
        try:
            rows, candidates = zones.collect(
                settings, backtest=True, update=update, store=store, capital=daily["capital"],
                risk_per_trade_pct=daily["risk_pct"], max_position_pct=daily["max_position_pct"],
                patch_nse=patch_nse, include_disabled=True, reporter=reporter, refresh=refresh,
                early_cfg=early_cfg, scan_step=False, always=always,
                splice=splice if any(v != bse_ticker(k) for k, v in splice.items()) else list(splice),
                levels_cfg=levels_cfg, jobs=worker_count())
        except Exception as exc:
            if reporter.failures_shown == failures_before:     # not already a ✗ line (update steps)
                reporter.failed("Scan", f"{type(exc).__name__}: {exc}")
            raise
        candidates.attrs["curated"] = curated_info
        candidates.attrs["lists"] = list_infos
        save_cache(path, key, candidates, rows)
        started = candidates.attrs.get("scan_started", started)
    reporter.done("Scan", scan_text(DailyResult(candidates, rows, {}), daily, saved_at if cached else None),
                  reporter.clock() - started)
    journal_path = Path(journal_path or out_dir / journal.JOURNAL_FILE.name)
    before = journal.read(journal_path)
    with reporter.step("Journal updated") as step:
        audited = journal.needs_audit(journal_path)
        journal.update(store, journal_path, expiry_bars=journal_cfg["expiry_bars"], levels_cfg=levels_cfg)
        if audited:
            before = journal.read(journal_path)          # the re-scored rows: "since the last run" stays honest
        added = {}
        if record:
            plans = journal.plan_rows(tables.plan_rows(DailyResult(candidates, rows, {}), daily), candidates)
            added = journal.record(candidates, store, journal_path, levels_cfg=levels_cfg,
                                   provisional=journal.provisional_rows(rows, candidates), plans=plans)
        after = journal.read(journal_path)
        new_rows = len(after) - len(before)
        left_out = sum((added.get("skipped") or {}).values())
        step.ok(f"{new_rows:,} new row{'s' if new_rows != 1 else ''}"
                + (f", {left_out:,} not logged (invalid levels or already logged)" if left_out else "")
                + (", audited: invalid rows marked, every row re-scored (pa journal)" if audited else ""))
    info = journal_changes(before, after)
    signals = [r for r in after if r["kind"] == "signal" and r.get("rule_ok") != "false"
               and not journal.is_invalid(r)]
    marked = [float(r["r_now"] or r["r_scaled"]) for r in signals if r["r_now"] or r["r_scaled"]]
    closed = sum(1 for r in signals if r["r_scaled"])
    dates = sorted({r["added_on"] for r in signals})
    days = len(dates)
    info["too_early"] = journal.too_early(closed, dates)
    info["summary"] = (f"So far: {len(signals):,} signals over {days} scan day{'s' if days != 1 else ''}, "
                       f"{len(marked):,} filled"
                       + (f" ({closed:,} closed), avg R now {sum(marked) / len(marked):+.2f} per trade"
                          if marked else "")) if signals else None
    return DailyResult(candidates, rows, info, reused=cached is not None, saved_at=saved_at)


def scan_text(result: DailyResult, daily: dict, reused_from: str | None = None) -> str:
    """The scan step line: stocks scanned and the row count of each table section."""
    counts = {k: len(v[2]) for k, v in tables.sections(result, daily).items() if isinstance(k, int)}
    text = (f"{result.candidates.attrs.get('scanned', 0):,} stocks, {counts.get(1, 0):,} setups, "
            f"{counts.get(2, 0):,} early, {counts.get(3, 0):,} band, {counts.get(4, 0):,} zones")
    attrs = result.candidates.attrs
    if tables.list_infos(attrs):
        for lv in tables.list_views(result, daily, tables.sections(result, daily)):
            info = lv["info"]
            if not info.get("entries"):
                continue
            if info.get("curated"):
                text += f", {len(lv['rows']):,} curated"
            else:
                firing = sum(1 for r in lv["all"] if r["what"] != tables.QUIET and not r.get("check"))
                planned = sum(1 for r in lv["all"] if r.get("plan_kind"))
                text += (f", {info['name']} {firing} of {len(info['entries'])} with a signal"
                         + (f", {planned} with a plan" if planned else ""))
    if reused_from is not None:
        return f"reused the results saved at {reused_from} (same data and settings), {text}; pa --fresh to rescan"
    return text


# ---- text -------------------------------------------------------------------------------

def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def render(result: DailyResult, daily: dict, universe: str = "", color: bool = False,
           fo: set[str] | None = None) -> str:
    """The shortlist text (pa_scanner/tables.py). ``universe`` is kept for callers; not shown."""
    return tables.render(result, daily, color=color, fo=fo)


# ---- band + cloud pullback ------------------------------------------------------------------

BAND_SETUPS = cards.BAND_SETUPS


def band_candidates(candidates: pd.DataFrame) -> pd.DataFrame:
    """Only the band + cloud pullback rows (attrs kept)."""
    if candidates.empty or "setup" not in candidates:
        return candidates
    out = candidates[candidates["setup"].isin(BAND_SETUPS)].copy()
    out.attrs = dict(candidates.attrs)
    return out


# ---- pa stock ------------------------------------------------------------------------------

def trend_lines(prepared: pd.DataFrame, ema_set: str = "20-60") -> list[str]:
    """`pa stock` block: band EMAs and state, cloud, trendline points, the 5 x 5 MTF grid."""
    from pa_scanner.engine import band_cloud
    from pa_scanner.engine.ema_band import TIMEFRAMES
    f = band_cloud.features(prepared, ema_set)
    i = len(f) - 1
    lengths = f.attrs["lengths"]
    lead = " " * 14

    def day(bar: int) -> str:
        return cards.short_day(prepared.index[int(bar)].date())

    emas = [f"EMA {L} {fmt_inr(f[f'ema_{L}'].iat[i])} {'up' if f[f'ema_{L}_up'].iat[i] else 'down'}"
            for L in lengths]
    out = [f"  {'Band'.ljust(12)}{f['band_state'].iat[i]}, {int(f['up_count'].iat[i])}/{len(lengths)} EMAs up "
           f"(EMA {ema_set}): top {fmt_inr(f['band_top'].iat[i])}, bottom {fmt_inr(f['band_bottom'].iat[i])}"]
    out += [lead + x for x in cards._join_parts(emas, cards.TEXT_WIDTH - 14)]
    if f["cloud_pos"].iat[i]:
        colour = lambda green: "green" if green else "red"                # noqa: E731
        out.append(f"  {'Cloud'.ljust(12)}close {f['cloud_pos'].iat[i]} the cloud: top {fmt_inr(f['cloud_top'].iat[i])}, "
                   f"bottom {fmt_inr(f['cloud_bottom'].iat[i])}")
        out.append(f"{lead}under today: {colour(f['cloud_green'].iat[i])} (span A {fmt_inr(f['cloud_a'].iat[i])}, "
                   f"span B {fmt_inr(f['cloud_b'].iat[i])}, computed 26 sessions ago)")
        out.append(f"{lead}ahead: {colour(f['ahead_green'].iat[i])} (span A {fmt_inr(f['span_a'].iat[i])}, "
                   f"span B {fmt_inr(f['span_b'].iat[i])}, computed today, drawn 26 bars ahead)")
    else:
        out.append(f"  {'Cloud'.ljust(12)}not formed yet (needs 78 bars)")
    for label, pre, kind, word in (("Trendline", "dl_", "down", "trendline_break_up"),
                                   ("", "ul_", "up", "trendline_break_down")):
        if f[pre + "p1_bar"].iat[i] < 0:
            text = f"no {kind} trendline (the last two swing {'highs' if kind == 'down' else 'lows'} " \
                   f"are not {'falling' if kind == 'down' else 'rising'})"
        else:
            hits = f.index[f[word].to_numpy() & (f[pre + "p2_bar"].to_numpy() == f[pre + "p2_bar"].iat[i])]
            broke = (f"; closed {'above' if kind == 'down' else 'below'} it on {cards.short_day(hits[-1].date())}"
                     if len(hits) else "")
            text = (f"{kind}: {fmt_inr(f[pre + 'p1'].iat[i])} on {day(f[pre + 'p1_bar'].iat[i])} -> "
                    f"{fmt_inr(f[pre + 'p2'].iat[i])} on {day(f[pre + 'p2_bar'].iat[i])}, "
                    f"today {fmt_inr(f[pre + 'value'].iat[i])}{broke}")
        out.append(f"  {label.ljust(12)}{text}")
    grid = f.attrs["mtf"]
    total = int(f["mtf_up_count"].iat[i])
    out.append(f"  {'MTF'.ljust(12)}{total}/{5 * len(lengths)} up (current 2-day bar, week and month as of "
               "the last close)")
    out.append(lead + "     " + "".join(f"{L:>6}" for L in lengths))
    for tf in TIMEFRAMES:
        out.append(lead + f"{tf:<5}" + "".join(f"{'up' if grid[f'{tf}_{L}'][i] else 'down':>6}" for L in lengths))
    return out


def stock_report(symbol: str, rows: pd.DataFrame, candidates: pd.DataFrame, color: bool = False,
                 max_position_pct: float | None = 20, skip_note: str | None = None,
                 trend: list[str] | None = None, footprints: list[str] | None = None,
                 capital: float | None = None, risk_pct: float = 1.0, levels_cfg: dict | None = None,
                 list_lines: list[str] | None = None) -> str:
    """The one place for detail: the watch lists it is in (``list_lines``: Call, When, Note;
    lists.stock_lines), zone, structure, order blocks, liquidity, trend (band, cloud,
    trendlines, MTF grid), footprints, and the full card of every module that fires today
    (price action / SMC, band + cloud, early accumulation)."""
    name = stock(symbol.upper())
    session = dt.date.fromisoformat(candidates.attrs["session"])
    match = rows[rows["symbol"] == name] if not rows.empty else rows
    out = []
    if match.empty:
        reason = next((r["detail"] for r in candidates.attrs.get("skipped_rows", [])
                       if stock(r["symbol"]) == name), None)
        if skip_note:
            out.append(f"{name}: {skip_note}; the daily run skips this stock.")
        out.append(f"{name}: no zone data" + (f" ({reason})." if reason else
                                               " (no confirmed LuxAlgo swing range in the bars available)."))
        out += list_lines or []
    else:
        r = match.iloc[0]
        out.append(_paint(f"{name}  |  {cards.long_day(session)}  |  close {fmt_inr(r['close'])}", BOLD, color))
        if skip_note:
            out.append(_paint(f"Note: {skip_note}; the daily run skips this stock.", YELLOW, color))
        out += list_lines or []

        def ob(side: str) -> str:
            if not r[f"{side}_ob_source"]:
                return "none unmitigated"
            where = "inside" if r[f"{side}_ob_inside"] else \
                f"{r[f'{side}_ob_distance_atr']:.1f} ATR {'below' if side == 'bull' else 'above'}"
            fresh = ", fresh" if r[f"{side}_ob_fresh"] else ""
            return (f"{where} ({r[f'{side}_ob_source']} {fmt_inr(r[f'{side}_ob_bottom'])} - "
                    f"{fmt_inr(r[f'{side}_ob_top'])}{fresh})")

        bias = {1: "up", -1: "down", 0: "none yet"}
        liquidity = []
        for level, swept, label in ((r["eql"], r["sweep_low"], "equal lows"), (r["eqh"], r["sweep_high"], "equal highs")):
            if not pd.isna(level):
                liquidity.append(f"{label} at {fmt_inr(level)}" + (" (swept and reclaimed)" if swept else ""))
            elif swept:
                liquidity.append(f"swing {'low' if label == 'equal lows' else 'high'} swept and reclaimed")
        lines = [
            ("Zone", f"{r['zone']}: {r['pos']:.0f}% of the swing range {fmt_inr(r['bottom'])} - {fmt_inr(r['top'])} "
                     f"(to bottom {r['to_bottom']:+.1f}%, to equilibrium {r['to_eq']:+.1f}%, to top {r['to_top']:+.1f}%)"),
            ("Structure", f"swing {bias.get(int(r['swing_bias']), '?')} (last {zones._ago(r['swing_event']) or '-'}), "
                          f"internal {bias.get(int(r['internal_bias']), '?')} (last {zones._ago(r['internal_event']) or '-'}); "
                          f"low {r['bottom_strength'] or '-'}, high {r['top_strength'] or '-'}"),
            ("Bullish OB", ob("bull")),
            ("Bearish OB", ob("bear")),
            ("Liquidity", "; ".join(liquidity) or "no equal highs/lows near, no sweep"),
            ("In short", zones.explain(r, long=r["pos"] <= 50)),
        ]
        for label, text in lines:
            body = textwrap.wrap(text, cards.TEXT_WIDTH - 14) if label == "In short" else [text]
            out.append(f"  {label.ljust(12)}{body[0]}")
            out += [" " * 14 + x for x in body[1:]]
    zone_levels = None
    if not match.empty:
        z = match.iloc[0]
        if z["zone"] in ("Discount", "Lower half") and zones.turning(z, True):   # a section 4 row
            zone_levels = provisional.unflat(z)
    happened = next((v for k, v in (candidates.attrs.get("curated_events") or {}).items() if stock(k) == name), {})
    out += provisional.report_lines(zone_levels, (happened or {}).get("levels"))
    out += watch_plan.report_lines((happened or {}).get("plan"))
    if trend:
        out += trend
    if footprints:
        out += footprints
    out.append("")
    setups = []
    for side in ("BUY", "SELL"):
        found = cards.side_rows(candidates, side)
        found = found[found["symbol"].map(stock) == name] if not found.empty else found
        setups += [row for _, row in found.iterrows()]
    mine = [r for r in early.rows(candidates) if stock(r["symbol"]) == name and r["stage"] in early.STAGE_ORDER
            and not pd.isna(r.get("stop", float("nan")))]
    if not setups and not mine:
        out.append("No setup fires today.")
    from pa_scanner.levels import cap_t3, check_levels

    def verdict(side, close, entry, sl, t1, t2, t3) -> list[str]:
        """'Not in pa: close below SL' under a card whose levels fail the check (config [levels])."""
        t3, _ = cap_t3(side, entry, sl, t3, levels_cfg)
        ok, reason = check_levels(side, close, entry, sl, t1, t2, t3, levels_cfg)
        return [] if ok else [_paint(f"{' ' * cards.INDENT}Not in pa: {reason} (config [levels]; "
                                     "pa_scanner/levels.py)", YELLOW, color)]

    for n, row in enumerate(setups, 1):
        out += cards.card(n, row, session, color, max_position_pct)
        out += verdict(row["side"], row["close"], row["entry_stop"], row["stop_loss"], row["t1"], row["t2"],
                       row["t3"]) + [""]
    for n, r in enumerate(mine, len(setups) + 1):
        out += early.card(n, r, session, color, capital, risk_pct, max_position_pct)
        out += verdict("BUY", r["close"], r["entry"], r["stop"], r["t1"], r["t2"], r["t3"]) + [""]
    if out[-1] == "":
        out.pop()
    return "\n".join(out)
