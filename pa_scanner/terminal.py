"""Plain-text scan output for the terminal (ANSI colours optional, no dependencies).

A WATCHLIST, not a ranking: validation found no proven edge (output/
edge_research.md), so every setup is shown and the reader judges. Per side a
table sorted by the TOTAL rating (PA + SMC + OB, pa_scanner/ratings.py), then
confluence, then lower RISK%; HIST R / HIST WIN% (the backtest record) are
shown greyed as context only. --details prints each row's rating tags under it.
Numbers use the Indian format (1,23,456.78).
"""

from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pandas as pd

from pa_scanner.engine.setups import SETUP_NAMES, SETUPS

MIN_STOCK_TRADES = 10          # below this, N, WIN% and EDGE come from the whole universe
MIN_EDGE = None                # default --min-edge: off
GREEN, RED, YELLOW, BOLD, DIM, RESET = (
    "\033[32m", "\033[31m", "\033[33m", "\033[1m", "\033[2m", "\033[0m")
STALE_WARN_SHARE = 0.05        # warn when more than 5% of stored symbols are behind
WATCHLIST = "WATCHLIST: setups are not proven to have an edge. Use your own judgment."
RATINGS = "Ratings: PA + SMC + OB, 0-30. Not proven to predict returns."
SCORE_COLUMNS = ("pa", "smc", "ob", "total")
FILTER_LEGEND = ("FILTERS = Brooks context passed at the signal bar (context, not a score): F1 market always-in, "
                 "F2 strong trend, F3 not barbwire, F4 good signal bar, F5 at the EMA (pullbacks only), "
                 "F6 relative strength vs Nifty.")
FOOTER = "Entries are stop orders for the next session. If not triggered, the setup is cancelled. Not investment advice."
SKIP_LABELS = {
    "low_price": "low price", "low_turnover": "low turnover", "too_few_bars": "short history",
    "corporate_action": "corporate action",
    "stale": "no bar for the session", "no_data": "no data", "error": "errors",
}


def fmt_inr(value, decimals: int = 2) -> str:
    """Indian digit grouping: 1234567.891 -> '12,34,567.89'."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    sign = "-" if value < 0 else ""
    text = f"{abs(value):.{decimals}f}"
    whole, _, frac = text.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{sign}{whole}.{frac}" if decimals else f"{sign}{whole}"


def _count(value) -> str:
    return "?" if value is None else fmt_inr(value, 0)


def setup_name(setup: str) -> str:
    return SETUP_NAMES.get(setup, setup)


def stock(symbol: str) -> str:
    return symbol[:-3] if symbol.endswith(".NS") else symbol


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def history(row) -> tuple[int, float, float, bool]:
    """(N, win rate, edge, is_universe): the stock's own record for the setup when it has
    at least 10 trades, else the whole universe's."""
    if row["stock_trades"] >= MIN_STOCK_TRADES:
        return int(row["stock_trades"]), row["stock_win_rate"], row["stock_avg_r"], False
    return int(row["universe_trades"]), row["universe_win_rate"], row["universe_avg_r"], True


def with_history(candidates: pd.DataFrame) -> pd.DataFrame:
    """Candidates plus n / win / edge / universe columns (see history)."""
    out = candidates.copy()
    if "disabled" not in out:
        out["disabled"] = False
    if "filters" not in out:
        out["filters"] = ""
    out["filters"] = out["filters"].fillna("").astype(str)
    out["n_filters"] = (out["n_filters"] if "n_filters" in out else pd.Series(0, index=out.index)
                        ).fillna(0).astype(int)
    for col in SCORE_COLUMNS:
        out[col] = (out[col] if col in out else pd.Series(0, index=out.index)).fillna(0).astype(int)
    out["tags"] = (out["tags"] if "tags" in out else pd.Series("", index=out.index)).fillna("").astype(str)
    stats = [history(r) for _, r in out.iterrows()]
    out["n"] = [s[0] for s in stats]
    out["win"] = pd.Series([s[1] for s in stats], index=out.index, dtype=float)
    out["edge"] = pd.Series([s[2] for s in stats], index=out.index, dtype=float)
    out["universe"] = [s[3] for s in stats]
    return out


