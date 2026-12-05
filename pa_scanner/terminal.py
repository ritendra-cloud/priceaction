"""Plain-text scan output for the terminal (ANSI colours optional, no dependencies).

Everything needed to place the orders is printed: per side a table sorted by
score, one plain sentence per stock, and a footer. Numbers use the Indian
format (1,23,456.78).
"""

from __future__ import annotations

import datetime as dt
import math

import pandas as pd

from pa_scanner.engine.setups import SETUP_NAMES, SETUPS

MIN_STOCK_TRADES = 10          # below this, WIN% and EDGE come from the whole universe
GREEN, RED, BOLD, DIM, RESET = "\033[32m", "\033[31m", "\033[1m", "\033[2m", "\033[0m"
FOOTER = "Entries are stop orders for the next session. If not triggered, the setup is cancelled. Not investment advice."
SKIP_LABELS = {
    "low_price": "low price", "low_turnover": "low turnover", "too_few_bars": "short history",
    "stale": "no recent data", "no_data": "no data", "error": "errors",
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


def setup_name(setup: str) -> str:
    return SETUP_NAMES.get(setup, setup)


def stock(symbol: str) -> str:
    return symbol[:-3] if symbol.endswith(".NS") else symbol


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def _history(row) -> tuple[str, str]:
    """WIN% and EDGE: stock-level with >= 10 trades, else universe-level marked '*'."""
    if row["stock_trades"] >= MIN_STOCK_TRADES:
        return f"{row['stock_win_rate']:.0%}", f"{row['stock_avg_r']:+.2f}"
    if pd.isna(row["universe_win_rate"]):
        return "-", "-"
    return f"{row['universe_win_rate']:.0%}*", f"{row['universe_avg_r']:+.2f}*"


def _valid_for(orders_left: int) -> str:
    return "Valid for the next session only." if orders_left <= 1 else f"Valid for the next {orders_left} sessions."


def _table(rows: pd.DataFrame, with_qty: bool) -> list[str]:
    columns = ["#", "STOCK", "SETUP", "CLOSE", "ENTRY", "STOP LOSS", "T1", "T2", "T3 (basis)",
               "RISK%", "WIN%", "EDGE"] + (["QTY"] if with_qty else [])
    left = {"STOCK", "SETUP", "T3 (basis)"}
    body = []
    for n, (_, row) in enumerate(rows.iterrows(), 1):
        win, edge = _history(row)
        cells = [
            str(n), stock(row["symbol"]), setup_name(row["setup"]), fmt_inr(row["close"]),
            fmt_inr(row["entry_stop"]), fmt_inr(row["stop_loss"]), fmt_inr(row["t1"]),
            fmt_inr(row["t2"]), f"{fmt_inr(row['t3'])} ({row['t3_basis']})",
            f"{row['risk_pct']:.1f}", win, edge,
        ]
        if with_qty:
            cells.append(fmt_inr(row["qty"], 0))
        body.append(cells)
    widths = [max(len(c), *(len(r[i]) for r in body)) for i, c in enumerate(columns)]

    def line(cells):
        return "  ".join(c.ljust(w) if col in left else c.rjust(w) for c, w, col in zip(cells, widths, columns))

    return [line(columns), "  ".join("-" * w for w in widths), *(line(r) for r in body)]


def _sentence(row, bullish: bool, with_qty: bool) -> str:
    verb = "buy above" if bullish else "sell below"
    qty = f" Qty {fmt_inr(row['qty'], 0)}." if with_qty else ""
    return (
        f"{stock(row['symbol'])}  {'BULLISH' if bullish else 'BEARISH'}  {setup_name(row['setup'])}: "
        f"{verb} {fmt_inr(row['entry_stop'])}, stop loss {fmt_inr(row['stop_loss'])}, "
        f"T1 {fmt_inr(row['t1'])}, T2 {fmt_inr(row['t2'])}, T3 {fmt_inr(row['t3'])} ({row['t3_basis']}). "
        f"{_valid_for(int(row['orders_left']))}{qty}"
    )


def render(
    candidates: pd.DataFrame,
    universe: str,
    top: int = 20,
    color: bool = True,
    risk_pct: float | None = None,
) -> str:
    """The full terminal report for a scan result (see scanner.scan)."""
    attrs = candidates.attrs
    session = dt.date.fromisoformat(attrs["session"])
    with_qty = "qty" in candidates.columns
    skipped = attrs.get("skipped", {})
    disabled = attrs.get("disabled", [])
    buys = candidates[candidates["side"] == "BUY"] if not candidates.empty else candidates
    sells = candidates[candidates["side"] == "SELL"] if not candidates.empty else candidates

    skip_text = ", ".join(f"{n} {SKIP_LABELS.get(k, k)}" for k, n in skipped.items())
    if len(disabled) == len(SETUPS):
        disabled_text = (f"all {len(SETUPS)} (failed the walk-forward check, see output/validation.md); "
                         "set disabled_setups = [] in config.toml to scan them")
    else:
        disabled_text = ", ".join(setup_name(s) for s in disabled) or "none"

    out = [
        _paint("PRICE ACTION SCANNER  (NSE daily bars, Al Brooks setups)", BOLD, color),
        f"Data as of    : {session:%a} {session.day} {session:%b %Y} (last completed session)",
        f"Universe      : {universe}, {attrs.get('scanned', '?')} of {attrs.get('universe_size', '?')} stocks scanned"
        + (f" (skipped: {skip_text})" if skip_text else ""),
        f"Setups found  : {len(candidates)} ({len(buys)} bullish, {len(sells)} bearish)",
        f"Disabled      : {disabled_text}",
    ]
    if with_qty and risk_pct is not None:
        out.append(f"Position size : QTY risks {risk_pct:g}% of capital if the stop loss is hit")

    any_universe_stats = False
    for title, rows, code, bullish in (("BULLISH (buy stop)", buys, GREEN, True),
                                       ("BEARISH (sell stop)", sells, RED, False)):
        out += ["", _paint(f"{title}: {len(rows)}" + (f", top {top} shown" if len(rows) > top else ""),
                           BOLD + code, color)]
        if rows.empty:
            out.append("  none")
            continue
        shown = rows.head(top)
        table = _table(shown, with_qty)
        out += [_paint(table[0], code, color), table[1], *table[2:], ""]
        out += [_sentence(row, bullish, with_qty) for _, row in shown.iterrows()]
        any_universe_stats |= bool((shown["stock_trades"] < MIN_STOCK_TRADES).any())

    out.append("")
    out.append("WIN% = historical win rate, EDGE = average result in R after costs (backtest, target 2R)."
               + (" * = whole universe, the stock has fewer than 10 trades of this setup." if any_universe_stats else ""))
    out.append(_paint(FOOTER, DIM, color))
    return "\n".join(out)
