"""`pa`: the whole daily routine in one command, settings from config.toml [daily].

    a) data update        (the scan's own update: pa_scanner.scanner.scan)
    b) journal update     (outcomes of earlier signals; today's signals recorded)
    c) buy setups         (the scan's cards, pa_scanner/cards.py), then early accumulation
                          (pa_scanner/early.py, engine/footprints.py, config [footprints])
    d) discount zone list (section A of pa_scanner/zones.py)
    e) journal summary

One scan does a), c) and d) together. Its results are cached per session in
output/daily_cache_<date>.pkl and reused (no download, no rescan) only when
ALL of these match (``cache_key``): the session, every effective scan setting
(config.toml + flags, after defaults: Settings fields, capital, risk, position
cap), the universe's symbol list (hash) and the code (hash of pa_scanner/*.py).
Display settings (top_buys, top_zones, show_shorts, show_falling) are not part
of it: changing them re-renders the saved results. Incomplete data (more than
5% of stocks without the session's bar) is never reused. `pa --fresh` forces
a rescan; `pa daily --refresh` also downloads again.
The whole text also goes to output/daily_<date>.txt.

Also here: ``stock_report`` (`pa stock SYMBOL`) and ``HELP`` (`pa help`).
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

from pa_scanner import PROJECT_ROOT, cards, early, journal, zones
from pa_scanner.config import load_footprints
from pa_scanner.data.universe import load_universe
from pa_scanner.data.calendar import latest_completed_session, next_nse_session
from pa_scanner.terminal import (
    BOLD, GREEN, RESET, STALE_WARN_SHARE, YELLOW, completeness_lines, fmt_inr, stock,
)

WIDTH = 78
HELP = """\
pa                      the daily run: new data, buy setups, discount stocks, your journal
pa take SYMBOL [note]   record that you took today's trade in SYMBOL
pa skip SYMBOL [note]   record that you passed on it
pa stock SYMBOL         everything about one stock today: setups, zone, order blocks, structure
pa journal              how the paper trades have done so far
pa zones                the full discount list (pa zones --zone premium for the other end)
pa band                 every band + Ichimoku cloud pullback setup today, as cards
pa scan                 all setups as cards (--table for the wide table, --details for more)
pa help                 this sheet
Settings live in config.toml in the project folder; a flag overrides them for one run,
e.g. pa scan --universe nifty500. Every command lists its flags with -h (pa scan -h)."""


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


def cache_key(settings, daily: dict, session: dt.date, early_cfg: dict | None = None) -> dict:
    fields = {k: v for k, v in dataclasses.asdict(settings).items() if k != "disabled_source"}
    fields["disabled_setups"] = sorted(fields["disabled_setups"] or [])
    return json.loads(json.dumps({
        "session": session.isoformat(), "settings": fields,
        "daily": {k: daily[k] for k in COMPUTE_KEYS}, "footprints": early_cfg,
        "universe": universe_hash(settings.universe), "code": code_version(),
    }, default=str))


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
        if r["kind"] != "signal":
            continue
        out["open"] += r["status"] == "open"
        out["waiting"] += r["status"] in ("", "pending")
        out["closed"] += r["status"] == "closed"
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
        fresh: bool = False, early_cfg: dict | None = None) -> DailyResult:
    """a) + c) + d) in one scan (or the cache), then b) the journal. ``fresh``: ignore the
    cache; ``refresh``: also download every symbol again. ``early_cfg``: config [footprints]
    (read from config.toml if None)."""
    out_dir = Path(out_dir)
    session = latest_completed_session(store.clock())
    early_cfg = load_footprints() if early_cfg is None else early_cfg
    key = cache_key(settings, daily, session, early_cfg)
    path = cache_path(out_dir, session)
    cached = None if (refresh or fresh) else load_cache(path, key)
    saved_at = None
    if cached is not None:
        candidates, rows, saved_at = cached
    else:
        rows, candidates = zones.collect(
            settings, backtest=True, update=update, store=store, capital=daily["capital"],
            risk_per_trade_pct=daily["risk_pct"], max_position_pct=daily["max_position_pct"],
            patch_nse=patch_nse, include_disabled=True, reporter=reporter, refresh=refresh, early_cfg=early_cfg)
        save_cache(path, key, candidates, rows)
    journal_path = Path(journal_path or out_dir / journal.JOURNAL_FILE.name)
    before = journal.read(journal_path)
    with reporter.bar(1, "Journal") as bar:
        journal.update(store, journal_path)
        if record:
            journal.record(candidates, store, journal_path)
        bar.advance(1)
    after = journal.read(journal_path)
    info = journal_changes(before, after)
    signals = [r for r in after if r["kind"] == "signal"]
    closed = [float(r["r_scaled"]) for r in signals if r["status"] == "closed" and r["r_scaled"]]
    days = len({r["added_on"] for r in signals})
    info["summary"] = (f"So far: {len(signals):,} signals over {days} scan day{'s' if days != 1 else ''}, "
                       f"{len(closed):,} closed" + (f", avg R {sum(closed) / len(closed):+.2f} per trade"
                                                    if closed else "")) if signals else None
    return DailyResult(candidates, rows, info, reused=cached is not None, saved_at=saved_at)


# ---- text -------------------------------------------------------------------------------

def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def rule(title: str, char: str = "-") -> str:
    """'---- title -----...' padded to WIDTH."""
    head = f"{char * 4}  {title}  " if char == "=" else f"{char * 4} {title} "
    return head + char * max(4, WIDTH - len(head))


def journal_lines(info: dict) -> list[str]:
    """At most 3 lines."""
    since = (f"since the last run {info['filled']} filled, {info['t1']} hit T1, {info['t2']} hit T2, "
             f"{info['stopped']} stopped")
    out = [f"Open paper trades: {info['open']} ({info['waiting']} waiting for entry); {since}."]
    if info.get("summary"):
        out.append(info["summary"] + ".")
    if info["closed"] < journal.MIN_CLOSED:
        out.append(f"Too early to judge ({info['closed']} closed of ~{journal.MIN_CLOSED} needed).")
    else:
        out.append("Enough closed trades to start judging: run `pa journal` for the full report.")
    return out


def render(result: DailyResult, daily: dict, universe: str, color: bool = False,
           fo: set[str] | None = None) -> str:
    c, rows = result.candidates, result.zone_rows
    attrs = c.attrs
    session = dt.date.fromisoformat(attrs["session"])
    scanned = attrs.get("scanned", 0)
    out = [_paint(rule(f"NSE DAILY  |  {cards.long_day(session)}  |  orders for "
                       f"{cards.short_day(next_nse_session(session))}", "="), BOLD, color),
           f"{universe}: {fmt_inr(scanned, 0)} stocks scanned  |  capital {fmt_inr(daily['capital'], 0)}, risk "
           f"{daily['risk_pct']:g}% ({fmt_inr(daily['capital'] * daily['risk_pct'] / 100, 0)}) per trade",
           "Setups and zones are not proven to make money: use your judgment."]
    out += completeness_lines(attrs, session, color)

    # 1. buy setups
    buys = cards.side_rows(c, "BUY")
    shown = buys.head(daily["top_buys"])
    out += ["", _paint(rule(f"1. BUY SETUPS ({len(buys)})"), BOLD, color)]
    out += cards.side_lines(buys, session, "BUY", daily["top_buys"], color, daily["max_position_pct"],
                            more="pa scan --top {n}")

    # 1a. early accumulation (footprints before the breakout)
    shown_buys = set(shown["symbol"].map(stock)) if not shown.empty else set()
    early_marks = {stock(s): "(also a buy card above)" if stock(s) in shown_buys else "(also a buy setup: pa scan)"
                   for s in (buys["symbol"] if not buys.empty else [])}
    out += early.section(c, daily, session, color, early_marks)
    if daily["show_shorts"]:
        sells = cards.side_rows(c, "SELL", fo=fo)
        out += ["", _paint(rule(f"1b. SELL SETUPS, F&O STOCKS ONLY ({len(sells)})"), BOLD, color)]
        if fo is None:
            out.append(_paint(cards.FO_HELP.format(path=cards.FO_FILE), YELLOW, color))
        out += cards.side_lines(sells, session, "SELL", daily["top_buys"], color, daily["max_position_pct"],
                                fo_warning=fo is None, more="pa scan --shorts --top {n}")

    # 1c. band + cloud pullback (all of them, also those beyond the top cards)
    marks_cards = {stock(s): "(card above)" for s in shown["symbol"]} if not shown.empty else {}
    out += band_section(c, "BUY", "1c. BAND + CLOUD PULLBACK BUYS", max(daily["top_buys"], 15), color, marks_cards)
    if daily["show_shorts"]:
        out += band_section(c, "SELL", "1d. BAND + CLOUD PULLBACK SELLS, F&O ONLY", max(daily["top_buys"], 15),
                            color, fo=fo)

    # 2. discount, turning up
    a, b = zones.select(rows, "discount")
    top = daily["top_zones"]
    marks = {stock(s): "(also a buy setup above)" for s in shown["symbol"]} if not shown.empty else {}
    out += ["", _paint(rule(f"2. STOCKS IN DISCOUNT, TURNING UP ({min(top, len(a))} of {len(a)})"), BOLD, color)]
    if a.empty:
        out.append("None today.")
    else:
        out += zones.table(a.head(top), True, color=color, marks=marks)
        if len(a) > top:
            out.append(f"   {len(a) - top} more: pa zones --top {len(a)}")
    if daily["show_falling"]:
        out += ["", _paint(rule(f"2b. IN DISCOUNT, STILL FALLING ({min(top, len(b))} of {len(b)})"), BOLD, color)]
        out += zones.table(b.head(top), True, color=color, marks=marks) if not b.empty else ["None today."]
    else:
        out.append(f"Also {len(b)} in discount still falling (show_falling = true in config.toml lists them).")
    out.append("Discount = cheap within the recent swing range, not a buy signal.")

    # 3. journal
    out += ["", _paint(rule("3. YOUR PAPER JOURNAL"), BOLD, color)] + journal_lines(result.journal)

    # what next
    example = stock(shown["symbol"].iloc[0]) if not shown.empty else "SYMBOL"
    out += ["", _paint(rule("WHAT TO DO NEXT"), BOLD, color),
            f"pa take {example}".ljust(24) + "record that you took a trade",
            f"pa skip {example}".ljust(24) + "record that you passed",
            "pa help".ljust(24) + "all commands"]
    return "\n".join(out)


# ---- band + cloud pullback ------------------------------------------------------------------

BAND_SETUPS = cards.BAND_SETUPS


def band_candidates(candidates: pd.DataFrame) -> pd.DataFrame:
    """Only the band + cloud pullback rows (attrs kept)."""
    if candidates.empty or "setup" not in candidates:
        return candidates
    out = candidates[candidates["setup"].isin(BAND_SETUPS)].copy()
    out.attrs = dict(candidates.attrs)
    return out


def band_table(rows: pd.DataFrame, long: bool = True, marks: dict | None = None) -> list[str]:
    """One line per stock: rating, entry, stop, T3, days since the breakout, H1/H2, trendline, trend."""
    import re
    marks = marks or {}
    head = (f" #  {'STOCK':<12}{'RATING':>7}  {'BUY ABOVE' if long else 'SELL BELOW':>10}  {'STOP':>10}  "
            f"{'RISK':>5}  {'T3':>10}  {'BROKE OUT':>9}  {'BAR':<6} {'TRENDLINE':<9}  TREND")
    out = [head]
    for n, (_, r) in enumerate(rows.iterrows(), 1):
        tags = cards._tags(r)
        ago = next((m.group(1) for t in tags if (m := re.match(r"band breakout (\d+) bars ago", t))), "?")
        bar = next((t for t in tags if re.fullmatch(r"(High|Low) [12]", t)), "")
        bar = bar.replace("High ", "H").replace("Low ", "L")
        trend = cards.trend_text(r) or ""
        trend = trend.replace(" EMAs up", "").replace("Band ", "band ").replace(" up", "")
        out.append(f"{n:>2}  {stock(r['symbol']):<12}{int(r['total']):>4}/30  {fmt_inr(r['entry_stop']):>10}  "
                   f"{fmt_inr(r['stop_loss']):>10}  {r['risk_pct']:>4.1f}%  {fmt_inr(r['t3']):>10}  "
                   f"{ago + 'd ago':>9}  {bar:<6} {'yes' if 'trendline break' in tags else 'no':<9}  {trend}"
                   + (f"  {marks[stock(r['symbol'])]}" if stock(r["symbol"]) in marks else ""))
    return out


def band_section(c: pd.DataFrame, side: str, title: str, top: int, color: bool,
                 marks: dict | None = None, fo: set[str] | None = None) -> list[str]:
    rows = cards.side_rows(band_candidates(c), side, fo=fo if side == "SELL" else None)
    out = ["", _paint(rule(f"{title} ({len(rows)})"), BOLD, color)]
    if rows.empty:
        return out + ["None today."]
    out += band_table(rows.head(top), long=side == "BUY", marks=marks)
    if len(rows) > top:
        out.append(f"   {len(rows) - top} more: pa band")
    out.append("Breakout above the EMA band and the cloud, then a pullback; full cards: pa band. "
               "Not proven: none of 8 variants passed the 2022-2024 test.")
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
        out.append(f"  {'Cloud'.ljust(12)}close {f['cloud_pos'].iat[i]} the cloud "
                   f"({'green' if f['cloud_green'].iat[i] else 'red'}): top {fmt_inr(f['cloud_top'].iat[i])}, "
                   f"bottom {fmt_inr(f['cloud_bottom'].iat[i])}")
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
                 trend: list[str] | None = None) -> str:
    """One stock: zone, structure, order blocks, liquidity, and a card per setup today."""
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
    else:
        r = match.iloc[0]
        out.append(_paint(f"{name}  |  {cards.long_day(session)}  |  close {fmt_inr(r['close'])}", BOLD, color))
        if skip_note:
            out.append(_paint(f"Note: {skip_note}; the daily run skips this stock.", YELLOW, color))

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
    if trend:
        out += trend
    out.append("")
    setups = []
    for side in ("BUY", "SELL"):
        found = cards.side_rows(candidates, side)
        found = found[found["symbol"].map(stock) == name] if not found.empty else found
        setups += [row for _, row in found.iterrows()]
    if not setups:
        out.append("No setup fires today.")
    for n, row in enumerate(setups, 1):
        out += cards.card(n, row, session, color, max_position_pct) + [""]
    if out[-1] == "":
        out.pop()
    return "\n".join(out)