def merge_setups(rows: pd.DataFrame) -> pd.DataFrame:
    """One row per stock and side. SETUP joins the setup names with " + "; entry, stop,
    targets, FILTERS, ratings, N, HIST WIN% and HIST R come from the setup with the highest
    TOTAL (ties: more filters, then lower risk), listed first; ``confluence`` counts the
    setups. ``rows`` needs with_history."""
    if rows.empty:
        return rows.assign(setup_names=pd.Series(dtype=str), confluence=pd.Series(dtype=int))
    ordered = rows.sort_values(
        ["total", "n_filters", "risk_pct"], ascending=[False, False, True], kind="stable")
    merged = []
    for _, group in ordered.groupby(["symbol", "side"], sort=False):
        best = group.iloc[0].copy()
        best["setup_names"] = " + ".join(
            setup_name(r.setup) + (" [off]" if r.disabled else "") for r in group.itertuples())
        best["confluence"] = len(group)
        merged.append(best)
    return pd.DataFrame(merged).reset_index(drop=True)


def sort_rows(rows: pd.DataFrame) -> pd.DataFrame:
    """Highest TOTAL first, then more confluence, then lower RISK%."""
    if rows.empty:
        return rows
    return rows.sort_values(["total", "confluence", "risk_pct"], ascending=[False, False, True],
                            kind="stable").reset_index(drop=True)


def select_rows(rows: pd.DataFrame, min_edge: float | None = MIN_EDGE, show_all: bool = False,
                min_total: int = 0) -> tuple[pd.DataFrame, dict[str, int]]:
    """Filter one side's rows (with_history applied), merge and sort them.

    Unless ``show_all``, a setup row is shown only if its setup is enabled and,
    when ``min_edge`` is given, HIST R >= min_edge, and TOTAL >= ``min_total``.
    Returns (rows to show, hidden counts {"weak": n, "disabled": n, "low_total": n}).
    """
    if show_all or rows.empty:
        return sort_rows(merge_setups(rows)), {"weak": 0, "disabled": 0, "low_total": 0}
    off = rows["disabled"].astype(bool)
    weak = ~off & ~(rows["edge"] >= min_edge) if min_edge is not None else pd.Series(False, index=rows.index)
    low = ~off & ~weak & (rows["total"] < min_total)
    keep = rows[~off & ~weak & ~low]
    return sort_rows(merge_setups(keep)), {"weak": int(weak.sum()), "disabled": int(off.sum()),
                                           "low_total": int(low.sum())}


def _qty(row) -> str:
    return fmt_inr(row["qty"], 0) + (" (capped)" if row.get("qty_capped", False) else "")


def _stat(text: str, universe: bool) -> str:
    return text + ("*" if universe else "")


HIST_COLUMNS = {"N", "HIST WIN%", "HIST R"}         # greyed: history, not a forecast


def _table(rows: pd.DataFrame, with_qty: bool, color: bool = False, details: bool = False) -> list[str]:
    columns = ["#", "STOCK", "SETUP", "CONFLUENCE", "FILTERS", "CLOSE", "ENTRY", "STOP LOSS", "T1", "T2",
               "T3 (basis)", "RISK%", "PA", "SMC", "OB", "TOTAL", "N", "HIST WIN%", "HIST R"] \
        + (["QTY"] if with_qty else [])
    left = {"STOCK", "SETUP", "FILTERS", "T3 (basis)", "QTY"}
    body = []
    for n, (_, row) in enumerate(rows.iterrows(), 1):
        u = bool(row["universe"])
        cells = [
            str(n), stock(row["symbol"]) + ("+" if row.get("bse_rows", 0) else ""), row["setup_names"], str(int(row["confluence"])),
            row["filters"] or "-", fmt_inr(row["close"]), fmt_inr(row["entry_stop"]), fmt_inr(row["stop_loss"]),
            fmt_inr(row["t1"]), fmt_inr(row["t2"]), f"{fmt_inr(row['t3'])} ({row['t3_basis']})",
            f"{row['risk_pct']:.1f}", str(int(row["pa"])), str(int(row["smc"])), str(int(row["ob"])),
            str(int(row["total"])), _stat(fmt_inr(row["n"], 0), u),
            "-" if pd.isna(row["win"]) else _stat(f"{row['win']:.0%}", u),
            "-" if pd.isna(row["edge"]) else _stat(f"{row['edge']:+.2f}", u),
        ]
        if with_qty:
            cells.append(_qty(row))
        body.append(cells)
    widths = [max(len(c), *(len(r[i]) for r in body)) for i, c in enumerate(columns)]

    def line(cells, grey=True):
        padded = [c.ljust(w) if col in left else c.rjust(w) for c, w, col in zip(cells, widths, columns)]
        if grey:
            padded = [_paint(p, DIM, color) if col in HIST_COLUMNS else p for p, col in zip(padded, columns)]
        return "  ".join(padded).rstrip()

    out = [line(columns, grey=False), "  ".join("-" * w for w in widths)]
    for cells, (_, row) in zip(body, rows.iterrows()):
        out.append(line(cells))
        if details:
            tags = row["tags"] + (f" | OB stop {fmt_inr(row['ob_stop'])} (E4)"
                                  if not pd.isna(row.get("ob_stop", np.nan)) else "")
            out.append(_paint(f"{' ' * (widths[0] + 2)}{tags or 'no tags'}", DIM, color))
    return out


