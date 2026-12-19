"""BSE backfill: optional for the universe (scan --bse-backfill, off by default),
on for curated stocks with short NSE history (pa_scanner/curated.py splice).

Many stocks traded on BSE for years before they were listed on NSE (for
example the 2026 bulk admissions of BSE-only companies). For a stock whose
NSE history is shorter than min_bars, splice_bse prepends the BSE (.BO) bars
from before the first NSE bar. The spliced frame is used for signals and
backtest statistics only; price, turnover and freshness filters use the NSE
rows alone.

The splice is refused when the MEDIAN absolute close difference over the
first 5 overlapping days exceeds 1% (different adjustment, a different
company behind the same symbol, or bad data). The median, not the worst
day: thinly traded stocks often close a few percent apart on one day.

``splice_former`` does the same for a former listing of the same company (an old
symbol, or the SME series before a move to the main board), see its docstring.
"""

from __future__ import annotations

import pandas as pd

SPLICE_CHECK_DAYS = 5
SPLICE_TOLERANCE = 0.01


def bse_ticker(symbol: str) -> str:
    """RELIANCE / RELIANCE.NS -> RELIANCE.BO; an NSE series suffix is dropped (EFFWA-SM -> EFFWA.BO)."""
    base = symbol.upper()[:-3] if symbol.upper().endswith(".NS") else symbol.upper()
    for suffix in ("-SM", "-ST", "-BE", "-BZ"):
        base = base.removesuffix(suffix)
    return f"{base}.BO"


def splice_bse(nse: pd.DataFrame, bse: pd.DataFrame | None) -> tuple[pd.DataFrame | None, str]:
    """(NSE history with earlier BSE bars prepended, message), or (None, why not).

    Both frames follow the OHLC contract (lower-case columns). The result has
    ``attrs["bse_rows"]`` = number of BSE bars added.
    """
    if nse is None or nse.empty:
        return None, "no NSE history"
    if bse is None or bse.empty:
        return None, "no BSE history"
    first = nse.index[0]
    before = bse[bse.index < first]
    if before.empty:
        return None, f"no BSE bars before the first NSE bar ({first.date()})"
    common = nse.index.intersection(bse.index)[:SPLICE_CHECK_DAYS]
    if len(common) < SPLICE_CHECK_DAYS:
        return None, f"only {len(common)} overlapping BSE/NSE days (need {SPLICE_CHECK_DAYS})"
    diff = (bse.loc[common, "close"] / nse.loc[common, "close"] - 1).abs()
    if diff.median() > SPLICE_TOLERANCE:
        return None, (f"median BSE/NSE close difference {diff.median():.1%} over the first "
                      f"{SPLICE_CHECK_DAYS} overlapping days (limit {SPLICE_TOLERANCE:.0%})")
    out = pd.concat([before, nse])
    out.attrs["bse_rows"] = len(before)
    return out, f"{len(before):,} BSE bars from {before.index[0].date()} before {first.date()}"


JOIN_MAX_DAYS = 10          # former listing: its last bar at most 10 calendar days before the first new bar
JOIN_TOLERANCE = 0.10       # ... and the first new close within 10% of its last close


def splice_former(new: pd.DataFrame, old: pd.DataFrame | None, label: str = "former") -> tuple[pd.DataFrame | None, str]:
    """(the stock's history with the bars of a former listing in front, message), or (None, why
    not). The former listing is the same company under an old symbol (AMIORG before ACUTAAS)
    or in another series (KMEW-SM before KMEW). With at least 5 common days the BSE rule
    applies (median close difference within 1%); with 1-4 common days, their median close
    difference within 1%; with none, the old bars must end at most JOIN_MAX_DAYS before the
    first new bar and the first new close be within JOIN_TOLERANCE of the last old close.
    ``attrs["former_rows"]`` = bars added."""
    if new is None or new.empty:
        return None, "no history to extend"
    if old is None or old.empty:
        return None, f"no {label} history"
    first = new.index[0]
    before = old[old.index < first]
    if before.empty:
        return None, f"no {label} bars before {first.date()}"
    common = new.index.intersection(old.index)
    if len(common) >= SPLICE_CHECK_DAYS:
        out, message = splice_bse(new, old)
        if out is None:
            return None, message.replace("BSE/NSE", f"{label}/new")
    elif len(common):
        diff = (old.loc[common, "close"] / new.loc[common, "close"] - 1).abs().median()
        if diff > SPLICE_TOLERANCE:
            return None, f"median close difference {diff:.1%} on {len(common)} common days (limit {SPLICE_TOLERANCE:.0%})"
    else:
        days = (first - before.index[-1]).days
        jump = float(new["close"].iloc[0] / before["close"].iloc[-1] - 1)
        if days > JOIN_MAX_DAYS:
            return None, f"{days} days between the last {label} bar and the first new bar (limit {JOIN_MAX_DAYS})"
        if abs(jump) > JOIN_TOLERANCE:
            return None, f"close jumps {jump:+.1%} at the join (limit {JOIN_TOLERANCE:.0%})"
    out = pd.concat([before, new])
    out.attrs["former_rows"] = len(before)
    return out, f"{len(before):,} {label} bars from {before.index[0].date()} before {first.date()}"
