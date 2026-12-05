"""Daily scan: today's Al Brooks setups, ranked by their own backtest record.

For every symbol in the universe:
1. skip it if it has fewer than min_bars bars, a last close below min_price,
   a 20-day average turnover (close x volume) below min_avg_turnover_cr crore,
   or no bar for the latest completed session (stale or suspended);
2. find its signals and backtest all of them except those on the last bar;
3. keep as candidates the signals on the last ``lookback`` bars whose entry
   stop has not triggered and has not expired.
Each candidate is scored by blending its stock's record for that setup with
the whole universe's record: score = w*stock_avg_r + (1-w)*universe_avg_r,
w = n/(n+10), n = the stock's past trades in that setup.

Command line: ``python -m pa_scanner scan`` (see pa_scanner/cli.py).
"""

from __future__ import annotations

import logging
import math
import time

import numpy as np
import pandas as pd

from pa_scanner.config import Settings, load_settings
from pa_scanner.data.calendar import latest_completed_session
from pa_scanner.data.store import DailyStore
from pa_scanner.data.universe import load_universe
from pa_scanner.engine.backtest import TRADE_COLUMNS, simulate, summarize
from pa_scanner.engine.bars import prepare
from pa_scanner.engine.setups import SETUPS, find_signals
from pa_scanner.engine.targets import compute_targets

LOGGER = logging.getLogger(__name__)

CRORE = 1e7
TURNOVER_DAYS = 20
SHRINK_TRADES = 10            # w = n / (n + 10)
PROGRESS_EVERY = 50

CANDIDATE_COLUMNS = [
    "symbol", "setup", "side", "signal_date", "close", "entry_stop", "stop_loss", "target",
    "t1", "t2", "t3", "t3_basis", "risk_pct", "trend", "always_in", "orders_left",
    "stock_trades", "stock_win_rate", "stock_avg_r",
    "universe_trades", "universe_win_rate", "universe_avg_r", "score",
]


def position_size(capital: float, entry: float, stop: float, risk_per_trade_pct: float = 1.0) -> int:
    """Shares to buy/sell so a stop-out loses ``risk_per_trade_pct`` % of capital."""
    risk_per_share = abs(entry - stop)
    if risk_per_share <= 0 or capital <= 0:
        return 0
    return int(math.floor(capital * risk_per_trade_pct / 100 / risk_per_share))


def blend_score(stock_trades: int, stock_avg_r: float, universe_avg_r: float) -> float:
    """w*stock + (1-w)*universe with w = n/(n+10); a stock with no history uses the universe."""
    n = int(stock_trades or 0)
    w = n / (n + SHRINK_TRADES)
    stock = stock_avg_r if n and not pd.isna(stock_avg_r) else 0.0
    return w * stock + (1 - w) * universe_avg_r


def skip_reason(df: pd.DataFrame, settings: Settings, session) -> str | None:
    """Why a symbol is not scanned, or None."""
    if len(df) < settings.min_bars:
        return "too_few_bars"
    if df.index[-1].date() < session:
        return "stale"
    if df["close"].iloc[-1] < settings.min_price:
        return "low_price"
    turnover = (df["close"] * df["volume"]).tail(TURNOVER_DAYS).mean() / CRORE
    if not turnover >= settings.min_avg_turnover_cr:
        return "low_turnover"
    return None


def open_candidates(prepared: pd.DataFrame, signals: pd.DataFrame, lookback: int = 1) -> pd.DataFrame:
    """Signals on the last ``lookback`` bars whose stop order is still working.

    A signal on bar b is dropped if any bar after it reached the entry
    (triggered) or if its ``expiry`` bars are used up.
    """
    if signals.empty:
        return signals.assign(orders_left=pd.Series(dtype=int))
    last = len(prepared) - 1
    high = prepared["high"].to_numpy()
    low = prepared["low"].to_numpy()
    keep, left = [], []
    for row in signals.itertuples():
        b = int(row.bar)
        if b <= last - lookback:
            continue
        used = last - b
        if used >= int(row.expiry):
            continue
        after = slice(b + 1, last + 1)
        if row.direction > 0 and (high[after] >= row.entry).any():
            continue
        if row.direction < 0 and (low[after] <= row.entry).any():
            continue
        keep.append(row.Index)
        left.append(int(row.expiry) - used)
    return signals.loc[keep].assign(orders_left=left)


def tick_away(price: float, direction: int, tick: float = 0.05) -> float:
    """Round onto the tick grid: up for direction +1, down for -1 (exact prices stay put)."""
    steps = price / tick
    steps = math.ceil(steps - 1e-6) if direction > 0 else math.floor(steps + 1e-6)
    return round(steps * tick, 2)


def _candidate_rows(
    symbol: str, prepared: pd.DataFrame, live: pd.DataFrame, target_r: float, tick: float = 0.05,
) -> list[dict]:
    """One row per live signal. Entry and stop are moved onto the tick grid, away from the
    signal bar (long entry up, long stop down; shorts mirror), so the order prices are valid."""
    rows = []
    for sig in live.itertuples(index=False):
        b = int(sig.bar)
        entry = tick_away(sig.entry, sig.direction, tick)
        stop = tick_away(sig.stop, -sig.direction, tick)
        sig = sig._replace(entry=entry, stop=stop)
        risk = abs(sig.entry - sig.stop)
        bull, bear = bool(prepared["bull_trend"].iat[b]), bool(prepared["bear_trend"].iat[b])
        rows.append({
            "symbol": symbol, "setup": sig.setup, "side": "BUY" if sig.direction > 0 else "SELL",
            "signal_date": sig.date.date(), "close": float(prepared["close"].iat[-1]),
            "entry_stop": float(sig.entry), "stop_loss": float(sig.stop),
            "target": float(sig.entry + sig.direction * target_r * risk),
            **compute_targets(prepared, sig, tick),
            "risk_pct": float(risk / sig.entry * 100),
            "trend": "bull" if bull else "bear" if bear else "range",
            "always_in": int(prepared["always_in"].iat[b]),
            "orders_left": int(sig.orders_left),
        })
    return rows