def _hidden_line(hidden: dict[str, int], min_edge: float | None) -> str | None:
    parts = []
    if hidden["weak"]:
        parts.append(f"{hidden['weak']} rows with HIST R below {min_edge:.2f}")
    if hidden["disabled"]:
        parts.append(f"{hidden['disabled']} rows from disabled setups")
    if hidden.get("low_total"):
        parts.append(f"{hidden['low_total']} rows with TOTAL below the --min-total")
    return f"Hidden: {', '.join(parts)} (use --all to show)" if parts else None


def _day(iso: str | None) -> str:
    if not iso:
        return "?"
    d = dt.date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b %Y}"


MISSING_NAMES_SHOWN = 12


def completeness_lines(attrs: dict, session: dt.date, color: bool) -> list[str]:
    """Header lines on the latest session's data, from the scan attrs:

    Data for Tue 8 Dec: updated 2,380, filled from NSE 41, still missing 8
    NSE bhavcopy for Tue 8 Dec is not published yet (...)          (when it was not)
    8 stocks have no bar for Tue 8 Dec (suspended or not published yet): X, Y, Z ...
    2 not filled from NSE (previous close differs >2% from ours: corporate action?) ...
    The "no bar" line is yellow when more than 5% of the stored stocks are behind.
    """
    day = f"{session:%a} {session.day} {session:%b}"
    out = []
    counts = attrs.get("update") or {}
    if "updated" in counts:                          # this scan ran the update
        out.append(f"Data for {day}: updated {fmt_inr(counts['updated'], 0)}"
                   + (f" (+{fmt_inr(counts['cached'], 0)} already up to date)" if counts.get("cached") else "")
                   + f", filled from NSE {fmt_inr(counts.get('nse_patched', 0), 0)}"
                   f", still missing {fmt_inr(counts.get('missing', 0), 0)}")
    if attrs.get("nse_status"):
        out.append(attrs["nse_status"] + ".")
    names = attrs.get("stale_symbols")
    stale = len(names) if names is not None else attrs.get("stale") or 0
    if stale:
        with_data = attrs.get("with_data") or stale
        listed = ""
        if names:
            listed = ": " + ", ".join(names[:MISSING_NAMES_SHOWN]) + (
                f" ... (+{fmt_inr(len(names) - MISSING_NAMES_SHOWN, 0)} more, pa scan --show-skipped)"
                if len(names) > MISSING_NAMES_SHOWN else "")
        line = (f"{fmt_inr(stale, 0)} stock{'s have' if stale != 1 else ' has'} no bar for {day} "
                f"(suspended or not published yet){listed}")
        out.append(_paint(line, YELLOW, color) if stale / with_data > STALE_WARN_SHARE else line)
    flagged = attrs.get("nse_flagged") or []
    if flagged:
        out.append(f"{len(flagged)} not filled from NSE (its previous close differs >2% from ours: corporate "
                   f"action?), full Yahoo download next run: {', '.join(flagged[:MISSING_NAMES_SHOWN])}"
                   + (" ..." if len(flagged) > MISSING_NAMES_SHOWN else ""))
    return out


def _data_lines(attrs: dict, session: dt.date, color: bool) -> list[str]:
    """Provider, data sources and the stale-data warning."""
    lines = []
    provider = attrs.get("provider")
    counts = attrs.get("update") or {}
    if provider == "offline":
        lines.append(_paint(f"OFFLINE: no downloads, using stored data as of {_day(attrs.get('data_as_of'))}",
                            YELLOW, color))
    elif provider:
        detail = ", ".join(f"{fmt_inr(counts[k], 0)} {k}"
                           for k in ("downloaded", "cached", "backfilled", "failed", "skipped")
                           if k in counts and (counts[k] or k != "backfilled"))
        if provider == "nse":
            detail += f", NSE bhavcopy filled {fmt_inr(counts.get('nse_patched', 0), 0)}"
        lines.append(f"Provider      : {provider}" + (f" ({detail})" if detail else ""))
    sources = attrs.get("sources")
    if sources:
        order = ["yahoo", "nse_eod", "legacy"] + sorted(set(sources) - {"yahoo", "nse_eod", "legacy"})
        lines.append("Data source   : " + ", ".join(f"{k} {fmt_inr(sources[k], 0)}" for k in order if k in sources))
    with_data, stale = attrs.get("with_data") or 0, attrs.get("stale") or 0
    if attrs.get("stale_symbols") is None and with_data and stale / with_data > STALE_WARN_SHARE:
        lines.append(_paint(f"WARNING: {fmt_inr(stale, 0)} of {fmt_inr(with_data, 0)} stored symbols "
                            f"({stale / with_data:.1%}) end before {session:%a} {session.day} {session:%b %Y} "
                            "(not updated, suspended or delisted)", YELLOW, color))
        attrs = {**attrs, "stale": 0}                 # said above (results saved before the list existed)
    return lines + completeness_lines(attrs, session, color)


