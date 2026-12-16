"""Early accumulation footprints: flag stocks while they are being accumulated, before
the breakout, from volume and price footprints. CAUSAL: every value on bar t uses
bars 0..t only (a pivot of length 3 is known 3 bars after it; an event that needs
later bars to qualify is known only from the bar that completes it).

Thresholds: config.toml [footprints] (pa_scanner.config.FOOTPRINT_DEFAULTS), named
below in brackets. Each footprint is a boolean column plus its number.

BASE (needed for pattern A)
  base            the LONGEST window of the last [15]-[60] bars whose high-low range is
                  <= [6] x ATR(14) taken at the window's first bar, that follows a move
                  (price rose or fell >= [15%] into it within the [60] bars before) and
                  is not a straight trend (|net close change| / summed |close changes|
                  inside it <= [0.35]). base_high, base_low, base_length.
  range_contraction  ATR(10) / ATR(50) < [0.75] AND the last [3] pullbacks in the base
                  (swing high to the next swing low, pivots of length [3]) each shallower.
  volume_dryup    in a base, 10-day average volume < [0.7] x 50-day average.
  higher_lows     the last [3] swing lows (pivot [3]) rise, all within [60] bars.
ACCUMULATION
  updown_volume   over [20] bars volume on up closes / volume on down closes >= [1.4]
                  while the 20-bar close change is within +-[5%].
  obv_divergence  OBV at its [50]-day high while the close is below its 50-day high.
  cmf_positive    Chaikin Money Flow([20]) > [0.10].
  absorption      in the last [15] bars, a bar with volume >= [2.5] x the 50-day average
                  (of the 50 bars before it), its low within [1] ATR of the 20-day low,
                  closing in its upper half - or, if not, no close in the next [3] bars
                  below its low (known only then).
  spring          coming from above (previous close above the level), a low below the
                  base low (base of the bar before) or the latest SMC equal lows (formed
                  within the last 60 bars), with a close back above that level on the same bar or
                  within [2] bars; true for [10] bars after the reclaim. Also true
                  whenever SMC's liquidity_sweep_low is (engine/smc.py: the SMC swing
                  low, swing size 50, or equal lows swept and reclaimed within 5 bars):
                  that is the "last swing low". (A pivot-3 swing low was tried first and
                  dropped: dips below such minor lows made spring true on ~50% of bars.)
  pocket_pivot    an up close whose volume beats the highest down-close volume of the
                  previous [10] bars, closing in its upper half.
  rs_leading      close / ^NSEI close at its [50]-day high while the close is not.
TURN SIGNALS (existing engines)
  band_turn       EMA band (engine/ema_band.py, 20-60): up_count was <= [1] on one of the
                  previous [10] bars, is >= [3] now, close above the band.
  choch_up        the latest internal SMC event is CHOCH_UP, at most [10] bars old.
  in_discount_ob  SMC zone position <= 0.5 (discount / lower half) and the close inside or
                  within [0.5] ATR of a fresh (0-1 touches) bullish OB (LuxAlgo swing /
                  internal or wugamlo, as in pa_scanner.zones).
  tight_near_high last [5] bars' range <= [1.5] x ATR(14), close within [3%] of the
                  [20]-day high.
ACCUM score = footprints true (the 14 above, not base), capped at [10].

PATTERNS
  A "Base accumulation": base + >= [3] of {range_contraction, volume_dryup, higher_lows,
    updown_volume, obv_divergence, cmf_positive, spring, rs_leading}. Pivot: base_high.
  B "Pullback reclaim": the highest high H of the last [40] bars came before today; the
    pullback from it reached >= [10%]; on the [60] bars before H the close was above the
    band top on >= [30]; at the pullback low the close was in the discount half or at a
    bullish OB (inside or within 0.5 ATR); now absorption or spring, and choch_up or
    band_turn. Pivot: the last swing high after H (H itself if none).
  If both hold, A's levels are used ("A+B").

STAGES (one per bar; a pattern stays ACTIVE for [5] bars after the last bar it held)
  BROKE OUT  a close above the active pattern's pivot (as of the bar before) on
             >= [1.5] x 50-day volume; shown for [5] bars after it. Late, no order.
  TRIGGER    an active pattern and today a pocket pivot, a band turn (first bar of
             band_turn) or an internal CHoCH up, with the close in the upper half.
  WATCH      the pattern holds today and the close is not above the pivot.
LEVELS (WATCH and TRIGGER)
  entry  1 tick above the pivot (WATCH: an alert, not an order) or today's high (TRIGGER)
  stop   1 tick below the most recent of: the latest swing low that is higher than the
         one before it, and the latest spring low (the low of the shakeout bar); within
         60 bars, below the entry and not undercut by any later bar (a broken low left
         the stop above the close: KIRLOSENG close 1,678, stop 1,690). Outside the rules ("skip", rule_ok False: shown in
         `pa` with a flag, never traded in research) if none, or > [8%] below the entry.
         With none, the stop shown is 1 tick below the lowest low of the last 20 bars
         (stop_basis "20d low").
  T1 = 1R, T2 = 2R, T3 = measured move if beyond T2 (A: base_high + base height;
  B: H), else 3R.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from pa_scanner.config import FOOTPRINT_DEFAULTS
from pa_scanner.engine.bars import _pivots
from pa_scanner.engine.ema_band import ema_band
from pa_scanner.engine.smc import pine_atr

FOOTPRINTS = ("range_contraction", "volume_dryup", "higher_lows", "updown_volume", "obv_divergence",
              "cmf_positive", "absorption", "spring", "pocket_pivot", "rs_leading", "band_turn", "choch_up",
              "in_discount_ob", "tight_near_high")
A_FOOTPRINTS = ("range_contraction", "volume_dryup", "higher_lows", "updown_volume", "obv_divergence",
                "cmf_positive", "spring", "rs_leading")
PATTERN_NAMES = {"A": "Base accumulation", "B": "Pullback reclaim", "A+B": "Base accumulation"}
STAGES = ("WATCH", "TRIGGER", "BROKE OUT")
STOP_LOOKBACK = 60
FALLBACK_LOW_BARS = 20         # display stop when there is no swing low: the 20-day low
OB_SOURCES = ("swing_bull_ob_", "internal_bull_ob_", "w_bull_ob_")


def config(overrides: dict | None = None) -> dict:
    out = dict(FOOTPRINT_DEFAULTS)
    out.update(overrides or {})
    return out


# ---- small causal helpers ---------------------------------------------------------------

def _roll(x: np.ndarray, n: int, how: str) -> np.ndarray:
    return getattr(pd.Series(x, dtype=float).rolling(n, min_periods=n), how)().to_numpy()


def _shift(x: np.ndarray, k: int = 1, fill=np.nan) -> np.ndarray:
    out = np.empty_like(x, dtype=float if not isinstance(fill, bool) else bool)
    out[:k] = fill
    out[k:] = x[:-k] if k else x
    return out


def _away(price: float, direction: int, tick: float) -> float:
    steps = price / tick
    steps = math.ceil(steps - 1e-6) if direction > 0 else math.floor(steps + 1e-6)
    return round(steps * tick, 2)


def _arr(F: dict, key: str, n: int, default=np.nan) -> np.ndarray:
    v = F.get(key) if F is not None else None
    if v is None:
        return np.full(n, default)
    return np.asarray(v)


class _Swings:
    """Pivots of length k: bar, confirmation bar (bar + k) and price, oldest first."""

    def __init__(self, x: np.ndarray, k: int, low: bool):
        s = _pivots(-x if low else x, k)
        self.bar, self.conf = s.pivot_bar, s.confirmed_at
        self.price = -s.price if low else s.price

    def known(self, t: int) -> int:
        """Number of pivots confirmed at or before bar t (they are the first ones)."""
        return int(np.searchsorted(self.conf, t, side="right"))


# ---- footprints ---------------------------------------------------------------------------

def _base(h, l, c, atr14, cfg) -> dict:
    n = len(c)
    best = np.zeros(n, dtype=int)
    for L in range(int(cfg["base_max_bars"]), int(cfg["base_min_bars"]) - 1, -1):
        if L > n:
            continue
        rng = _roll(h, L, "max") - _roll(l, L, "min")
        start_atr = np.full(n, np.nan)
        start_atr[L - 1:] = atr14[:n - L + 1]
        with np.errstate(invalid="ignore"):
            ok = rng <= cfg["base_atr_mult"] * start_atr
        best = np.where((best == 0) & ok, L, best)
    out = dict(base=np.zeros(n, bool), base_length=np.zeros(n, int), base_start=np.full(n, -1),
               base_high=np.full(n, np.nan), base_low=np.full(n, np.nan))
    path = np.concatenate([[0.0], np.cumsum(np.abs(np.diff(c)))])
    lookback, move = int(cfg["base_prior_lookback"]), float(cfg["base_prior_move"])
    for t in np.flatnonzero(best):
        s = t - best[t] + 1
        lo = max(0, s - lookback)
        if s - lo < 20:                                   # too little history before the base
            continue
        peak, trough = h[lo:s].max(), l[lo:s].min()
        if not ((peak - c[s]) / peak >= move or (c[s] - trough) / trough >= move):
            continue
        travelled = path[t] - path[s]
        if travelled > 0 and abs(c[t] - c[s]) / travelled > cfg["base_max_efficiency"]:
            continue
        out["base"][t], out["base_length"][t], out["base_start"][t] = True, best[t], s
        out["base_high"][t], out["base_low"][t] = h[s:t + 1].max(), l[s:t + 1].min()
    return out


def compute(p: pd.DataFrame, F: dict | None = None, index_close: pd.Series | None = None,
            cfg: dict | None = None, tick: float = 0.05) -> pd.DataFrame:
    """Every footprint, pattern, stage and level per bar of ``p`` (OHLCV, lower case).

    ``F``: feature arrays of pa_scanner.ratings.stock_features (SMC + order blocks),
    computed here if missing. ``index_close``: ^NSEI closes by date (rs_leading is False
    without it). ``cfg``: thresholds (config.load_footprints), defaults if None."""
    cfg = config(cfg)
    if F is None:
        from pa_scanner.ratings import stock_features
        F = stock_features(p)[0]
    o, h, l, c, v = (p[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close", "volume"))
    n = len(c)
    k = int(cfg["pivot_bars"])
    rng = h - l
    close_pos = np.where(rng > 0, (c - l) / np.where(rng > 0, rng, 1), 0.5)
    prev_c = _shift(c)
    atr14, atr10, atr50 = (pine_atr(h, l, c, L) for L in (14, 10, 50))
    vol50_prior = _shift(_roll(v, 50, "mean"))
    with np.errstate(invalid="ignore", divide="ignore"):
        volx = v / vol50_prior
    highs, lows = _Swings(h, k, low=False), _Swings(l, k, low=True)
    out: dict[str, np.ndarray] = {"close_pos": close_pos, "volx": volx}

    # ---- base and its footprints ----
    b = _base(h, l, c, atr14, cfg)
    out.update(b)
    base, start = b["base"], b["base_start"]
    with np.errstate(invalid="ignore", divide="ignore"):
        out["atr_ratio"] = atr10 / atr50
        out["dryup_ratio"] = _roll(v, 10, "mean") / _roll(v, 50, "mean")
    out["volume_dryup"] = base & (out["dryup_ratio"] < cfg["dryup_ratio"])

    # pullbacks: each swing high with the first swing low after it, known when both are
    pairs = []
    for j in range(len(highs.bar)):
        after = np.flatnonzero(lows.bar > highs.bar[j])
        if len(after):
            q = after[0]
            pairs.append((highs.bar[j], max(highs.conf[j], lows.conf[q]),
                          (highs.price[j] - lows.price[q]) / highs.price[j]))
    pb_bar = np.array([x[0] for x in pairs], dtype=int)
    pb_known = np.array([x[1] for x in pairs], dtype=int)
    pb_depth = np.array([x[2] for x in pairs], dtype=float)
    need = int(cfg["vcp_pullbacks"])
    vcp = np.zeros(n, bool)
    last_depths = [None] * n
    for t in np.flatnonzero(base):
        sel = (pb_bar >= start[t]) & (pb_known <= t)
        d = pb_depth[sel][-need:]
        if len(d) >= need and np.all(np.diff(d) < 0):
            vcp[t] = True
            last_depths[t] = d
    with np.errstate(invalid="ignore"):
        out["range_contraction"] = base & vcp & (out["atr_ratio"] < cfg["contraction_ratio"])

    hl = np.zeros(n, bool)
    want, window = int(cfg["higher_lows"]), int(cfg["higher_lows_window"])
    for t in range(n):
        m = lows.known(t)
        if m >= want:
            bars, prices = lows.bar[m - want:m], lows.price[m - want:m]
            hl[t] = bars[0] >= t - window and bool(np.all(np.diff(prices) > 0))
    out["higher_lows"] = hl

    # ---- accumulation ----
    up, down = c > prev_c, c < prev_c
    nb = int(cfg["updown_bars"])
    up_v, down_v = _roll(np.where(up, v, 0.0), nb, "sum"), _roll(np.where(down, v, 0.0), nb, "sum")
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = np.where(down_v > 0, up_v / np.where(down_v > 0, down_v, 1), np.where(up_v > 0, np.inf, np.nan))
        move = c / _shift(c, nb) - 1
        out["updown_ratio"], out["updown_move"] = ratio, move
        out["updown_volume"] = (ratio >= cfg["updown_ratio"]) & (np.abs(move) <= cfg["updown_max_move"])

    ob_n = int(cfg["obv_bars"])
    obv = np.cumsum(np.where(up, v, np.where(down, -v, 0.0)))
    with np.errstate(invalid="ignore"):
        c_high = _roll(c, ob_n, "max")
        out["obv"] = obv
        out["obv_divergence"] = (obv >= _roll(obv, ob_n, "max")) & (c < c_high)
        out["below_high_pct"] = (c / c_high - 1) * 100

    mfm = np.where(rng > 0, ((c - l) - (h - c)) / np.where(rng > 0, rng, 1), 0.0)
    cn = int(cfg["cmf_bars"])
    with np.errstate(invalid="ignore", divide="ignore"):
        out["cmf"] = _roll(mfm * v, cn, "sum") / _roll(v, cn, "sum")
        out["cmf_positive"] = out["cmf"] > cfg["cmf_min"]

    # absorption events: (bar j, bar it is known)
    low20 = _roll(l, 20, "min")
    with np.errstate(invalid="ignore"):
        big = (volx >= cfg["absorption_volume"]) & (l <= low20 + cfg["absorption_near_low_atr"] * atr14)
    hold = int(cfg["absorption_hold_bars"])
    window = int(cfg["absorption_bars"])
    absorption = np.zeros(n, bool)
    abs_bar = np.full(n, -1)
    for j in np.flatnonzero(big):
        if close_pos[j] >= 0.5:
            known = j
        elif j + hold < n and np.all(c[j + 1:j + hold + 1] >= l[j]):
            known = j + hold
        else:
            continue
        last = j + window - 1
        if known <= last:
            absorption[known:last + 1] = True
            abs_bar[known:last + 1] = j                   # later events overwrite: the latest wins
    out["absorption"], out["absorption_bar"] = absorption, abs_bar

    # springs: (shakeout bar j, reclaim bar r, level, kind)
    eql = _arr(F, "eql", n).astype(float)
    eql_age = _arr(F, "bars_since_eql", n).astype(float)
    with np.errstate(invalid="ignore"):
        eql = np.where(eql_age <= STOP_LOOKBACK, eql, np.nan)     # only a recent equal-lows level
    reclaim = int(cfg["spring_reclaim_bars"])
    recent = int(cfg["spring_recent"])
    spring = np.zeros(n, bool)
    spring_bar = np.full(n, -1)
    spring_level = np.full(n, np.nan)
    spring_kind = np.array([""] * n, dtype=object)
    for j in range(1, n):
        levels = []
        if base[j - 1]:
            levels.append((b["base_low"][j - 1], "base low"))
        if not np.isnan(eql[j - 1]):
            levels.append((eql[j - 1], "equal lows"))
        best = None
        for level, kind in levels:
            if not (l[j] < level < c[j - 1]):              # came from above, then broke below
                continue
            for r in range(j, min(j + reclaim, n - 1) + 1):
                if c[r] > level:
                    if best is None or r < best[0] or (r == best[0] and level > best[1]):
                        best = (r, level, kind)
                    break
        if best is None:
            continue
        r, level, kind = best
        spring[r:r + recent] = True
        spring_bar[r:r + recent] = j
        spring_level[r:r + recent] = level
        spring_kind[r:r + recent] = kind
    sweep = _arr(F, "liquidity_sweep_low", n, False).astype(bool)
    for t in np.flatnonzero(sweep & ~spring):             # SMC's sweep (EQL / swing low, 5 bars)
        lo = max(0, t - 4)
        j = lo + int(np.argmin(l[lo:t + 1]))
        spring_bar[t], spring_kind[t] = j, "SMC liquidity sweep"
        spring_level[t] = np.nan
    out["spring"] = spring | sweep
    out["spring_bar"], out["spring_level"], out["spring_kind"] = spring_bar, spring_level, spring_kind

    pn = int(cfg["pocket_bars"])
    max_down = _shift(_roll(np.where(down, v, 0.0), pn, "max"))
    with np.errstate(invalid="ignore"):
        out["pocket_pivot"] = up & (v > max_down) & (close_pos >= 0.5)

    rn = int(cfg["rs_bars"])
    if index_close is not None and len(index_close):
        idx = pd.Series(index_close, dtype=float).reindex(p.index, method="ffill").to_numpy()
        with np.errstate(invalid="ignore", divide="ignore"):
            rs = c / idx
            out["rs"] = rs
            out["rs_leading"] = (rs >= _roll(rs, rn, "max")) & (c < _roll(c, rn, "max"))
    else:
        out["rs"] = np.full(n, np.nan)
        out["rs_leading"] = np.zeros(n, bool)

    # ---- turn signals ----
    band = ema_band(p["close"])
    uc, top = band["up_count"].to_numpy(int), band["band_top"].to_numpy(float)
    tb = int(cfg["turn_bars"])
    was_low = _shift(_roll(uc.astype(float), tb, "min")) <= cfg["band_from"]
    out["up_count"], out["band_top"] = uc, top
    out["band_turn"] = was_low & (uc >= cfg["band_to"]) & (c > top)
    out["band_turn_today"] = out["band_turn"] & ~_shift(out["band_turn"], 1, False)

    last_int = _arr(F, "last_internal_event", n, "").astype(str)
    since = _arr(F, "bars_since_internal_event", n).astype(float)
    with np.errstate(invalid="ignore"):
        out["choch_up"] = (last_int == "CHOCH_UP") & (since <= cfg["choch_bars"])
    out["choch_today"] = _arr(F, "internal_event", n, "").astype(str) == "CHOCH_UP"

    zone_pos = _arr(F, "zone_pos", n).astype(float)
    near_fresh, near_any = np.zeros(n, bool), np.zeros(n, bool)
    for pre in OB_SOURCES:
        inside = _arr(F, pre + "inside_now", n, False).astype(bool)
        dist = _arr(F, pre + "distance_atr", n).astype(float)
        touches = _arr(F, pre + "touches", n).astype(float)
        with np.errstate(invalid="ignore"):
            near = inside | (dist <= cfg["ob_near_atr"])
            near_any |= near
            near_fresh |= near & (touches <= 1)
    with np.errstate(invalid="ignore"):
        out["in_discount_ob"] = (zone_pos <= 0.5) & near_fresh
    out["zone_pos"], out["bull_ob_near"] = zone_pos, near_any

    tn, hn = int(cfg["tight_bars"]), int(cfg["tight_high_bars"])
    high20 = _roll(h, hn, "max")
    with np.errstate(invalid="ignore"):
        out["tight_near_high"] = ((_roll(h, tn, "max") - _roll(l, tn, "min")) <= cfg["tight_atr"] * atr14) \
            & (c >= (1 - cfg["tight_near_high"]) * high20)

    for name in FOOTPRINTS:
        out[name] = np.asarray(out[name], dtype=bool)
    out["accum"] = np.minimum(np.sum([out[f] for f in FOOTPRINTS], axis=0), int(cfg["score_cap"]))
    out["a_count"] = np.sum([out[f] for f in A_FOOTPRINTS], axis=0)
    out["pattern_a"] = base & (out["a_count"] >= cfg["a_min_footprints"])

    # ---- pattern B ----
    above = c > top
    cum_above = np.concatenate([[0], np.cumsum(above)])
    pattern_b = np.zeros(n, bool)
    b_high, b_pivot, b_low, b_depth = (np.full(n, np.nan) for _ in range(4))
    hb_n, tr_n, tr_min = int(cfg["b_high_lookback"]), int(cfg["b_trend_bars"]), int(cfg["b_trend_above"])
    turn_now = out["choch_up"] | out["band_turn"]
    shake_now = out["absorption"] | out["spring"]
    for t in np.flatnonzero(turn_now & shake_now):
        lo = max(0, t - hb_n + 1)
        seg = h[lo:t + 1]
        hb = lo + len(seg) - 1 - int(np.argmax(seg[::-1]))
        if hb >= t or hb < tr_n:
            continue
        mlow = hb + int(np.argmin(l[hb:t + 1]))
        depth = (h[hb] - l[mlow]) / h[hb]
        if depth < cfg["b_min_pullback"] or cum_above[hb] - cum_above[hb - tr_n] < tr_min:
            continue
        if not (zone_pos[mlow] <= 0.5 or near_any[mlow]):
            continue
        q = highs.known(t)
        after = [x for x in range(q) if hb < highs.bar[x] <= t]
        pattern_b[t] = True
        b_high[t], b_low[t], b_depth[t] = h[hb], l[mlow], depth
        b_pivot[t] = highs.price[after[-1]] if after else h[hb]
    out.update(pattern_b=pattern_b, b_high=b_high, b_pivot=b_pivot, b_low=b_low, b_depth=b_depth)

    frame = pd.DataFrame(out, index=p.index)
    _stages(frame, h, l, c, highs, lows, cfg, tick)
    frame.attrs["cfg"] = cfg                              # after _stages: attrs are deep-copied per column read
    return frame


# ---- stages and levels ------------------------------------------------------------------

def _intact(l: np.ndarray, bar: int, t: int, price: float) -> bool:
    """No bar after ``bar`` (up to t) traded below ``price``: the low still holds. A low that
    was undercut is no stop: the close can sit below it (the setup is already dead)."""
    return bar >= t or float(l[bar + 1:t + 1].min()) > price


def stop_for(fp: pd.DataFrame, lows: _Swings, l: np.ndarray, t: int, entry: float,
             tick: float) -> tuple[float, str] | None:
    """(stop, basis): 1 tick below the more recent of the latest higher swing low and the
    latest spring low (within 60 bars, below the entry, not undercut since), else None."""
    cands = []
    m = lows.known(t)
    for q in range(m - 1, 0, -1):
        if lows.bar[q] < t - STOP_LOOKBACK:
            break
        if (lows.price[q] > lows.price[q - 1] and lows.price[q] < entry
                and _intact(l, int(lows.bar[q]), t, float(lows.price[q]))):
            cands.append((int(lows.bar[q]), float(lows.price[q]), "higher low"))
            break
    j = int(fp["spring_bar"].iat[t])
    if j >= 0 and j >= t - STOP_LOOKBACK and l[j] < entry and _intact(l, j, t, float(l[j])):
        cands.append((j, float(l[j]), "spring low"))
    if not cands:
        return None
    bar, price, basis = max(cands, key=lambda x: x[0])
    return _away(price - tick, -1, tick), basis


def _stages(fp: pd.DataFrame, h, l, c, highs: _Swings, lows: _Swings, cfg: dict, tick: float) -> None:
    n = len(c)
    stage = np.array([""] * n, dtype=object)
    pattern = np.array([""] * n, dtype=object)
    skip = np.array([""] * n, dtype=object)
    stop_basis = np.array([""] * n, dtype=object)
    t3_basis = np.array([""] * n, dtype=object)
    cols = {k: np.full(n, np.nan) for k in ("pivot", "entry", "stop", "t1", "t2", "t3", "risk_pct",
                                             "measured_high", "measured_low")}
    broke_bar = np.full(n, -1)
    A, B = fp["pattern_a"].to_numpy(bool), fp["pattern_b"].to_numpy(bool)
    volx = fp["volx"].to_numpy(float)
    close_pos = fp["close_pos"].to_numpy(float)
    trig = fp["pocket_pivot"].to_numpy(bool) | fp["band_turn_today"].to_numpy(bool) \
        | fp["choch_today"].to_numpy(bool)
    memory = int(cfg["pattern_memory"])
    bvol, max_stop = float(cfg["breakout_volume"]), float(cfg["max_stop_pct"])
    last = None                    # the latest instance: dict(bar, pattern, pivot, ...)
    broke = None                   # (bar, instance) of the latest breakout

    def instance(t):
        if A[t]:
            return dict(bar=t, pattern="A+B" if B[t] else "A", pivot=fp["base_high"].iat[t],
                        mh=fp["base_high"].iat[t], ml=fp["base_low"].iat[t])
        return dict(bar=t, pattern="B", pivot=fp["b_pivot"].iat[t], mh=fp["b_high"].iat[t], ml=np.nan)

    for t in range(n):
        now = instance(t) if (A[t] or B[t]) else None
        prev = last if last is not None and t - last["bar"] <= memory else None
        if prev is not None and c[t] > prev["pivot"] and volx[t] >= bvol:
            broke = (t, prev)
        if now is not None:
            last = now
        active = now or prev
        if broke is not None and t - broke[0] < memory:
            stage[t], pattern[t] = "BROKE OUT", broke[1]["pattern"]
            cols["pivot"][t], broke_bar[t] = broke[1]["pivot"], broke[0]
            continue
        if active is not None and trig[t] and close_pos[t] >= 0.5:
            stage[t], entry = "TRIGGER", _away(h[t] + tick, 1, tick)
        elif now is not None and c[t] <= now["pivot"]:
            stage[t], entry = "WATCH", _away(now["pivot"] + tick, 1, tick)
        else:
            continue
        pattern[t] = active["pattern"]
        cols["pivot"][t] = active["pivot"]
        cols["measured_high"][t], cols["measured_low"][t] = active["mh"], active["ml"]
        cols["entry"][t] = entry
        found = stop_for(fp, lows, l, t, entry, tick)
        if found is None:
            skip[t] = "no higher low or spring low below the entry"
            low20 = float(l[max(0, t - FALLBACK_LOW_BARS + 1):t + 1].min())
            found = (_away(low20 - tick, -1, tick), "20d low")
        stop, basis = found
        risk = entry - stop
        cols["risk_pct"][t] = risk / entry * 100
        if risk <= 0 or cols["risk_pct"][t] > max_stop:
            skip[t] = skip[t] or f"stop {cols['risk_pct'][t]:.1f}% below the entry (max {max_stop:g}%)"
        cols["stop"][t], stop_basis[t] = stop, basis
        cols["t1"][t], cols["t2"][t] = entry + risk, entry + 2 * risk
        if active["pattern"] == "B":
            mm, basis3 = active["mh"], "prior swing high"
        else:
            mm, basis3 = active["mh"] + (active["mh"] - active["ml"]), "measured move"
        if mm > cols["t2"][t]:
            cols["t3"][t], t3_basis[t] = mm, basis3
        else:
            cols["t3"][t], t3_basis[t] = entry + 3 * risk, "3R"
        for key in ("t1", "t2", "t3"):
            cols[key][t] = round(round(cols[key][t] / tick) * tick, 2)
    fp["stage"], fp["pattern"], fp["skip"] = stage, pattern, skip
    fp["stop_basis"], fp["t3_basis"], fp["broke_bar"] = stop_basis, t3_basis, broke_bar
    for key, values in cols.items():
        fp[key] = values
    prev_stage = np.r_[[""], stage[:-1]]
    prev_pivot = np.r_[[np.nan], cols["pivot"][:-1]]
    # a WATCH is "new" on its first bar or when its pivot changed (the journal records those)
    fp["new_flag"] = (stage == "TRIGGER") | ((stage == "WATCH") & ((prev_stage != "WATCH")
                                                                   | (prev_pivot != cols["pivot"])))


# ---- one stock today -----------------------------------------------------------------------

def _num(x: float) -> str:
    from pa_scanner.terminal import fmt_inr
    return fmt_inr(x)


def footprint_list(fp: pd.DataFrame, t: int) -> list[str]:
    return [f for f in FOOTPRINTS if bool(fp[f].iat[t])]


def why_parts(fp: pd.DataFrame, p: pd.DataFrame, t: int) -> list[str]:
    """Plain-words reasons on bar t, most telling first."""
    r = fp.iloc[t]
    dates = p.index
    parts: list[str] = []
    if r["pattern"] in ("A", "A+B") and r["base"]:
        lead = f"quiet base for {int(r['base_length'])} days"
        if r["volume_dryup"]:
            lead += " with volume drying up"
        parts.append(lead)
    elif r["pattern"] == "B" and not np.isnan(r["b_depth"]):
        parts.append(f"pulled back {r['b_depth']:.0%} from {_num(r['b_high'])} after an uptrend")
    if r["spring"] and int(r["spring_bar"]) >= 0:
        j = int(r["spring_bar"])
        level = r["spring_level"]
        vx = fp["volx"].iat[j]
        where = f"below {_num(level)}" if not np.isnan(level) else "below the recent lows"
        parts.append(f"a shakeout {where} on {dates[j]:%d %b} was bought back"
                     + (f" on {vx:.1f}x volume" if not np.isnan(vx) and vx >= 1.2 else ""))
    if r["absorption"] and int(r["absorption_bar"]) >= 0:
        j = int(r["absorption_bar"])
        parts.append(f"heavy selling near the low on {dates[j]:%d %b} ({fp['volx'].iat[j]:.1f}x volume) "
                     "was absorbed")
    if r["updown_volume"]:
        ratio = r["updown_ratio"]
        parts.append("up-day volume is " + ("far above" if np.isinf(ratio) else f"{ratio:.1f}x")
                     + " down-day volume")
    if r["rs_leading"]:
        parts.append("RS line at a 50-day high")
    if r["obv_divergence"]:
        parts.append("OBV at a 50-day high while price is not")
    if r["range_contraction"]:
        parts.append(f"each pullback shallower than the last; ATR down to {r['atr_ratio']:.2f}x its 50-day level")
    if r["higher_lows"]:
        parts.append("three rising swing lows")
    if r["cmf_positive"]:
        parts.append(f"money flow positive (CMF {r['cmf']:+.2f})")
    if r["pocket_pivot"]:
        parts.append("pocket pivot today")
    if r["band_turn"]:
        parts.append("EMA band turned from purple to green")
    if r["choch_up"]:
        parts.append("short-term structure turned up (CHoCH)")
    if r["in_discount_ob"]:
        parts.append("in the lower half of its range at a fresh bullish order block")
    if r["tight_near_high"]:
        parts.append("tight range near the 20-day high")
    return parts


def latest(symbol: str, p: pd.DataFrame, F: dict | None = None, index_close: pd.Series | None = None,
           cfg: dict | None = None, tick: float = 0.05) -> dict | None:
    """The card row of ``symbol`` on its last bar, or None without a stage."""
    cfg = config(cfg)
    fp = compute(p, F, index_close, cfg, tick)
    t = len(fp) - 1
    if t < 0 or not fp["stage"].iat[t]:
        return None
    r = fp.iloc[t]
    prev = fp.iloc[t - 1] if t >= 1 else None
    row = {"symbol": symbol, "date": str(p.index[t].date()), "stage": r["stage"], "pattern": r["pattern"],
           "pattern_name": PATTERN_NAMES.get(r["pattern"], r["pattern"]), "accum": int(r["accum"]),
           "footprints": footprint_list(fp, t), "close": float(p["close"].iat[t]),
           "why": why_parts(fp, p, t), "skip": r["skip"], "new_flag": bool(r["new_flag"]),
           "prev_stage": "" if prev is None else prev["stage"]}
    for key in ("pivot", "entry", "stop", "t1", "t2", "t3", "risk_pct", "base_high", "base_low", "volx",
                "base_length", "b_depth"):
        row[key] = float(r[key]) if not pd.isna(r[key]) else float("nan")
    row["stop_basis"], row["t3_basis"] = r["stop_basis"], r["t3_basis"]
    row["rule_ok"] = not r["skip"]                     # False: wide stop or the 20-day-low stop
    row["wide_sl"] = bool(not pd.isna(r["risk_pct"]) and r["risk_pct"] > cfg["max_stop_pct"])
    row["zone_pos"] = float(r["zone_pos"]) if not pd.isna(r["zone_pos"]) else float("nan")
    from pa_scanner.engine.ichimoku import ichimoku
    row["cloud_pos"] = str(ichimoku(p)["cloud_pos"].iat[-1])
    row["expiry"] = int(cfg["watch_days"]) if r["stage"] == "WATCH" else 1     # sessions the order / alert works
    if r["stage"] == "BROKE OUT":
        j = int(r["broke_bar"])
        row["broke_date"], row["broke_volx"] = str(p.index[j].date()), float(fp["volx"].iat[j])
    return row