def scan(
    settings: Settings | None = None,
    lookback: int = 1,
    update: bool = True,
    symbols: list[str] | None = None,
    store: DailyStore | None = None,
    capital: float | None = None,
    risk_per_trade_pct: float = 1.0,
    patch_nse: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (candidates sorted by score, historical trades of every scanned symbol).

    ``candidates.attrs["skipped"]`` counts the symbols left out, by reason.
    With ``capital``, candidates get a ``qty`` column (see position_size).
    ``patch_nse`` fills the latest session from the NSE bhavcopy where Yahoo lacks it.
    """
    settings = settings or load_settings()
    started = time.monotonic()
    enabled = [name for name in SETUPS if name not in set(settings.disabled_setups)]
    if not enabled:
        LOGGER.warning(
            "Every setup is disabled (Settings.disabled_setups, see output/validation.md): "
            "the scan will return no candidates. Set disabled_setups = [] in config.toml to scan anyway."
        )
    store = store or DailyStore(root=settings.store_root, history_start=settings.history_start)
    symbols = symbols if symbols is not None else load_universe(settings.universe)
    if update:
        store.update(symbols)
    if patch_nse:
        store.patch_latest_from_nse_eod(symbols)
    session = latest_completed_session(store.clock())

    candidate_rows: list[dict] = []
    trades_list: list[pd.DataFrame] = []
    skipped: dict[str, int] = {}
    total = len(symbols)
    for count, symbol in enumerate(symbols, 1):
        try:
            df = store.load(symbol)
            reason = skip_reason(df, settings, session)
            if reason:
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            prepared = prepare(df)
            signals = find_signals(
                prepared, tick=settings.tick, disabled=settings.disabled_setups, prepared=True,
            )
            last = len(prepared) - 1
            history = simulate(
                df, signals[signals["bar"] < last],
                target_r=settings.target_r, max_hold=settings.max_hold, cost_pct=settings.cost_pct,
            )
            if not history.empty:
                trades_list.append(history.assign(symbol=symbol))
            live = open_candidates(prepared, signals, lookback)
            candidate_rows += _candidate_rows(symbol, prepared, live, settings.target_r, settings.tick)
        except FileNotFoundError:
            skipped["no_data"] = skipped.get("no_data", 0) + 1
        except Exception as exc:  # one bad symbol must not stop the scan
            LOGGER.warning("%s failed: %s", symbol, exc)
            skipped["error"] = skipped.get("error", 0) + 1
        if count % PROGRESS_EVERY == 0 or count == total:
            LOGGER.info("%d/%d symbols", count, total)

    trades = (pd.concat(trades_list, ignore_index=True) if trades_list
              else pd.DataFrame(columns=[*TRADE_COLUMNS, "symbol"]))
    candidates = _rank(pd.DataFrame(candidate_rows), trades)
    if capital is not None and not candidates.empty:
        candidates["qty"] = [
            position_size(capital, e, s, risk_per_trade_pct)
            for e, s in zip(candidates["entry_stop"], candidates["stop_loss"])
        ]
    candidates.attrs["skipped"] = skipped
    candidates.attrs["session"] = session.isoformat()
    candidates.attrs["universe_size"] = total
    candidates.attrs["scanned"] = total - sum(skipped.values())
    candidates.attrs["disabled"] = [name for name in SETUPS if name in set(settings.disabled_setups)]
    LOGGER.info(
        "Scan for %s done in %.1fs: %d candidates from %d symbols; skipped %s",
        session, time.monotonic() - started, len(candidates), total - sum(skipped.values()),
        skipped or "none",
    )
    return candidates, trades


def _rank(rows: pd.DataFrame, trades: pd.DataFrame) -> pd.DataFrame:
    """Attach stock and universe statistics per setup, score and sort."""
    if rows.empty:
        return pd.DataFrame(columns=CANDIDATE_COLUMNS)
    closed = trades[trades["exit_reason"] != "open"] if not trades.empty else trades
    universe = summarize(closed) if not closed.empty else pd.DataFrame()
    if not closed.empty:
        per_stock = closed.groupby(["symbol", "setup"])["r"].agg(
            stock_trades="size", stock_win_rate=lambda r: (r > 0).mean(), stock_avg_r="mean",
        )
    else:
        per_stock = pd.DataFrame(columns=["stock_trades", "stock_win_rate", "stock_avg_r"])

    out = rows.join(per_stock, on=["symbol", "setup"])
    out["stock_trades"] = out["stock_trades"].fillna(0).astype(int)
    for column, source in (("universe_trades", "trades"), ("universe_win_rate", "win_rate"),
                           ("universe_avg_r", "avg_r")):
        out[column] = out["setup"].map(universe[source]) if source in universe else np.nan
    out["universe_trades"] = out["universe_trades"].fillna(0).astype(int)
    out["score"] = [
        blend_score(n, s, u) for n, s, u in zip(out["stock_trades"], out["stock_avg_r"], out["universe_avg_r"])
    ]
    out = out.sort_values("score", ascending=False, na_position="last", kind="stable")
    return out[CANDIDATE_COLUMNS].reset_index(drop=True)