def _num(value: float) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _filter_line(attrs: dict) -> list[str]:
    f = attrs.get("filters")
    if not f:
        return []
    return [f"Filters       : price >= {_num(f['min_price'])}, 20d turnover >= {_num(f['min_turnover_cr'])} cr, "
            f"history >= {f['min_bars']:,} bars"]


SKIP_ORDER = ("too_few_bars", "corporate_action", "low_turnover", "low_price", "stale", "no_data", "error")
SKIP_TITLES = {
    "too_few_bars": "Short history", "corporate_action": "Corporate action (price break), history too short",
    "low_turnover": "Low turnover", "low_price": "Low price",
    "stale": "No bar for the latest session (suspended or not published yet)", "no_data": "No data", "error": "Errors",
}


def render_skipped(rows: list[dict], limit: int = 30, csv_path=None) -> str:
    """Skipped symbols grouped by reason with the failing value, at most ``limit`` per reason.
    Within a reason the ones closest to passing come first."""
    if not rows:
        return "SKIPPED: none"
    frame = pd.DataFrame(rows)
    out = [f"SKIPPED: {len(frame):,} symbols" + (f" (full list: {csv_path})" if csv_path else "")]
    reasons = [r for r in SKIP_ORDER if r in set(frame.reason)] + sorted(set(frame.reason) - set(SKIP_ORDER))
    for reason in reasons:
        group = frame[frame.reason == reason]
        if reason in ("too_few_bars", "low_turnover", "low_price"):
            group = group.sort_values("value", ascending=False, kind="stable")
        else:
            group = group.sort_values("symbol", kind="stable")
        out += ["", f"{SKIP_TITLES.get(reason, reason)}: {len(group):,}"]
        shown = group.head(limit)
        width = max(len(stock(s)) for s in shown.symbol)
        out += [f"  {stock(r.symbol):<{width}}  {r.detail}" for r in shown.itertuples()]
        if len(group) > limit:
            out.append(f"  +{len(group) - limit:,} more")
    return "\n".join(out)


def _disabled_text(disabled: list[str], source: str | None) -> str:
    default_off = [s for s in disabled if s == "smc_ob_short"]
    if default_off:
        rest = [s for s in disabled if s not in default_off]
        text = "SMC OB sell (off by default; --shorts --all-setups shows it)"
        return (_disabled_text(rest, source) + ", " + text) if rest else text
    if source == "config":
        if not disabled:
            return "none (validation overridden in config.toml)"
        return ", ".join(setup_name(s) for s in disabled) + " (set in config.toml)"
    if not disabled:
        return "none (output/validation.json)"
    if len(disabled) == len(SETUPS):
        return (f"all {len(SETUPS)} (failed the walk-forward check, output/validation.json); "
                "set disabled_setups = [] in config.toml to override")
    return ", ".join(setup_name(s) for s in disabled) + " (output/validation.json)"


