"""The default scan output: a short header, one plain-English card per stock, a footer.

    NSE PRICE ACTION WATCHLIST  |  Fri 4 Dec 2026  |  478 stocks scanned
    Orders are for Mon 7 Dec. These setups are not proven to make money: use your judgment.
    Capital 10,00,000  |  risk 1% (10,000) per trade

     1. JKCEMENT  BUY      Rating 22/30 (Good)
        Buy above   5,425.05    order valid until Wed 9 Dec
        Stop loss   5,181.45    -4.5%
        Targets     T1 5,668.65 (+4.5%)   T2 5,912.25 (+9.0%)   T3 6,056.50 (+11.6%)
        Quantity    36 shares   cost 1,95,302   loss at stop 8,770   (capped at 20% of capital)
        Why         First pullback to the 20 EMA after a long run up; price is in a fresh
                    bullish order block; structure broke upward.
        Watch out   A bearish order block sits before T2; needs a big move to trigger.

Only presentation lives here: candidates, ratings and tags come from the scan
(pa_scanner/scanner.py, pa_scanner/ratings.py). BUY cards by default; SELL
cards with --shorts (F&O stocks only, universe/fo_symbols.csv). The wide table
(--table) is pa_scanner/terminal.render.
"""

from __future__ import annotations

import datetime as dt
import re
import textwrap
from pathlib import Path

import pandas as pd

from pa_scanner import PROJECT_ROOT
from pa_scanner.data.calendar import next_nse_session, nse_sessions_ahead
from pa_scanner.terminal import (
    BOLD, GREEN, RED, RESET, YELLOW, completeness_lines, fmt_inr, select_rows, stock,
    with_history,
)

FO_FILE = PROJECT_ROOT / "universe" / "fo_symbols.csv"
FO_HELP = ("F&O list not found ({path}). Shorting overnight needs futures/options. To get the list: open "
           "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv (NSE 'F&O market lots'), and save its "
           "SYMBOL column as {path} with the header 'Symbol'.")
LABELS = ((0, 12, "Weak"), (13, 17, "Fair"), (18, 22, "Good"), (23, 30, "Strong"))
FOOTER = ("Details: --table (full table), --details (all tags and stats). "
          "Mark your decisions: journal mark SYMBOL take|skip")
WIDE_STOP_PCT = 6.0
FAR_ENTRY_PCT = 3.0
TEXT_WIDTH = 92                 # card text wraps here
INDENT = 6
LABEL_WIDTH = 12

SETUP_PHRASES = {
    "h2_bull": "second pullback buy in an uptrend (High 2)",
    "l2_bear": "second rally sell in a downtrend (Low 2)",
    "h1_strong": "first pullback buy in a strong uptrend (High 1)",
    "l1_strong": "first rally sell in a strong downtrend (Low 1)",
    "ma_gap_bull": "first pullback to the 20 EMA after a long run up",
    "ma_gap_bear": "first rally to the 20 EMA after a long run down",
    "db_bull_flag": "double bottom inside an uptrend",
    "dt_bear_flag": "double top inside a downtrend",
    "wedge_bottom": "three pushes down that failed (wedge)",
    "wedge_top": "three pushes up that failed (wedge)",
    "failed_bo_long": "breakdown below a 20-day low that failed",
    "failed_bo_short": "breakout above a 20-day high that failed",
    "smc_ob_long": "bounce from a bullish order block after structure turned up",
    "smc_ob_short": "rejection from a bearish order block after structure turned down",
    "band_cloud_pullback_long": "price broke above the EMA band and the Ichimoku cloud and pulled back",
    "band_cloud_pullback_short": "price broke below the EMA band and the Ichimoku cloud and pulled back",
}
BAND_SETUPS = {"band_cloud_pullback_long", "band_cloud_pullback_short"}


def rating_label(total) -> str:
    total = int(total or 0)
    for lo, hi, name in LABELS:
        if lo <= total <= hi:
            return name
    return "Strong" if total > 30 else "Weak"


