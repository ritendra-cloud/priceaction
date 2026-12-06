"""Al Brooks setups on daily bars.

Every setup function takes a frame from ``bars.prepare`` and returns a list of
Signal. A signal on bar i is a stop order: long entry = bar high + tick, stop =
bar low - tick (short: mirror), valid for ``expiry`` bars. Only bars from
START_BAR onward are considered, and only bars 0..i are used for bar i.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Callable, Iterable

import numpy as np
import pandas as pd

from pa_scanner.engine.bars import find_swings, prepare

START_BAR = 30
DEFAULT_TICK = 0.05
EMA_PULLBACK_ATR = 0.5        # h2/l2: signal bar within 0.5 ATR of the EMA
WEDGE_MAX_AGE = 60            # first wedge pivot at most 60 bars back
WEDGE_MIN_SPACING = 3         # bars between pushes
DB_MIN_AGE, DB_MAX_AGE = 3, 20
DB_TOLERANCE_ATR = 0.25
BREAKOUT_LOOKBACK = 20
MA_GAP_MIN_BARS = 20
MA_GAP_EXPIRY = 3


@dataclass(frozen=True)
class Signal:
    bar: int                  # position in the frame
    date: pd.Timestamp
    setup: str
    direction: int            # +1 long, -1 short
    entry: float              # stop-order price
    stop: float               # protective stop
    expiry: int = 1           # bars the entry order stays working


class _Arrays:
    """numpy views of a prepared frame (fast access inside loops)."""

    def __init__(self, f: pd.DataFrame, tick: float) -> None:
        self.f = f
        self.tick = tick
        self.n = len(f)
        self.dates = f.index
        for name in (
            "open", "high", "low", "close", "ema", "atr", "swing_low", "swing_high",
        ):
            setattr(self, name, f[name].to_numpy(dtype=float))
        for name in (
            "bull_trend", "bear_trend", "good_bull_signal", "good_bear_signal",
            "bull_reversal", "bear_reversal", "bull_spike", "bear_spike",
        ):
            setattr(self, name, f[name].to_numpy(dtype=bool))
        for name in (
            "next_h", "next_l", "always_in", "bars_above_ema", "bars_below_ema",
            "swing_low_bar", "swing_high_bar",
        ):
            setattr(self, name, f[name].to_numpy(dtype=int))

    def signal(self, i: int, setup: str, direction: int, expiry: int = 1) -> Signal:
        if direction > 0:
            entry, stop = self.high[i] + self.tick, self.low[i] - self.tick
        else:
            entry, stop = self.low[i] - self.tick, self.high[i] + self.tick
        return Signal(int(i), self.dates[i], setup, direction, float(entry), float(stop), expiry)

    def from_mask(self, mask: np.ndarray, setup: str, direction: int, expiry: int = 1) -> list[Signal]:
        mask = np.asarray(mask, dtype=bool).copy()
        mask[: min(START_BAR, self.n)] = False
        return [self.signal(i, setup, direction, expiry) for i in np.flatnonzero(mask)]


def _prev(x: np.ndarray, fill) -> np.ndarray:
    """x shifted one bar later (value of the previous bar)."""
    return np.concatenate([[fill], x[:-1]]) if len(x) else x


# ---- 1. H2 / L2 pullbacks in a trend --------------------------------------------

def h2_bull(a: _Arrays) -> list[Signal]:
    with np.errstate(invalid="ignore"):
        near_ema = a.low <= a.ema + EMA_PULLBACK_ATR * a.atr
    return a.from_mask(a.bull_trend & (a.next_h == 2) & a.good_bull_signal & near_ema, "h2_bull", +1)


def l2_bear(a: _Arrays) -> list[Signal]:
    with np.errstate(invalid="ignore"):
        near_ema = a.high >= a.ema - EMA_PULLBACK_ATR * a.atr
    return a.from_mask(a.bear_trend & (a.next_l == 2) & a.good_bear_signal & near_ema, "l2_bear", -1)


# ---- 2. H1 / L1 after a strong spike --------------------------------------------

def h1_strong(a: _Arrays) -> list[Signal]:
    mask = (a.always_in == 1) & _prev(a.bull_spike, False) & (a.next_h == 1) & a.good_bull_signal
    return a.from_mask(mask, "h1_strong", +1)


def l1_strong(a: _Arrays) -> list[Signal]:
    mask = (a.always_in == -1) & _prev(a.bear_spike, False) & (a.next_l == 1) & a.good_bear_signal
    return a.from_mask(mask, "l1_strong", -1)


# ---- 3. Wedges (three pushes) ---------------------------------------------------

def _wedge(a: _Arrays, setup: str, direction: int) -> list[Signal]:
    """Bottom: two confirmed, falling swing lows then a third lower low on a bull reversal bar."""
    highs, lows = find_swings(a.high, a.low)
    if direction > 0:
        swings, extreme, reversal = lows, a.low, a.bull_reversal
        beyond = lambda new, old: new < old          # noqa: E731  lower low
    else:
        swings, extreme, reversal = highs, a.high, a.bear_reversal
        beyond = lambda new, old: new > old          # noqa: E731  higher high
    signals = []
    for i in range(START_BAR, a.n):
        if not reversal[i]:
            continue
        k = int(np.searchsorted(swings.confirmed_at, i, side="right"))   # pivots known by bar i
        if k < 2:
            continue
        p1_bar, p2_bar = int(swings.pivot_bar[k - 2]), int(swings.pivot_bar[k - 1])
        p1, p2 = swings.price[k - 2], swings.price[k - 1]
        if i - p1_bar > WEDGE_MAX_AGE or not beyond(p2, p1):
            continue
        if p2_bar - p1_bar < WEDGE_MIN_SPACING or i - p2_bar < WEDGE_MIN_SPACING:
            continue
        if not beyond(extreme[i], p2):
            continue
        between = extreme[p2_bar + 1:i]
        if len(between) and (beyond(between.min(), extreme[i]) if direction > 0
                             else beyond(between.max(), extreme[i])):
            continue                                  # not the extreme since the second pivot
        signals.append(a.signal(i, setup, direction))
    return signals


def wedge_bottom(a: _Arrays) -> list[Signal]:
    return _wedge(a, "wedge_bottom", +1)


def wedge_top(a: _Arrays) -> list[Signal]:
    return _wedge(a, "wedge_top", -1)


# ---- 4. Double bottom bull flag / double top bear flag ----------------------------

def db_bull_flag(a: _Arrays) -> list[Signal]:
    signals = []
    for i in range(START_BAR, a.n):
        s = a.swing_low_bar[i]
        if not (a.bull_trend[i] and a.good_bull_signal[i]) or s < 0:
            continue
        if not DB_MIN_AGE <= i - s <= DB_MAX_AGE:
            continue
        level, tol = a.swing_low[i], DB_TOLERANCE_ATR * a.atr[i]
        if not abs(a.low[i] - level) <= tol:
            continue
        if s + 1 < i and a.low[s + 1:i].min() < level - tol:
            continue
        signals.append(a.signal(i, "db_bull_flag", +1))
    return signals


def dt_bear_flag(a: _Arrays) -> list[Signal]:
    signals = []
    for i in range(START_BAR, a.n):
        s = a.swing_high_bar[i]
        if not (a.bear_trend[i] and a.good_bear_signal[i]) or s < 0:
            continue
        if not DB_MIN_AGE <= i - s <= DB_MAX_AGE:
            continue
        level, tol = a.swing_high[i], DB_TOLERANCE_ATR * a.atr[i]
        if not abs(a.high[i] - level) <= tol:
            continue
        if s + 1 < i and a.high[s + 1:i].max() > level + tol:
            continue
        signals.append(a.signal(i, "dt_bear_flag", -1))
    return signals


# ---- 5. Failed breakouts ---------------------------------------------------------

def _prior_extremes(a: _Arrays) -> tuple[np.ndarray, np.ndarray]:
    hh = pd.Series(a.high).shift(1).rolling(BREAKOUT_LOOKBACK, min_periods=BREAKOUT_LOOKBACK).max().to_numpy()
    ll = pd.Series(a.low).shift(1).rolling(BREAKOUT_LOOKBACK, min_periods=BREAKOUT_LOOKBACK).min().to_numpy()
    return hh, ll


def failed_bo_short(a: _Arrays) -> list[Signal]:
    hh, _ = _prior_extremes(a)
    with np.errstate(invalid="ignore"):
        mask = (a.high > hh) & (a.close < hh) & a.bear_reversal & (a.always_in != 1)
    return a.from_mask(mask, "failed_bo_short", -1)


def failed_bo_long(a: _Arrays) -> list[Signal]:
    _, ll = _prior_extremes(a)
    with np.errstate(invalid="ignore"):
        mask = (a.low < ll) & (a.close > ll) & a.bull_reversal & (a.always_in != -1)
    return a.from_mask(mask, "failed_bo_long", +1)


# ---- 6. First touch of the EMA after a 20-bar gap ---------------------------------

def ma_gap_bull(a: _Arrays) -> list[Signal]:
    mask = (_prev(a.bars_above_ema, 0) >= MA_GAP_MIN_BARS) & (a.low <= a.ema)
    return a.from_mask(mask, "ma_gap_bull", +1, expiry=MA_GAP_EXPIRY)


def ma_gap_bear(a: _Arrays) -> list[Signal]:
    mask = (_prev(a.bars_below_ema, 0) >= MA_GAP_MIN_BARS) & (a.high >= a.ema)
    return a.from_mask(mask, "ma_gap_bear", -1, expiry=MA_GAP_EXPIRY)


SETUPS: dict[str, Callable[[_Arrays], list[Signal]]] = {
    "h2_bull": h2_bull, "l2_bear": l2_bear,
    "h1_strong": h1_strong, "l1_strong": l1_strong,
    "wedge_bottom": wedge_bottom, "wedge_top": wedge_top,
    "db_bull_flag": db_bull_flag, "dt_bear_flag": dt_bear_flag,
    "failed_bo_long": failed_bo_long, "failed_bo_short": failed_bo_short,
    "ma_gap_bull": ma_gap_bull, "ma_gap_bear": ma_gap_bear,
}

SETUP_NAMES: dict[str, str] = {
    "h2_bull": "High 2 buy", "l2_bear": "Low 2 sell",
    "h1_strong": "High 1 buy (strong)", "l1_strong": "Low 1 sell (strong)",
    "wedge_bottom": "Wedge bottom", "wedge_top": "Wedge top",
    "db_bull_flag": "Double bottom flag", "dt_bear_flag": "Double top flag",
    "failed_bo_long": "Failed breakdown buy", "failed_bo_short": "Failed breakout sell",
    "ma_gap_bull": "MA gap buy", "ma_gap_bear": "MA gap sell",
    "smc_ob_long": "SMC OB buy", "smc_ob_short": "SMC OB sell",     # pa_scanner/ratings.py
    "band_cloud_pullback_long": "Band + cloud breakout, pullback buy",       # engine/band_cloud.py
    "band_cloud_pullback_short": "Band + cloud breakdown, pullback sell",
}

SIGNAL_COLUMNS = ["bar", "date", "setup", "direction", "entry", "stop", "expiry"]


def find_signals(
    df: pd.DataFrame,
    tick: float = DEFAULT_TICK,
    disabled: Iterable[str] = (),
    prepared: bool = False,
) -> pd.DataFrame:
    """All enabled setups on one symbol's OHLC contract frame, sorted by bar.

    Pass ``prepared=True`` if ``df`` already went through ``bars.prepare``.
    """
    unknown = set(disabled) - set(SETUPS)
    if unknown:
        raise ValueError(f"Unknown setups in disabled: {sorted(unknown)}")
    frame = df if prepared else prepare(df)
    arrays = _Arrays(frame, tick)
    signals = [s for name, fn in SETUPS.items() if name not in set(disabled) for s in fn(arrays)]
    if not signals:
        return pd.DataFrame(columns=SIGNAL_COLUMNS)
    out = pd.DataFrame([asdict(s) for s in signals], columns=SIGNAL_COLUMNS)
    return out.sort_values(["bar", "setup"], kind="stable").reset_index(drop=True)