def render(
    candidates: pd.DataFrame,
    universe: str,
    top: int = 20,
    color: bool = True,
    risk_pct: float | None = None,
    max_position_pct: float | None = None,
    min_edge: float | None = MIN_EDGE,
    show_all: bool = False,
    details: bool = False,
    min_total: int = 0,
    sides: tuple[str, ...] = ("BUY", "SELL"),
    fo: set[str] | None = None,
) -> str:
    """The full terminal report for a scan result (see scanner.scan)."""
    attrs = candidates.attrs
    session = dt.date.fromisoformat(attrs["session"])
    with_qty = "qty" in candidates.columns
    skipped = attrs.get("skipped", {})
    target_r = attrs.get("target_r", 2.0)
    sides_shown = sides
    rows = with_history(candidates)
    sides = {side: rows[rows["side"] == side] if not rows.empty else rows for side in ("BUY", "SELL")}
    stocks = rows.groupby(["symbol", "side"]).ngroups if not rows.empty else 0

    skip_text = ", ".join(f"{fmt_inr(n, 0)} {SKIP_LABELS.get(k, k)}" for k, n in skipped.items())
    disabled = attrs.get("disabled", [])
    shown_text = ("everything (--all)" if show_all else
                  "all enabled setups" + (f" with HIST R >= {min_edge:.2f}" if min_edge is not None else "")
                  + (f", TOTAL >= {min_total}" if min_total else ""))
    out = [
        _paint("PRICE ACTION SCANNER  (NSE daily bars, Al Brooks setups)", BOLD, color),
        _paint(WATCHLIST, BOLD + YELLOW, color),
        RATINGS,
        f"Data as of    : {session:%a} {session.day} {session:%b %Y} (last completed session)",
        *_data_lines(attrs, session, color),
        *_filter_line(attrs),
        f"Universe      : {universe}, {_count(attrs.get('scanned'))} of {_count(attrs.get('universe_size'))} stocks scanned"
        + (f" (skipped: {skip_text})" if skip_text else ""),
        f"Setups found  : {len(rows)} ({len(sides['BUY'])} bullish, {len(sides['SELL'])} bearish)"
        f" on {stocks} stock/side rows",
        *([f"Disabled      : {_disabled_text(disabled, attrs.get('disabled_source'))}"] if disabled else []),
        f"Shown         : {shown_text}; sorted by TOTAL, then confluence, then lower RISK%",
        *([attrs["journal"]] if attrs.get("journal") else []),
    ]
    bse = attrs.get("bse_backfill")
    if bse is not None:
        out.append(f"BSE backfill  : {fmt_inr(bse['spliced'], 0)} stocks with BSE bars before NSE listing, "
                   f"{fmt_inr(bse['rejected'], 0)} refused (median BSE/NSE close gap > 1%), "
                   f"{fmt_inr(bse['nothing_earlier'], 0)} with nothing earlier")
    if with_qty and risk_pct is not None:
        cap = f", at most {max_position_pct:g}% of capital per position" if max_position_pct else ""
        out.append(f"Position size : QTY risks {risk_pct:g}% of capital at the stop loss{cap}")

    any_universe = any_bse = False
    for title, side, code, bullish in (("BULLISH (buy stop)", "BUY", GREEN, True),
                                       ("BEARISH (sell stop)", "SELL", RED, False)):
        if side not in sides_shown:
            continue
        side_rows_ = sides[side]
        if side == "SELL" and fo is not None and not side_rows_.empty:
            side_rows_ = side_rows_[side_rows_["symbol"].map(stock).isin(fo)]
            title = "BEARISH (sell stop, F&O stocks)"
        shown_rows, hidden = select_rows(side_rows_, min_edge, show_all, min_total)
        count = f"{len(shown_rows)}" + (f", top {top} shown" if len(shown_rows) > top else "")
        out += ["", _paint(f"{title}: {count}", BOLD + code, color)]
        shown = shown_rows.head(top)
        if shown.empty:
            out.append("  none")
        else:
            table = _table(shown, with_qty, color, details)
            out += [_paint(table[0], code, color), table[1], *table[2:]]
            any_universe |= bool(shown["universe"].any())
            any_bse |= bool((shown.get("bse_rows", pd.Series(0, index=shown.index)) > 0).any())
        note = _hidden_line(hidden, min_edge)
        if note:
            out.append(_paint(note, DIM, color))

    out += [
        "",
        f"HIST R / HIST WIN% = backtest average R after costs / win rate (target {target_r:g}R) over N past trades: "
        "history, not a forecast (no setup passed validation)."
        + (" * = whole universe (the stock has fewer than 10 trades of that setup)." if any_universe else ""),
        "CONFLUENCE = setups firing on the same stock and side; ENTRY and STOP LOSS come from the one "
        "with the highest TOTAL.",
        "PA = Brooks setup 4, confluence 2, filters 1 each (max 4). SMC = trend 3, discount/premium half 3 (+1 band), "
        "liquidity sweep 2, room to the swing extreme 2. OB = near an unmitigated OB 4, fresh 2, made by a break 2, "
        "room to T2 2 (-3 if an opposing OB sits before T1). SMC OB buy/sell = the new smc_ob entry.",
        FILTER_LEGEND,
        *(["STOCK+ = history includes BSE bars from before the NSE listing (--bse-backfill)."]
          if any_bse else []),
        _paint(FOOTER, DIM, color),
    ]
    return "\n".join(out)