def short_day(d: dt.date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def long_day(d: dt.date) -> str:
    return f"{d:%a} {d.day} {d:%b %Y}"


def valid_text(session: dt.date, orders_left: int) -> str:
    """'order valid Mon 7 Dec only' / 'order valid until Wed 9 Dec' (NSE sessions after ``session``)."""
    if int(orders_left or 1) <= 1:
        return f"order valid {short_day(next_nse_session(session))} only"
    return f"order valid until {short_day(nse_sessions_ahead(session, int(orders_left)))}"


def load_fo_symbols(path: Path = FO_FILE) -> set[str] | None:
    if not path.exists():
        return None
    frame = pd.read_csv(path)
    column = next((c for c in frame.columns if c.strip().lower() == "symbol"), frame.columns[0])
    return {stock(str(s).strip().upper()) for s in frame[column].dropna()}


def _paint(text: str, code: str, color: bool) -> str:
    return f"{code}{text}{RESET}" if color else text


def _pct(price: float, entry: float) -> str:
    return f"{(price / entry - 1) * 100:+.1f}%"


# ---- tags -> plain English -----------------------------------------------------------------

def _phrase(tag: str, long: bool) -> tuple[int, str] | None:
    """(weight, phrase) for a positive tag, None for negative / internal ones."""
    up = "up" if long else "down"
    side = "bullish" if long else "bearish"
    if tag.startswith("confluence "):
        return 2, f"{tag.split()[1]} setups agree"
    m = re.match(r"swing (BOS|CHoCH|trend) (up|down)", tag)
    if m:
        kind = m.group(1)
        if kind == "BOS":
            return 3, f"structure broke {'upward' if long else 'downward'}"
        if kind == "CHoCH":
            return 3, f"trend just turned {up} (CHoCH)"
        return 3, f"structure is in an {up}trend" if long else "structure is in a downtrend"
    m = re.match(r"internal (CHoCH|BOS) (?:up|down) (\d+) bars ago", tag)
    if m:
        if m.group(1) == "CHoCH":
            return 3, f"short-term trend turned {up} {m.group(2)} days ago (CHoCH)"
        return 3, f"short-term structure broke {up}ward {m.group(2)} days ago"
    good_half = "discount" if long else "premium"
    if tag == good_half:
        return 3, f"price is in the {'lower' if long else 'upper'} half of its range"
    if tag == f"{good_half} band":
        return 4, f"price is near the {'bottom' if long else 'top'} of its range"
    if tag in ("low swept", "high swept"):
        return 2, ("a dip below support was bought back (liquidity sweep)" if long
                   else "a push above resistance was sold (liquidity sweep)")
    if tag.startswith("swing high beyond T1") or tag.startswith("swing low beyond T1"):
        return 2, f"room to run to the last swing {'high' if long else 'low'}"
    if tag == "room to T2":
        return 2, "no opposing order block before T2"
    m = re.match(r"(in|[\d.]+ ATR (?:above|below)) (fresh )?(bull|bear) OB \(([^)]*)\)", tag)
    if m:
        fresh, made = bool(m.group(2)), "from break" in m.group(4)
        where = "is in" if m.group(1) == "in" else "is just " + ("above" if long else "below")
        return 4 + 2 * fresh + 2 * made, f"price {where} a {'fresh ' if fresh else ''}{side} order block"
    return None


def _tags(row) -> list[str]:
    return [t.strip() for t in str(row.get("tags", "") or "").split(" | ")]


def band_phrases(row, long: bool) -> list[str]:
    """The band + cloud setup in words, from its tags: what happened, then the trendline."""
    tags = _tags(row)
    ago = next((int(m.group(1)) for t in tags if (m := re.match(r"band breakout (\d+) bars ago", t))), None)
    count = next((t for t in tags if re.fullmatch(r"(High|Low) [12]", t)), None)
    when = "" if ago is None else f" {ago} day{'s' if ago != 1 else ''} ago"
    first = (f"price broke {'above' if long else 'below'} the EMA band and the Ichimoku cloud{when}, "
             f"pulled back without closing back inside, and this bar turned {'up' if long else 'down'}"
             + (f" ({count})" if count else ""))
    out = [first]
    if "trendline break" in tags:
        out.append(f"the {'down' if long else 'up'} trendline also broke")
    return out


def why(row, long: bool, limit: int = 3) -> list[str]:
    """Up to ``limit`` positive phrases: the setup first (it is why the card exists), then the
    other positive tags by their rating points, ties in tag order."""
    if row["setup"] in BAND_SETUPS:
        items = [(99, -1 + k, p) for k, p in enumerate(band_phrases(row, long))]
    else:
        items = [(99, 0, SETUP_PHRASES.get(row["setup"], row["setup"]))]
    for order, tag in enumerate(str(row.get("tags", "")).split(" | "), 1):
        hit = _phrase(tag.strip(), long) if tag.strip() else None
        if hit:
            items.append((hit[0], order, hit[1]))
    items.sort(key=lambda x: (-x[0], x[1]))
    seen, out = set(), []
    for _, _, phrase in items:
        if phrase not in seen:
            seen.add(phrase)
            out.append(phrase)
    return out[:limit]


def watch_out(row, long: bool, fo_warning: bool = False) -> list[str]:
    """Up to 2 negatives in plain English, most important first."""
    tags = _tags(row)
    out = []
    if fo_warning:
        out.append("F&O only: an overnight short needs futures or options")
    if row["setup"] in BAND_SETUPS and "no trendline break" in tags:
        out.append("no trendline break (the video's author would skip this)")
    if f"swing {'up' if long else 'down'} but internal {'down' if long else 'up'}" in tags:
        out.append(f"the short-term structure broke {'down' if long else 'up'} against the "
                   f"{'up' if long else 'down'}trend")
    cloud = row.get("cloud_pos")
    if row["setup"] not in BAND_SETUPS and isinstance(cloud, str) and cloud and cloud != ("above" if long else "below"):
        out.append("below or inside the cloud" if long else "above or inside the cloud")
    bad_half = "premium" if long else "discount"
    if bad_half in tags:
        out.append("price is in the upper half of its range, buying high" if long
                   else "price is in the lower half of its range, selling low")
    other = "bear" if long else "bull"
    name = "bearish" if long else "bullish"
    for target in ("T1", "T2"):
        if f"{other} OB before {target}" in tags:
            out.append(f"a {name} order block sits before {target}")
    if row["risk_pct"] > WIDE_STOP_PCT:
        out.append(f"wide stop: {row['risk_pct']:.1f}% from the entry")
    gap = (row["entry_stop"] / row["close"] - 1) * 100 * (1 if long else -1)
    if gap > FAR_ENTRY_PCT:
        out.append(f"needs a big move to trigger (entry {gap:.1f}% {'above' if long else 'below'} the last close)")
    if bool(row.get("universe", False)):
        out.append("fewer than 10 past trades of this setup on this stock")
    return out[:2]


def trend_text(row) -> str | None:
    """'Band green (5/5 EMAs up) | above cloud (red now, green ahead) | MTF 18/25 up', or None
    without the columns. "now": the cloud under today's bar; "ahead": the one computed today."""
    up, n = row.get("band_up"), row.get("band_n")
    if up is None or n is None or pd.isna(up) or pd.isna(n):
        return None
    up, n = int(up), int(n)
    state = "green" if up == n else "purple" if up == 0 else "mixed"
    parts = [f"Band {state} ({up}/{n} EMAs up)"]
    cloud = row.get("cloud_pos")
    if isinstance(cloud, str) and cloud:
        now = "green" if bool(row.get("cloud_green")) else "red"
        ahead = row.get("cloud_ahead_green")
        if ahead is None or (isinstance(ahead, float) and pd.isna(ahead)):
            parts.append(f"{cloud} cloud ({now})")
        else:                     # under price (spans of 26 bars ago) and ahead (today's spans)
            parts.append(f"{cloud} cloud ({now} now, {'green' if bool(ahead) else 'red'} ahead)")
    else:
        parts.append("no cloud yet")
    mtf, mtf_n = row.get("mtf_up"), row.get("mtf_n")
    if mtf is not None and not pd.isna(mtf) and int(mtf) >= 0:
        parts.append(f"MTF {int(mtf)}/{int(mtf_n)} up")
    return " | ".join(parts)


def _sentence(parts: list[str]) -> str:
    text = "; ".join(parts)
    return (text[:1].upper() + text[1:] + ".") if text else ""


def _wrapped(label: str, parts: list[str], max_lines: int = 2) -> list[str]:
    """'Why         ...' wrapped to max_lines, dropping trailing phrases that do not fit."""
    lead = " " * INDENT + label.ljust(LABEL_WIDTH)
    while parts:
        lines = textwrap.wrap(_sentence(parts), width=TEXT_WIDTH - len(lead))
        if len(lines) <= max_lines:
            return [lead + lines[0]] + [" " * len(lead) + x for x in lines[1:]]
        parts = parts[:-1]
    return []


def _join_parts(parts: list[str], width: int) -> list[str]:
    """Join ' | '-separated parts into lines of at most ``width``, never splitting a part."""
    lines, current = [], ""
    for part in (p for p in parts if p):
        candidate = f"{current} | {part}" if current else part
        if current and len(candidate) > width:
            lines.append(current + " |")
            current = part
        else:
            current = candidate
    return lines + ([current] if current else [])


# ---- cards ------------------------------------------------------------------------------------

def card(n: int, row, session: dt.date, color: bool = True, max_position_pct: float | None = 20,
         details: bool = False, name_width: int = 0, fo_warning: bool = False) -> list[str]:
    long = row["side"] == "BUY"
    side = _paint("BUY " if long else "SELL", GREEN if long else RED, color)
    entry, stop = float(row["entry_stop"]), float(row["stop_loss"])
    lead = " " * INDENT
    price_w = max(len(fmt_inr(entry)), len(fmt_inr(stop)))
    total = int(row.get("total", 0) or 0)
    out = [
        f"{n:>3}. {stock(row['symbol']).ljust(name_width)}  {side}     Rating {total}/30 ({rating_label(total)})",
        f"{lead}{('Buy above' if long else 'Sell below').ljust(LABEL_WIDTH)}{fmt_inr(entry).rjust(price_w)}    "
        f"{valid_text(session, int(row.get('orders_left', 1) or 1))}",
        f"{lead}{'Stop loss'.ljust(LABEL_WIDTH)}{fmt_inr(stop).rjust(price_w)}    {_pct(stop, entry)}",
        f"{lead}{'Targets'.ljust(LABEL_WIDTH)}"
        + "   ".join(f"{t.upper()} {fmt_inr(row[t])} ({_pct(row[t], entry)})" for t in ("t1", "t2", "t3")),
    ]
    if "qty" in row and not pd.isna(row["qty"]):
        qty = int(row["qty"])
        capped = f"   (capped at {max_position_pct:g}% of capital)" if row.get("qty_capped", False) else ""
        out.append(f"{lead}{'Quantity'.ljust(LABEL_WIDTH)}{fmt_inr(qty, 0)} shares   cost {fmt_inr(qty * entry, 0)}   "
                   f"loss at stop {fmt_inr(qty * abs(entry - stop), 0)}{capped}")
    if long and trend_text(row):
        out.append(f"{lead}{'Trend'.ljust(LABEL_WIDTH)}{trend_text(row)}")
    out += _wrapped("Why", why(row, long), max_lines=3 if row["setup"] in BAND_SETUPS else 2)
    bad = watch_out(row, long, fo_warning)
    if bad:
        out += [_paint(line, YELLOW, color) for line in _wrapped("Watch out", bad)]
    if details:
        tags = str(row.get("tags", "")) + (f" | OB stop {fmt_inr(row['ob_stop'])} (E4)"
                                           if not pd.isna(row.get("ob_stop", float("nan"))) else "")
        u = "*" if row.get("universe", False) else ""
        stats = (f"FILTERS {row.get('filters') or '-'} | N {fmt_inr(row['n'], 0)}{u} | HIST WIN% "
                 + ("-" if pd.isna(row["win"]) else f"{row['win']:.0%}{u}") + " | HIST R "
                 + ("-" if pd.isna(row["edge"]) else f"{row['edge']:+.2f}{u}")
                 + f" | PA {int(row['pa'])} SMC {int(row['smc'])} OB {int(row['ob'])}")
        for label, text in (("Tags", tags), ("Stats", stats)):
            body = _join_parts(text.split(" | "), TEXT_WIDTH - INDENT - LABEL_WIDTH) or ["-"]
            out.append(f"{lead}{label.ljust(LABEL_WIDTH)}{body[0]}")
            out += [" " * (INDENT + LABEL_WIDTH) + x for x in body[1:]]
    return out


def side_rows(candidates: pd.DataFrame, side: str, min_total: int = 0, min_edge=None, show_all: bool = False,
              fo: set[str] | None = None) -> pd.DataFrame:
    """One merged row per stock on ``side``, sorted by TOTAL (terminal.select_rows); SELL rows
    are limited to F&O stocks when the F&O list is known."""
    rows = with_history(candidates)
    rows = rows[rows["side"] == side] if not rows.empty else rows
    if side == "SELL" and fo is not None and not rows.empty:
        rows = rows[rows["symbol"].map(stock).isin(fo)]
    shown, _ = select_rows(rows, min_edge, show_all, min_total)
    return shown


def render_cards(
    candidates: pd.DataFrame,
    top: int = 10,
    color: bool = True,
    capital: float | None = None,
    risk_pct: float = 1.0,
    max_position_pct: float | None = 20,
    shorts: bool = False,
    details: bool = False,
    min_total: int = 0,
    min_edge=None,
    show_all: bool = False,
    fo: set[str] | None = None,
    fo_path: Path = FO_FILE,
) -> str:
    attrs = candidates.attrs
    session = dt.date.fromisoformat(attrs["session"])
    scanned = attrs.get("scanned")
    out = [
        _paint(f"NSE PRICE ACTION WATCHLIST  |  {long_day(session)}  |  "
               f"{fmt_inr(scanned, 0) if scanned is not None else '?'} stocks scanned", BOLD, color),
        f"Orders are for {short_day(next_nse_session(session))}. "
        "These setups are not proven to make money: use your judgment.",
    ]
    if capital:
        out.append(f"Capital {fmt_inr(capital, 0)}  |  risk {risk_pct:g}% ({fmt_inr(capital * risk_pct / 100, 0)}) "
                   "per trade")
    out += completeness_lines(attrs, session, color)

    sections = [("BUY", None)]
    if shorts:
        sections.append(("SELL", fo))
    for side, fo_set in sections:
        rows = side_rows(candidates, side, min_total, min_edge, show_all, fo_set)
        out.append("")
        if side == "SELL":
            out.append(_paint("SELL (short) setups, F&O stocks only", BOLD + RED, color))
            if fo_set is None:
                out.append(_paint(FO_HELP.format(path=fo_path), YELLOW, color))
        out += side_lines(rows, session, side, top, color, max_position_pct, details,
                          fo_warning=side == "SELL" and fo_set is None)
    out += ["", FOOTER]
    return "\n".join(out)


def side_lines(rows: pd.DataFrame, session: dt.date, side: str = "BUY", top: int = 10, color: bool = True,
               max_position_pct: float | None = 20, details: bool = False, fo_warning: bool = False,
               more: str = "--top {n}") -> list[str]:
    """The cards of one side (rows from side_rows), at most ``top``, and a 'N more' line."""
    if rows.empty:
        return [f"No {side.lower()} setups today."]
    out: list[str] = []
    shown = rows.head(top)
    width = max(len(stock(s)) for s in shown["symbol"])
    for n, (_, row) in enumerate(shown.iterrows(), 1):
        out += card(n, row, session, color, max_position_pct, details, width, fo_warning=fo_warning)
        out.append("")
    if len(rows) > top:
        out.append(f"{len(rows) - top} more {side.lower()} setups: {more.format(n=len(rows))}")
    elif out and out[-1] == "":
        out.pop()
    return out


def counts(candidates: pd.DataFrame, shorts: bool = False, min_total: int = 0, min_edge=None,
           show_all: bool = False, fo: set[str] | None = None) -> dict[str, int]:
    """Stocks with a card per side (before --top)."""
    out = {"BUY": len(side_rows(candidates, "BUY", min_total, min_edge, show_all))}
    if shorts:
        out["SELL"] = len(side_rows(candidates, "SELL", min_total, min_edge, show_all, fo))
    return out
