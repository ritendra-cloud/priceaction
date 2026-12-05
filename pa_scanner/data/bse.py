"""Optional BSE backfill (scan --bse-backfill, off by default).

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
"""

from __future__ import annotations

import pandas as pd

SPLICE_CHECK_DAYS = 5
SPLICE_TOLERANCE = 0.01


def bse_ticker(symbol: str) -> str:
    """RELIANCE / RELIANCE.NS -> RELIANCE.BO."""
    base = symbol[:-3] if symbol.upper().endswith(".NS") else symbol
    return f"{base.upper()}.BO"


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
