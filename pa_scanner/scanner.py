"""Daily scan: today's Al Brooks setups, ranked by their own backtest record.

For every symbol in the universe:
1. skip it if it has fewer than min_bars bars, a last close below min_price,
   a 20-day average turnover (close x volume) below min_avg_turnover_cr crore,
   or no bar for the latest completed session (suspended, or Yahoo and the NSE
   bhavcopy have not published it yet: listed in the header, never silently);
2. find its signals and backtest all of them except those on the last bar;
3. keep as candidates the signals on the last ``lookback`` bars whose entry
   stop has not triggered and has not expired.
Each candidate is scored by blending its stock's record for that setup with
the whole universe's record: score = w*stock_avg_r + (1-w)*universe_avg_r,
w = n/(n+10), n = the stock's past trades in that setup.

Command line: ``python -m pa_scanner scan`` (see pa_scanner/cli.py).
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import math
import multiprocessing
import os
import signal
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import numpy as np
import pandas as pd

from pa_scanner import ratings, research
from pa_scanner.config import Settings, load_settings
from pa_scanner.data.calendar import latest_completed_session
from pa_scanner.data.store import MASTER_INDEX, DailyStore
from pa_scanner.data.bse import bse_ticker, splice_bse, splice_former
from pa_scanner.data.symbols import canonical_symbol
from pa_scanner.data.universe import listing_dates, load_universe
from pa_scanner.engine import band_cloud
from pa_scanner.engine.backtest import TRADE_COLUMNS, simulate, summarize
from pa_scanner.engine.bars import prepare
from pa_scanner.engine.setups import SETUPS, find_signals
from pa_scanner.engine.targets import compute_targets
from pa_scanner.progress import DOWNLOAD_NAMES, Reporter

LOGGER = logging.getLogger(__name__)

CRORE = 1e7
TURNOVER_DAYS = 20
SHRINK_TRADES = 10            # w = n / (n + 10)

CANDIDATE_COLUMNS = [
    "symbol", "setup", "side", "signal_date", "close", "entry_stop", "stop_loss", "target",
    "t1", "t2", "t3", "t3_basis", "risk_pct", "trend", "always_in", "orders_left", "expiry",
    "filters", "n_filters", "pa", "smc", "ob", "total", "tags", "ob_stop",
    "stock_trades", "stock_win_rate", "stock_avg_r",
    "universe_trades", "universe_win_rate", "universe_avg_r", "score", "bse_rows",
    "band_up", "band_n", "cloud_pos", "cloud_green", "cloud_ahead_green", "mtf_up", "mtf_n", "rule_ok",
    "disabled",
]
BAND_SETUPS = set(band_cloud.SETUP.values())
MAX_POSITION_PCT = 20.0       # default cap: one position at most 20% of capital
CURATED_MIN_BARS = 60          # curated stocks: no price / turnover filter, only 60 bars
FILTER_NAMES = {               # the context filters of pa_scanner.research (edge_research.md)
    "F1": "market always-in", "F2": "strong trend", "F3": "not barbwire",
    "F4": "signal bar", "F5": "at the EMA", "F6": "relative strength",
}


def index_context(store: DailyStore) -> pd.DataFrame:
    """^NSEI context for the F1 / F6 filters; empty (both filters fail) without ^NSEI."""
    try:
        return research.index_context(store)
    except Exception as exc:
        LOGGER.debug("No ^NSEI context: %s", exc)
        return pd.DataFrame(columns=["idx_close", "idx_ema", "idx_always_in", "idx_ret60"],
                            index=pd.DatetimeIndex([], name="date"), dtype=float)


def passed_filters(flags: dict, bar: int, direction: int, setup: str) -> list[str]:
    """Context filters passed at ``bar`` (flags from research.compute_filters).
    F5 (location) applies to pullback setups and the random baseline only."""
    side = 0 if direction > 0 else 1
    out = []
    for name in FILTER_NAMES:
        if name == "F5" and setup not in research.PULLBACK and setup != research.RANDOM:
            continue
        if bool(flags[name][side][bar]):
            out.append(name)
    return out


def sized(
    capital: float, entry: float, stop: float, risk_per_trade_pct: float = 1.0,
    max_position_pct: float | None = None,
) -> tuple[int, bool]:
    """(qty, capped): qty = min(floor(capital x risk% / risk per share),
    floor(capital x max_position% / entry)); capped is True when the second one is smaller."""
    risk_per_share = abs(entry - stop)
    if risk_per_share <= 0 or capital <= 0 or entry <= 0:
        return 0, False
    qty = int(math.floor(capital * risk_per_trade_pct / 100 / risk_per_share + 1e-9))
    if max_position_pct is not None:
        cap = int(math.floor(capital * max_position_pct / 100 / entry + 1e-9))
        if cap < qty:
            return cap, True
    return qty, False


def position_size(
    capital: float, entry: float, stop: float, risk_per_trade_pct: float = 1.0,
    max_position_pct: float | None = None,
) -> int:
    """Shares to buy/sell so a stop-out loses ``risk_per_trade_pct`` % of capital,
    but at most ``max_position_pct`` % of capital in the position (None = no cap)."""
    return sized(capital, entry, stop, risk_per_trade_pct, max_position_pct)[0]


def blend_score(stock_trades: int, stock_avg_r: float, universe_avg_r: float) -> float:
    """w*stock + (1-w)*universe with w = n/(n+10); a stock with no history uses the universe."""
    n = int(stock_trades or 0)
    w = n / (n + SHRINK_TRADES)
    stock = stock_avg_r if n and not pd.isna(stock_avg_r) else 0.0
    return w * stock + (1 - w) * universe_avg_r


def skip_check(df: pd.DataFrame, settings: Settings, session,
               bars: int | None = None) -> tuple[str, float, str] | None:
    """(reason, failing value, readable value) when a symbol is not scanned, else None.

    ``df`` is the NSE history (price, turnover and freshness use it alone);
    ``bars`` is the history length for min_bars when BSE bars were spliced in.
    """
    bars = len(df) if bars is None else bars
    if bars < settings.min_bars:
        if df.attrs.get("price_break"):
            return ("corporate_action", float(bars),
                    f"corporate action on {df.attrs['price_break']} ({df.attrs.get('price_break_gap', 0):+.0f}% gap), "
                    f"history too short: {bars:,} bars since")
        return "too_few_bars", float(bars), f"history {bars:,} bars"
    if df.index[-1].date() < session:
        return ("stale", float((session - df.index[-1].date()).days),
                f"no bar for {session:%a} {session.day} {session:%b} (suspended or not published yet), "
                f"last bar {df.index[-1].date()}")
    if df["close"].iloc[-1] < settings.min_price:
        price = float(df["close"].iloc[-1])
        return "low_price", price, f"price {price:,.2f}"
    turnover = (df["close"] * df["volume"]).tail(TURNOVER_DAYS).mean() / CRORE
    if not turnover >= settings.min_avg_turnover_cr:
        value = 0.0 if pd.isna(turnover) else float(turnover)
        return "low_turnover", value, f"turnover {value:,.2f} cr"
    return None


def skip_reason(df: pd.DataFrame, settings: Settings, session) -> str | None:
    """Why a symbol is not scanned, or None."""
    check = skip_check(df, settings, session)
    return check[0] if check else None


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
    ctx: pd.DataFrame | None = None, features: tuple[dict, dict] | None = None,
    band: pd.DataFrame | None = None,
) -> list[dict]:
    """One row per live signal. Entry and stop are moved onto the tick grid, away from the
    signal bar (long entry up, long stop down; shorts mirror), so the order prices are valid.
    With ``ctx`` (index_context) each row lists the context filters it passes; with
    ``features`` (ratings.stock_features) it also gets PA / SMC / OB / TOTAL, the tag list
    and the E4 OB stop (Brooks setups whose signal bar sits in an order block). With ``band``
    (engine.band_cloud.features) every row gets the Trend columns (band_up, cloud_pos, ...) and
    band + cloud rows get their own tags (trendline, EMA set, band, cloud, MTF)."""
    rows = []
    F, flags = features if features is not None else (None, None)
    if flags is None and ctx is not None and len(live):
        flags = research.compute_filters(prepared, ctx)
    for sig in live.itertuples(index=False):
        b = int(sig.bar)
        entry = tick_away(sig.entry, sig.direction, tick)
        stop = tick_away(sig.stop, -sig.direction, tick)
        sig = sig._replace(entry=entry, stop=stop)
        passed = passed_filters(flags, b, int(sig.direction), sig.setup) if flags is not None else []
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
            "orders_left": int(sig.orders_left), "expiry": int(sig.expiry),
            "filters": " ".join(passed), "n_filters": len(passed), "_bar": b, "_direction": int(sig.direction),
            "rule_ok": bool(getattr(sig, "rule_ok", True)),
        })
        if sig.setup in ratings.SMC_OB.values():                 # T3 from the SMC levels
            rows[-1].update(t3=float(sig.t3), t3_basis=sig.t3_basis)
        if sig.setup in BAND_SETUPS:                             # T3 from the breakout leg
            rows[-1].update(t3=float(sig.t3), t3_basis=sig.t3_basis)
            if band is not None:
                rows[-1]["_band_tags"] = band_cloud.tags(sig, band, len(prepared) - 1)
        if band is not None:
            rows[-1].update(band_cloud.trend_columns(band, b))
    # the band setup is left out of the Brooks confluence count, so other ratings do not change
    brooks = [r for r in rows if r["setup"] not in ratings.SMC_OB.values() and r["setup"] not in BAND_SETUPS]
    for row in rows:
        b, d = row.pop("_bar"), row.pop("_direction")
        extra = row.pop("_band_tags", [])
        if F is None:
            continue
        fires = row["setup"] not in ratings.SMC_OB.values()
        confluence = sum(r["side"] == row["side"] and r["signal_date"] == row["signal_date"] for r in brooks)
        if row["setup"] in BAND_SETUPS:
            confluence += 1
        row.update(ratings.rate(F, b, d, row["entry_stop"], row["stop_loss"], fires=fires,
                                confluence=confluence if fires else 0, n_filters=row["n_filters"]))
        if extra:
            row["tags"] = " | ".join([t for t in (row["tags"],) if t] + extra)
        brooks_setup = fires and row["setup"] not in BAND_SETUPS
        row["ob_stop"] = ratings.ob_stop(F, b, d, tick) if brooks_setup else float("nan")
    return rows


# ---- one stock (phase 3), here or in a worker process --------------------------------------

@dataclasses.dataclass
class _Job:
    """What every stock of one scan needs (picklable: sent once to each worker)."""
    settings: Settings
    relaxed: Settings              # the filters of the ``always`` symbols
    session: object
    ctx: pd.DataFrame
    disabled: frozenset
    lookback: int
    backtest: bool
    on_stock: object = None


def _one_stock(job: _Job, store: DailyStore, symbol: str, listed: bool, spliced: pd.DataFrame | None) -> dict:
    """Scan one stock: {"symbol", "last_date", "skip": None or (reason, value, detail),
    "relaxed_only", "rows", "trades", "value" (what on_stock returned)}. ``listed``: an
    ``always`` symbol; ``spliced``: its bars with older history in front. Never raises."""
    out = {"symbol": symbol, "last_date": None, "skip": None, "relaxed_only": False, "rows": [],
           "trades": None, "value": None}
    settings = job.settings
    try:
        df = store.load(symbol)
        if len(df):
            out["last_date"] = df.index[-1].date()
        history_df = df if spliced is None else spliced            # NSE, or BSE + NSE
        out["skip"] = skip_check(df, job.relaxed if listed else settings, job.session, bars=len(history_df))
        if out["skip"]:
            return out
        out["relaxed_only"] = bool(listed and skip_check(df, settings, job.session, bars=len(history_df)))
        prepared = prepare(history_df)
        features = ratings.stock_features(prepared, job.ctx)
        signals = find_signals(prepared, tick=settings.tick, prepared=True,
                               disabled=[x for x in job.disabled if x in SETUPS])
        smc = ratings.smc_ob_signals(features[0], prepared.index, settings.tick)
        smc = smc[~smc["setup"].isin(job.disabled)]
        band = band_cloud.features(prepared, settings.band_ema_set)
        band.attrs.pop("mtf", None)       # the grid is for `pa stock`; pandas copies attrs all the time
        bsig = band_cloud.signals(prepared, band, settings.tick,       # wide stops shown, flagged
                                  trendline_required=settings.band_trendline_required, wide=True)
        bsig = bsig[~bsig["setup"].isin(job.disabled)]
        extra = [x for x in (smc, bsig) if len(x)]
        if extra:
            signals = pd.concat([signals, *extra], ignore_index=True).sort_values(
                ["bar", "setup"], kind="stable").reset_index(drop=True)
        rule_ok = (signals["rule_ok"].fillna(True).astype(bool) if "rule_ok" in signals
                   else pd.Series(True, index=signals.index))
        signals = signals.assign(rule_ok=rule_ok)
        live = open_candidates(prepared, signals, job.lookback)
        out["rows"] = _candidate_rows(symbol, prepared, live, settings.target_r, settings.tick, job.ctx,
                                      features=features, band=band)
        for row in out["rows"]:
            row["bse_rows"] = int(history_df.attrs.get("bse_rows", 0))
        if job.on_stock is not None:
            out["value"] = job.on_stock(symbol, prepared, features)
    except FileNotFoundError:
        out["skip"] = ("no_data", None, "no stored file")
        return out
    except Exception as exc:  # one bad symbol must not stop the scan
        LOGGER.debug("%s failed: %s", symbol, exc)
        out["skip"] = ("error", None, f"{type(exc).__name__}: {exc}"[:120])
        return out
    if job.backtest:
        try:
            old = signals[(signals["bar"] < len(prepared) - 1) & signals["rule_ok"]]    # HIST stats: rules only
            out["trades"] = simulate(history_df, old, target_r=settings.target_r,
                                     max_hold=settings.max_hold, cost_pct=settings.cost_pct)
        except Exception as exc:
            LOGGER.debug("%s backtest failed: %s", symbol, exc)
    return out


_WORKER: dict = {}
MIN_PARALLEL = 100            # fewer stocks: starting workers costs more than it saves


def worker_count(jobs: int = 0) -> int:
    """``jobs``, or for 0 all processors but two, at most 8."""
    return jobs if jobs > 0 else max(1, min(8, (os.cpu_count() or 1) - 2))


def _start_worker(job: _Job, root, history_start: str, now) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)          # Ctrl+C: the parent stops the pool
    store = DailyStore(root=root, history_start=history_start, clock=lambda: now)
    if hasattr(job.on_stock, "store"):
        job.on_stock.store = store
    _WORKER.update(job=job, store=store)


def _in_worker(item: tuple) -> dict:
    return _one_stock(_WORKER["job"], _WORKER["store"], *item)


@contextlib.contextmanager
def _no_ctrl_c():
    """Ctrl+C ignored for the split second it takes to start the workers (press it again). They
    inherit that, so that it never prints their tracebacks. Holding the signal back instead can
    stop the pool while its workers are half started, which hung."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, old)


