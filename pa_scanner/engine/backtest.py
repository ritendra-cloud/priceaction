"""Conservative daily-bar backtest of engine signals.

Daily bars hide the order of events inside a bar, so every ambiguity is
resolved against the trade:

Entry
  A stop order at ``signal.entry`` works on the ``expiry`` bars after the
  signal bar. Long: fills when high >= entry, at the open if the bar opens at
  or above it (gap). Short is the mirror. A fill at or beyond the stop is
  skipped.
Exit (risk = |fill - stop|, target = fill + direction * target_r * risk)
  Entry bar: the stop counts if touched (it may have come after the fill);
  the target counts only if the bar CLOSED beyond it.
  Later bars, in this order:
    1. open at or beyond the stop   -> exit at the open (can be worse than -1R)
    2. open at or beyond the target -> exit at the open
    3. bar touches the stop         -> exit at the stop (wins if both touched)
    4. bar touches the target       -> exit at the target
  After ``max_hold`` bars past the entry bar: exit at that bar's close.
  Still open at the end of the data: exit_reason "open", left out of summarize.
Costs
  cost_pct percent of the entry price per round trip. r = net P&L / risk,
  pct = net P&L / entry price * 100.

Every signal is traded on its own (no position limits, overlaps allowed).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADE_COLUMNS = [
    "setup", "direction", "signal_bar", "signal_date", "entry_bar", "entry_date", "entry",
    "stop", "target", "risk", "exit_bar", "exit_date", "exit", "exit_reason", "bars",
    "pnl", "r", "pct",
]


def _exit_for(direction, fill, stop, target, entry_bar, o, h, l, c, max_hold):
    """Return (exit_bar, exit_price, reason) for one filled trade."""
    n = len(o)
    long = direction > 0

    # Entry bar: stop if touched; target only if the close is beyond it.
    if (l[entry_bar] <= stop) if long else (h[entry_bar] >= stop):
        return entry_bar, stop, "stop"
    if (c[entry_bar] >= target) if long else (c[entry_bar] <= target):
        return entry_bar, target, "target"

    last = entry_bar + max_hold
    for j in range(entry_bar + 1, min(last, n - 1) + 1):
        if long:
            if o[j] <= stop:
                return j, o[j], "gap_stop"
            if o[j] >= target:
                return j, o[j], "gap_target"
            if l[j] <= stop:
                return j, stop, "stop"
            if h[j] >= target:
                return j, target, "target"
        else:
            if o[j] >= stop:
                return j, o[j], "gap_stop"
            if o[j] <= target:
                return j, o[j], "gap_target"
            if h[j] >= stop:
                return j, stop, "stop"
            if l[j] <= target:
                return j, target, "target"
        if j == last:
            return j, c[j], "max_hold"
    return n - 1, c[n - 1], "open"


def simulate(
    df: pd.DataFrame,
    signals: pd.DataFrame,
    target_r: float = 2.0,
    max_hold: int = 20,
    cost_pct: float = 0.1,
) -> pd.DataFrame:
    """Trade every signal on ``df`` (the OHLC frame the signals were found on).

    ``signals`` needs columns bar, setup, direction, entry, stop, expiry (as
    returned by find_signals). An optional ``target_price`` column sets a fixed
    target per signal; where it is missing, NaN or not beyond the fill, the
    target is fill +/- target_r x risk. Returns one row per filled trade.
    """
    o, h, l, c = (df[col].to_numpy(dtype=float) for col in ("open", "high", "low", "close"))
    dates = df.index
    n = len(df)
    rows = []
    for sig in signals.itertuples(index=False):
        direction = int(sig.direction)
        long = direction > 0
        entry, stop = float(sig.entry), float(sig.stop)

        fill_bar, fill = None, None
        for j in range(int(sig.bar) + 1, min(int(sig.bar) + int(sig.expiry), n - 1) + 1):
            if long and h[j] >= entry:
                fill_bar, fill = j, max(o[j], entry)
                break
            if not long and l[j] <= entry:
                fill_bar, fill = j, min(o[j], entry)
                break
        if fill_bar is None:
            continue                                   # order expired unfilled
        risk = (fill - stop) * direction
        if risk <= 0:
            continue                                   # filled at or beyond the stop
        target = fill + direction * target_r * risk
        fixed = getattr(sig, "target_price", None)
        if fixed is not None and not pd.isna(fixed) and (float(fixed) - fill) * direction > 0:
            target = float(fixed)

        exit_bar, exit_price, reason = _exit_for(direction, fill, stop, target, fill_bar, o, h, l, c, max_hold)
        pnl = direction * (exit_price - fill) - cost_pct / 100 * fill
        rows.append({
            "setup": sig.setup, "direction": direction,
            "signal_bar": int(sig.bar), "signal_date": dates[int(sig.bar)],
            "entry_bar": fill_bar, "entry_date": dates[fill_bar], "entry": fill,
            "stop": stop, "target": target, "risk": risk,
            "exit_bar": exit_bar, "exit_date": dates[exit_bar], "exit": float(exit_price),
            "exit_reason": reason, "bars": exit_bar - fill_bar,
            "pnl": pnl, "r": pnl / risk, "pct": pnl / fill * 100,
        })
    return pd.DataFrame(rows, columns=TRADE_COLUMNS)


def _stats(trades: pd.DataFrame) -> dict:
    r = trades["r"]
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    return {
        "trades": len(trades),
        "win_rate": float((r > 0).mean()) if len(r) else np.nan,
        "avg_r": float(r.mean()) if len(r) else np.nan,
        "total_r": float(r.sum()),
        "profit_factor": float(gains / losses) if losses > 0 else (np.inf if gains > 0 else np.nan),
        "avg_pct": float(trades["pct"].mean()) if len(r) else np.nan,
        "avg_bars": float(trades["bars"].mean()) if len(r) else np.nan,
    }


def summarize(trades: pd.DataFrame) -> pd.DataFrame:
    """Per-setup statistics plus an ALL row. Open trades are left out."""
    closed = trades[trades["exit_reason"] != "open"]
    rows = {setup: _stats(group) for setup, group in closed.groupby("setup", sort=True)}
    rows["ALL"] = _stats(closed)
    out = pd.DataFrame.from_dict(rows, orient="index")
    out.index.name = "setup"
    return out