def _each_stock(job: _Job, store: DailyStore, work: list[tuple], jobs: int):
    """_one_stock of every (symbol, listed, spliced bars), in order."""
    if jobs <= 1 or len(work) < MIN_PARALLEL or type(store) is not DailyStore:
        for item in work:
            yield _one_stock(job, store, *item)
        return
    pool = ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("spawn"), initializer=_start_worker,
                               initargs=(job, store.root, store.history_start, store.clock()))
    done = 0
    try:
        with _no_ctrl_c():                                # the workers start while map queues the work
            results = pool.map(_in_worker, work, chunksize=8)
        for result in results:
            yield result
            done += 1
    except BrokenProcessPool:                             # a worker was killed (memory, for one)
        LOGGER.warning("A scan worker stopped; scanning the other %d stocks without workers", len(work) - done)
        for item in work[done:]:
            yield _one_stock(job, store, *item)
    finally:                                              # also on Ctrl+C: drop what is queued
        pool.shutdown(wait=True, cancel_futures=True)


def scan(
    settings: Settings | None = None,
    lookback: int = 1,
    update: bool = True,
    symbols: list[str] | None = None,
    store: DailyStore | None = None,
    capital: float | None = None,
    risk_per_trade_pct: float = 1.0,
    patch_nse: bool = False,
    max_position_pct: float | None = MAX_POSITION_PCT,
    include_disabled: bool = False,
    reporter: Reporter | None = None,
    refresh: bool = False,
    bse_backfill: bool = False,
    on_stock=None,
    on_result=None,
    jobs: int = 1,
    backtest: bool = True,
    scan_step: bool = True,
    always: list[str] | None = None,
    splice: list[str] | dict[str, str] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (candidates sorted by score, historical trades of every scanned symbol).

    ``candidates.attrs["skipped"]`` counts the symbols left out, by reason.
    With ``capital``, candidates get ``qty`` and ``qty_capped`` (see sized).
    ``include_disabled`` also scans the disabled setups, marked in the ``disabled``
    column (the terminal hides them unless asked).
    ``patch_nse`` only labels the provider "nse": the update fills the latest session
    from the NSE bhavcopy where Yahoo lacks it with any provider but offline.
    ``bse_backfill`` prepends BSE bars from before NSE listing for stocks with
    fewer than min_bars NSE bars (see pa_scanner.data.bse); candidates get
    ``bse_rows``.
    ``reporter`` (pa_scanner.progress.Reporter) shows the four phases on stderr;
    the default prints nothing. ``refresh`` downloads even up-to-date symbols again.
    ``on_stock(symbol, prepared, features)`` is called for every eligible stock
    (features = ratings.stock_features); what it returns goes to ``on_result(symbol, value)``,
    always called in this process, in the order of the symbols. ``backtest=False`` skips
    phase 4 (no HIST stats, ``trades`` comes back empty).
    ``jobs``: worker processes for phase 3 (``worker_count`` picks a number); with more than
    1, ``on_stock`` must be picklable and runs in the workers. The results are the same.
    Each step prints one permanent line on the reporter (✓ / ✗, counts, time):
    universe, Yahoo update, NSE bhavcopy fill (or the offline note), BSE backfill
    if asked, and the scan itself unless ``scan_step=False`` (the daily run prints
    its own scan line with the section counts, timed from
    ``candidates.attrs["scan_started"]``, the reporter clock).
    ``always``: symbols scanned in any case (your curated list, pa_scanner/curated.py), added
    to the universe, without the price and turnover filters and with CURATED_MIN_BARS bars
    instead of min_bars (the latest session's bar is still needed). A universe symbol with
    the same base name but another ticker (SPELS vs SPELS.BO) is replaced by the ``always`` one.
    ``splice``: list symbols scanned on their NSE bars with the stored BSE (.BO) history in
    front (pa_scanner.curated.splice decided which; the BSE file is not downloaded here); a
    dict {symbol: ticker} names the ticker whose bars go in front (a former listing:
    pa_scanner/lists.py, data/bse.splice_former).
    """
    settings = settings or load_settings()
    started = time.monotonic()
    enabled = [name for name in SETUPS if name not in set(settings.disabled_setups)]
    if not enabled and not include_disabled:
        LOGGER.warning(
            "Every setup is disabled (Settings.disabled_setups, see output/validation.md): "
            "the scan will return no candidates. Set disabled_setups = [] in config.toml to scan anyway."
        )
    store = store or DailyStore(root=settings.store_root, history_start=settings.history_start)
    report = reporter or Reporter.silent()
    clock = report.clock
    with report.step("Universe loaded") as step:
        named = symbols is None
        symbols = load_universe(settings.universe) if named else symbols
        always = list(dict.fromkeys(always or []))
        before = len(symbols)
        if always:
            symbols, _ = merge_symbols(symbols, always)
        try:
            listing = listing_dates()
        except Exception as exc:                 # listing dates only refine the completeness check
            LOGGER.debug("No listing dates: %s", exc)
            listing = {}
        # "2,447 stocks in all_nse (180 curated: 162 already in all_nse, 18 added)": the added
        # ones are what the total grew by (a curated SPELS.BO replacing the universe's SPELS is
        # already in, under another ticker)
        where = settings.universe if named else "the list"
        added = max(len(symbols) - before, 0)
        step.ok(f"{len(symbols):,} stocks" + (f" in {settings.universe}" if named else "")
                + (f" ({len(always):,} curated: {len(always) - added:,} already in {where}, {added:,} added)"
                   if always else ""))
    relaxed = dataclasses.replace(settings, min_price=0.0, min_avg_turnover_cr=0.0,
                                  min_bars=CURATED_MIN_BARS, disabled_source=settings.disabled_source)
    always_set = set(always)
    session = latest_completed_session(store.clock())
    day = f"{session:%a} {session.day} {session:%b %Y}"
    provider = "offline" if not update else ("nse" if patch_nse else "yahoo")
    update_counts: dict[str, int] = {}
    nse_status: str | None = None
    nse_flagged: list[str] = []

    # [1/4] + [2/4]: bring the store up to date
    if update:
        started_yahoo = clock()
        yahoo_step: dict = {}

        def yahoo_done(counts: dict) -> None:
            """Between Yahoo and the NSE fill (store.update): the Yahoo line, now."""
            ok, text = _yahoo_line(counts, day)
            (report.done if ok else report.failed)("Yahoo update", text, clock() - started_yahoo)
            yahoo_step["nse_started"] = clock()

        report.start(1, "Checking data store")
        # ^NSEI first: its dates are the session master for cleaning (store.valid_sessions)
        to_update = [MASTER_INDEX, *[x for x in symbols if store.ticker(x) != MASTER_INDEX]]
        try:
            plan = store.plan(to_update, refresh=refresh, listing_dates=listing)
            report.end(f"{len(plan.tickers):,} symbols, {len(plan.cached):,} already up to date for {day}"
                       + (f", {len(plan.backfill):,} to backfill (history starts too late)" if plan.backfill else "")
                       + (" (--refresh: downloading again)" if refresh else ""))
            report.phase(2, f"Downloading {plan.todo:,} symbols")
            # update() itself fills from the NSE bhavcopy what Yahoo lacks (any provider but offline)
            with report.bar(len(plan.tickers), "Downloading", names=DOWNLOAD_NAMES) as bar:
                summary = store.update(to_update, progress=bar, plan=plan, on_yahoo_done=yahoo_done)
        except KeyboardInterrupt:
            if not report.stopped:
                report.failed("NSE bhavcopy fill" if yahoo_step else "Yahoo update", "stopped by user")
            raise
        except Exception as exc:
            label, since = (("NSE bhavcopy fill", yahoo_step["nse_started"]) if yahoo_step
                            else ("Yahoo update", started_yahoo))
            report.failed(label, f"{type(exc).__name__}: {exc}", clock() - since)
            raise
        if not yahoo_step:                       # update() returned before the NSE step (nothing to do)
            yahoo_done({"up_to_date": summary["cached"], "updated": len(summary["current"]),
                        "earlier_nse": len(summary["filled_nse"]), "without_bar": 0, "failed": 0,
                        "skipped": 0, "unreachable": 0})
        ok, text = _nse_line(summary)
        (report.done if ok else report.failed)("NSE bhavcopy fill", text, summary.get("nse_seconds"))
        update_counts = {"downloaded": summary["updated"] + summary["full_downloads"]
                         + len([t for t in summary["rebuilt_after_break"] if t not in summary["failed"]]),
                         "cached": summary["cached"], "backfilled": len(summary["backfilled"]),
                         "failed": len(summary["failed"]),
                         "skipped": len(summary["skipped"]),
                         "updated": len(summary["current"]),
                         "nse_patched": len(summary["filled_nse"]),
                         "missing": len(summary["missing"])}
        nse_status, nse_flagged = summary["nse_status"], summary["nse_flagged"]
        report.note(f"Data for {day}: updated {update_counts['updated']:,}, filled from NSE "
                    f"{update_counts['nse_patched']:,}, still missing {update_counts['missing']:,}"
                    + (f" ({summary['cached']:,} were already up to date)" if summary["cached"] else ""))
        if nse_status:
            report.note(nse_status)
        report.failures(summary["failed_reasons"], summary["skipped"], session.isoformat(),
                        missing=summary["missing"])
    else:
        report.start(1, "Checking data store")
        report.end("offline: using the stored history as it is")
        report.phase(2, "Downloading skipped (--provider offline)")
        report.done("Data update", "skipped (offline: using the stored history as it is)")

    # optional: BSE history before NSE listing for short-history stocks
    bse_frames: dict[str, pd.DataFrame] = {}
    bse_counts = {"spliced": 0, "rejected": 0, "nothing_earlier": 0}
    bse_notes: dict[str, str] = {}
    if bse_backfill:
        with report.step("BSE backfill") as step:
            bse_frames, bse_counts, bse_notes = _bse_backfill(store, symbols, settings, report, update)
            step.ok(f"{bse_counts['spliced']:,} spliced, {bse_counts['rejected']:,} refused, "
                    f"{bse_counts['nothing_earlier']:,} with no earlier BSE bars")

    if splice:                            # list stocks: BSE / former-listing history in front of their data
        frames, _counts, notes, _refused = _splice_frames(store, [x for x in splice if x not in bse_frames],
                                                          sources=splice if isinstance(splice, dict) else None)
        bse_frames.update(frames)
        bse_notes.update(notes)

    # [3/4] find today's setups; keep only the signals for phase 4
    scan_started = clock()
    ctx = index_context(store)
    eligible: list[str] = []              # passed every skip check (random baseline pool)
    relaxed_only: list[str] = []          # curated, scanned only thanks to the relaxed filters
    disabled = () if include_disabled else settings.disabled_setups
    candidate_rows: list[dict] = []
    past: dict[str, pd.DataFrame | None] = {}     # symbol -> its simulated trades (None: failed)
    skipped: dict[str, int] = {}
    last_dates: list = []                 # last stored date of every symbol with a file
    skipped_rows: list[dict] = []         # symbol, reason, value, detail (for --show-skipped)
    no_session_bar: list[str] = []        # symbols whose stored file ends before the session
    total = len(symbols)
    job = _Job(settings=settings, relaxed=relaxed, session=session, ctx=ctx, disabled=frozenset(disabled),
               lookback=lookback, backtest=backtest, on_stock=on_stock)
    work = [(symbol, symbol in always_set, bse_frames.get(symbol)) for symbol in symbols]
    report.phase(3, "Scanning setups")
    with report.bar(total, "Scanning") as bar:
        for one in _each_stock(job, store, work, jobs):
            symbol = one["symbol"]
            if one["last_date"] is not None:
                last_dates.append(one["last_date"])
                if one["last_date"] < session:
                    no_session_bar.append(symbol)
            if one["skip"] is None:
                eligible.append(symbol)
                if one["relaxed_only"]:
                    relaxed_only.append(symbol)
                candidate_rows += one["rows"]
                if backtest:
                    past[symbol] = one["trades"]
                if on_result is not None:
                    on_result(symbol, one["value"])
                status = "ok"
            else:
                reason, value, detail = one["skip"]
                skipped[reason] = skipped.get(reason, 0) + 1
                listed = listing.get(store.ticker(symbol))
                if reason == "too_few_bars" and listed:
                    detail += f", listed {listed}"
                if reason == "too_few_bars" and symbol in bse_notes:
                    detail += f"; BSE: {bse_notes[symbol]}"
                skipped_rows.append(dict(symbol=symbol, reason=reason, value=value, detail=detail))
                status = "failed" if reason == "error" else "skipped"
            bar.advance(1, status)

    # [4/4] the past trades of the scanned symbols, for WIN% / EDGE
    trades_list: list[pd.DataFrame] = []
    if backtest:
        report.phase(4, "Backtest stats")
    with (report.bar(len(past), "Backtest") if backtest else contextlib.nullcontext()) as bar:
        for symbol, history in past.items():
            if history is not None and not history.empty:
                trades_list.append(history.assign(symbol=symbol))
            bar.advance(1, "failed" if history is None else "ok")

    trades = (pd.concat(trades_list, ignore_index=True) if trades_list
              else pd.DataFrame(columns=[*TRADE_COLUMNS, "symbol"]))
    candidates = _rank(pd.DataFrame(candidate_rows), trades)
    candidates["disabled"] = candidates["setup"].isin(set(settings.disabled_setups)).astype(bool)
    if capital is not None:
        sizes = [sized(capital, e, s, risk_per_trade_pct, max_position_pct)
                 for e, s in zip(candidates["entry_stop"], candidates["stop_loss"])]
        candidates["qty"] = [q for q, _ in sizes]
        candidates["qty_capped"] = [c for _, c in sizes]
    candidates.attrs["skipped"] = skipped
    candidates.attrs["session"] = session.isoformat()
    candidates.attrs["universe_size"] = total
    candidates.attrs["scanned"] = total - sum(skipped.values())
    candidates.attrs["disabled"] = [name for name in SETUPS if name in set(settings.disabled_setups)]
    candidates.attrs["disabled_source"] = settings.disabled_source
    candidates.attrs["target_r"] = settings.target_r
    candidates.attrs["provider"] = provider
    candidates.attrs["skipped_rows"] = skipped_rows
    candidates.attrs["eligible"] = eligible
    candidates.attrs["relaxed_only"] = relaxed_only
    candidates.attrs["bse_backfill"] = bse_counts if bse_backfill else None
    candidates.attrs["spliced"] = sorted(x for x in (splice or []) if x in bse_frames)
    candidates.attrs["filters"] = {"min_price": settings.min_price,
                                   "min_turnover_cr": settings.min_avg_turnover_cr,
                                   "min_bars": settings.min_bars}
    candidates.attrs["update"] = update_counts
    candidates.attrs["sources"] = store.sources(symbols)
    candidates.attrs["with_data"] = len(last_dates)
    candidates.attrs["stale"] = sum(d < session for d in last_dates)
    candidates.attrs["stale_symbols"] = sorted(store.ticker(s).removesuffix(".NS") for s in no_session_bar)
    candidates.attrs["nse_status"] = nse_status
    candidates.attrs["nse_flagged"] = [t.removesuffix(".NS") for t in nse_flagged]
    candidates.attrs["data_as_of"] = max(last_dates).isoformat() if last_dates else None
    candidates.attrs["scan_started"] = scan_started
    if scan_step:
        report.done("Scan", f"{candidates.attrs['scanned']:,} stocks, {len(candidates):,} candidates",
                    clock() - scan_started)
    LOGGER.info(
        "Scan for %s done in %.1fs: %d candidates from %d symbols; skipped %s",
        session, time.monotonic() - started, len(candidates), total - sum(skipped.values()),
        skipped or "none",
    )
    return candidates, trades


def base_name(symbol: str) -> str:
    """RELIANCE.NS / RELIANCE.BO / EFFWA-SM -> RELIANCE / RELIANCE / EFFWA."""
    name = canonical_symbol(symbol)
    for suffix in ("-SM", "-ST", "-BE", "-BZ"):
        name = name.removesuffix(suffix)
    return name


def merge_symbols(universe: list[str], always: list[str]) -> tuple[list[str], int]:
    """(universe + the ``always`` symbols not in it, how many were added). A universe symbol
    whose base name is an ``always`` symbol's under another ticker is dropped."""
    mine = {base_name(s): s for s in always}
    kept = [s for s in universe if mine.get(base_name(s), s) == s]
    have = set(kept)
    extra = [s for s in always if s not in have]
    return kept + extra, len(extra)


def _yahoo_line(counts: dict, day: str) -> tuple[bool, str]:
    """(ok, text) for the Yahoo step line. Not ok only when Yahoo could not be reached:
    every download asked for failed, on network / rate-limit errors."""
    asked = counts["updated"] + counts["without_bar"] + counts["failed"]
    if counts["failed"] and counts["failed"] == asked and counts.get("unreachable"):
        return False, (f"Yahoo not reachable: all {counts['failed']:,} downloads failed (network or rate limit); "
                       f"{counts['up_to_date']:,} were already up to date")
    parts = [f"{counts['up_to_date']:,} up to date", f"{counts['updated']:,} updated"]
    if counts["earlier_nse"]:
        parts.append(f"{counts['earlier_nse']:,} keep the earlier NSE bar")
    if counts["without_bar"]:
        parts.append(f"{counts['without_bar']:,} without the {day} bar yet")
    if counts["failed"]:
        parts.append(f"{counts['failed']:,} failed")
    if counts["skipped"]:
        parts.append(f"{counts['skipped']:,} skipped (no Yahoo data)")
    return True, ", ".join(parts)


def _nse_line(summary: dict, show: int = 5) -> tuple[bool, str]:
    """(ok, text) for the NSE bhavcopy step line. Not ok when the bhavcopy could not be
    used (not published yet, download failed): ``nse_status`` says why."""
    missing = [t.removesuffix(".NS") for t in summary["missing"]]
    names = ", ".join(missing[:show]) + (f", +{len(missing) - show}" if len(missing) > show else "")
    still = f"{len(missing):,} still missing ({names})" if missing else ""
    bse_now = summary.get("bse_filled_now", 0)
    bse_status = summary.get("bse_status")
    if summary.get("nse_status"):
        return False, "; ".join(x for x in (summary["nse_status"], bse_status, still) if x)
    now = summary.get("nse_filled_now", len(summary["filled_nse"]))
    earlier = len(summary["filled_nse"]) - now
    if not now and not missing:
        text = "not needed (every stock has the bar)" + (
            f"; {earlier:,} keep the bar from an earlier fill" if earlier else "")
    else:
        text = (f"{now:,} filled" + (f" ({bse_now:,} from the BSE bhavcopy)" if bse_now else "")
                + (f" ({earlier:,} kept from an earlier fill)" if earlier else "") + (f", {still}" if still else ""))
    return True, text + (f"; {bse_status}" if bse_status else "")


def _stored_rows(store: DailyStore, symbol: str) -> int:
    """Stored row count (reads the index only); 0 if there is no file."""
    path = store.path(symbol)
    if not path.exists():
        return 0
    return len(pd.read_parquet(path, columns=[]))


def _splice_frames(store: DailyStore, short: list[str], sources: dict[str, str] | None = None
                   ) -> tuple[dict[str, pd.DataFrame], dict[str, int], dict[str, str], list[str]]:
    """BSE (.BO) bars spliced in front of each symbol's stored NSE bars (data/bse.splice_bse),
    or, for a symbol in ``sources``, the bars of that ticker (a .BO: the BSE rule; another:
    a former listing, data/bse.splice_former). Returns (frames, counts, notes, refused lines)."""
    frames: dict[str, pd.DataFrame] = {}
    counts = {"spliced": 0, "rejected": 0, "nothing_earlier": 0}
    notes: dict[str, str] = {}
    rejected: list[str] = []
    for symbol in short:
        source = (sources or {}).get(symbol) or bse_ticker(symbol)
        try:
            nse = store.load(symbol)
            if nse.attrs.get("price_break"):        # BSE bars from before a break are another series
                notes[symbol] = f"not spliced: price break on {nse.attrs['price_break']}"
                counts["nothing_earlier"] += 1
                continue
            bse = store.load(source) if store.path(source).exists() else None
        except Exception as exc:
            notes[symbol] = f"not spliced: {exc}"
            counts["rejected"] += 1
            continue
        spliced, message = (splice_bse(nse, bse) if source.upper().endswith(".BO")
                            else splice_former(nse, bse))
        if spliced is not None:
            frames[symbol] = spliced
            counts["spliced"] += 1
            notes[symbol] = message
        elif "difference" in message or "overlapping" in message:
            counts["rejected"] += 1
            notes[symbol] = f"not spliced: {message}"
            rejected.append(f"  {symbol:<12}  {message}")
            LOGGER.info("BSE splice refused for %s: %s", symbol, message)
        else:
            counts["nothing_earlier"] += 1
            notes[symbol] = message
    return frames, counts, notes, rejected


def _bse_backfill(store: DailyStore, symbols: list[str], settings: Settings, report: Reporter,
                  update: bool) -> tuple[dict[str, pd.DataFrame], dict[str, int], dict[str, str]]:
    """For stocks with fewer than min_bars NSE rows: download their .BO history
    (unless offline) and splice it in front. Returns (frames, counts, notes)."""
    short = [s for s in symbols if 0 < _stored_rows(store, s) < settings.min_bars]
    if update and short:
        report.note(f"      BSE backfill: {len(short):,} stocks have fewer than {settings.min_bars} NSE bars")
        with report.bar(len(short), "BSE .BO") as bar:
            store.update([bse_ticker(s) for s in short], progress=bar)
    frames, counts, notes, rejected = _splice_frames(store, short)
    if short:
        report.note(f"      BSE backfill: {counts['spliced']:,} spliced, {counts['rejected']:,} refused, "
                    f"{counts['nothing_earlier']:,} with no earlier BSE bars")
        for line in rejected[:20]:
            report.note(line)
        if len(rejected) > 20:
            report.note(f"  +{len(rejected) - 20:,} more refused (see --show-skipped)")
    return frames, counts, notes


def _rank(rows: pd.DataFrame, trades: pd.DataFrame) -> pd.DataFrame:
    """Attach stock and universe statistics per setup, score and sort."""
    if rows.empty:
        return pd.DataFrame(columns=[c for c in CANDIDATE_COLUMNS if c != "disabled"])
    closed = trades[trades["exit_reason"] != "open"] if not trades.empty else trades
    universe = summarize(closed) if not closed.empty else pd.DataFrame()
    if not closed.empty:
        per_stock = closed.groupby(["symbol", "setup"])["r"].agg(
            stock_trades="size", stock_win_rate=lambda r: (r > 0).mean(), stock_avg_r="mean",
        )
    else:
        per_stock = pd.DataFrame(columns=["stock_trades", "stock_win_rate", "stock_avg_r"], dtype=float,
                                 index=pd.MultiIndex.from_arrays([[], []], names=["symbol", "setup"]))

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
    return out.reindex(columns=[c for c in CANDIDATE_COLUMNS if c != "disabled"]).reset_index(drop=True)
