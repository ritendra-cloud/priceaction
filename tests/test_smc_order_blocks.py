"""SMC (LuxAlgo port) and order block (wugamlo port) features on hand-made bars."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pandas.testing as pdt

from pa_scanner.engine.order_blocks import order_block_features, order_blocks
from pa_scanner.engine.smc import legs, smc_events, smc_features


def path(points: list[tuple[int, float]]) -> np.ndarray:
    """Piecewise linear closes through (bar, price) points."""
    bars, prices = zip(*points)
    return np.interp(np.arange(bars[-1] + 1), bars, prices)


def frame(close: np.ndarray, wick: float = 0.5) -> pd.DataFrame:
    open_ = (np.r_[close[0], close[:-1]] + close) / 2           # distinct lows at turning points
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) + wick,
                         "low": np.minimum(open_, close) - wick, "close": close, "volume": 1e6},
                        index=pd.bdate_range("2024-01-01", periods=len(close), name="date"))


# trough 5, peak 12 (high 120.5), higher low 19 (low 104.5), rally above the peak, collapse
SHAPE = [(0, 110), (5, 100), (12, 120), (19, 105), (27, 130), (40, 95)]


def events(df, **kw):
    kw = {"swing_size": 3, "internal_size": 2, "eq_size": 2, "atr_length": 5, **kw}
    return smc_events(df, **kw), smc_features(df, **kw)


# ---- LuxAlgo ------------------------------------------------------------------------------

def test_pivot_confirmed_exactly_size_bars_later():
    df = frame(path(SHAPE))
    leg = legs(df.high.to_numpy(), df.low.to_numpy(), 3)
    assert leg[7] == 0 and leg[8] == 1            # pivot low at bar 5 becomes known at bar 8
    assert leg[14] == 1 and leg[15] == 0          # pivot high at bar 12 becomes known at bar 15
    ev, _ = events(df)
    first_high = ev[ev.kind.isin(["HH", "LH"])].iloc[0]
    assert (first_high.bar, first_high.pivot_bar, first_high.level) == (15, 12, 120.5)
    first_low = ev[ev.kind.isin(["HL", "LL"])].iloc[0]
    assert (first_low.bar, first_low.pivot_bar, first_low.level) == (8, 5, 99.5)
    early, _ = events(df.iloc[:15])               # one bar earlier: the high pivot does not exist yet
    assert not early.kind.isin(["HH", "LH"]).any()


def test_bos_up_then_choch_down_flips_the_bias():
    df = frame(path(SHAPE))
    ev, f = events(df)
    swing = ev[ev.kind.str.startswith("swing_") & ev.kind.str.contains("BOS|CHOCH")]
    assert swing.kind.tolist() == ["swing_BOS_UP", "swing_CHOCH_DN"]
    up, down = swing.bar.tolist()
    assert df.close.iat[up] > 120.5 >= df.close.iat[up - 1]               # crossover of the pivot high
    assert swing.level.tolist() == [120.5, 104.5]
    assert f.swing_bias.iat[up - 1] == 0 and f.swing_bias.iat[up] == 1 and f.swing_bias.iat[down] == -1
    assert f.last_swing_event.iat[down - 1] == "BOS_UP" and f.swing_event.iat[down] == "CHOCH_DN"
    assert f.bars_since_swing_event.iat[down - 1] == down - 1 - up
    # trailing extremes and strength
    assert f.trailing_top.iat[down] == df.high.iloc[:down + 1].max()
    assert f.top_strength.iat[down] == "strong" and f.bottom_strength.iat[up] == "strong"


def test_luxalgo_order_block_is_the_lowest_parsed_low_and_gets_mitigated():
    df = frame(path(SHAPE))
    ev, f = events(df)
    bos = ev[ev.kind == "swing_BOS_UP"].iloc[0]
    window = df.iloc[12:int(bos.bar)]
    k = int(np.argmin(window.low.to_numpy())) + 12
    assert bos.ob_bar == k == 19 and (bos.ob_top, bos.ob_bottom) == (df.high.iat[19], df.low.iat[19])
    mitigated = ev[(ev.kind == "swing_ob_mitigated") & (ev.ob_bar == 19)].iloc[0]
    assert df.low.iat[int(mitigated.bar)] < bos.ob_bottom <= df.low.iloc[int(bos.bar):int(mitigated.bar)].min()
    # until then it is the nearest swing bullish OB
    assert f.swing_bull_ob_bottom.iat[int(mitigated.bar) - 1] == bos.ob_bottom
    assert np.isnan(f.swing_bull_ob_bottom.iat[int(mitigated.bar)])


def test_high_volatility_bar_swaps_parsed_high_and_low():
    df = frame(path(SHAPE))
    df.iloc[18, df.columns.get_loc("low")] = 80.0          # a huge range bar (>= 2 x ATR(5))
    df.iloc[18, df.columns.get_loc("high")] = 101.0
    df.iloc[18, df.columns.get_loc("open")] = 100.9
    df.iloc[18, df.columns.get_loc("close")] = 100.8
    ev, _ = events(df)
    bos = ev[ev.kind == "swing_BOS_UP"].iloc[0]
    # parsed low of bar 18 is its HIGH (101) -> still the minimum; the block is (low, high) swapped
    assert bos.ob_bar == 18 and (bos.ob_top, bos.ob_bottom) == (80.0, 101.0)
    plain, _ = events(df, atr_length=500)                  # ATR na -> no swap: the raw low wins
    b2 = plain[plain.kind == "swing_BOS_UP"].iloc[0]
    assert b2.ob_bar == 18 and (b2.ob_top, b2.ob_bottom) == (101.0, 80.0)


def test_zone_columns():
    df = frame(path(SHAPE))
    _, f = events(df)
    row = f.dropna(subset=["trailing_top", "trailing_bottom"]).iloc[-1]
    top, bottom = row.trailing_top, row.trailing_bottom
    assert row.zone_pos == (df.close.iat[-1] - bottom) / (top - bottom)
    assert row.zone_half == ("premium" if row.zone_pos > 0.5 else "discount")


# ---- wugamlo ------------------------------------------------------------------------------

def test_wugamlo_bullish_ob_known_six_bars_later_not_before():
    close = np.full(20, 100.0)
    df = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close, "volume": 1e6},
                      index=pd.bdate_range("2024-01-01", periods=20, name="date"))
    df.iloc[10, [0, 3]] = [101.0, 99.0]                    # OB candle: down
    for j, price in zip(range(11, 16), (99.5, 100.5, 101.5, 102.5, 103.5)):
        df.iloc[j, [0, 3]] = [price - 0.4, price]          # five up candles
        df.iloc[j, [1, 2]] = [price + 0.5, price - 0.9]
    before = order_block_features(df.iloc[:16])
    assert "NEW_BULL_OB" not in " ".join(before.ob_event)
    f = order_block_features(df)
    assert f.ob_event.iat[16] == "NEW_BULL_OB" and "NEW" not in " ".join(f.ob_event.iloc[:16])
    ob = order_blocks(df).iloc[0]
    assert ob.ob_date == df.index[10] and ob.known_date == df.index[16]
    assert (ob.top, ob.bottom) == (101.0, 99.0)                       # open to low of the OB candle
    assert (f.bull_ob_top.iat[16], f.bull_ob_mid.iat[16]) == (101.0, 100.0)
    wicks = order_blocks(df, usewicks=True).iloc[0]
    assert wicks.top == 101.0 and wicks.bottom == 99.0                # high = open here (flat filler)
    assert order_blocks(df, threshold=10).empty                       # 4.5% move < 10%


def test_wugamlo_taps_and_mitigation():
    close = np.full(30, 100.0)
    df = pd.DataFrame({"open": close, "high": close + 0.2, "low": close - 0.2, "close": close, "volume": 1e6},
                      index=pd.bdate_range("2024-01-01", periods=30, name="date"))
    df.iloc[10, :4] = [101.0, 101.2, 98.0, 99.0]          # OB candle, zone 98 .. 101
    for j, price in zip(range(11, 16), (102, 103, 104, 105, 106)):
        df.iloc[j, :4] = [price - 0.5, price + 0.2, price - 0.7, price]
    df.iloc[16:, :4] = [106.0, 106.2, 105.8, 106.0]
    df.iloc[20, :4] = [106.0, 106.0, 100.5, 101.5]        # dips into the zone: a tap
    df.iloc[21, :4] = [102.0, 102.5, 101.5, 102.0]        # out again
    df.iloc[24, :4] = [102.0, 102.0, 96.0, 97.0]          # closes below 98: mitigated
    f = order_block_features(df)
    assert f.ob_event.iat[16] == "NEW_BULL_OB"
    assert f.ob_event.iat[20] == "TAP_BULL_OB" and f.bull_ob_touches.iat[20] == 1
    assert f.ob_event.iat[24] == "MITIGATED_BULL" and np.isnan(f.bull_ob_top.iat[24])
    assert order_blocks(df).mitigated_date.iat[0] == df.index[24]


# ---- no look-ahead --------------------------------------------------------------------------

def walk(n=600, seed=7):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    open_ = close * np.exp(rng.normal(0, 0.01, n))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.01, n)))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.01, n)))
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": 1e6},
                        index=pd.bdate_range("2020-01-01", periods=n, name="date"))


def test_no_look_ahead_smc():
    df = walk()
    for size in (50, 20):
        short, full = smc_features(df.iloc[:400], swing_size=size), smc_features(df, swing_size=size)
        pdt.assert_frame_equal(short.iloc[:399], full.iloc[:399])
        assert full.last_swing_event.ne("").any() and full.last_internal_event.ne("").any()


def test_no_look_ahead_order_blocks():
    df = walk()
    short, full = order_block_features(df.iloc[:400]), order_block_features(df)
    pdt.assert_frame_equal(short.iloc[:399], full.iloc[:399])
    assert full.ob_event.str.contains("NEW_").any()


# ---- alerts (currentAlerts as per-bar events) ----------------------------------------------

def test_alert_events_per_bar():
    df = frame(path(SHAPE))
    ev, f = events(df)
    bos = int(ev[ev.kind == "swing_BOS_UP"].bar.iloc[0])
    assert "SWING_BOS_UP" in f.smc_event.iat[bos].split()
    choch = int(ev[ev.kind == "swing_CHOCH_DN"].bar.iloc[0])
    assert "SWING_CHOCH_DN" in f.smc_event.iat[choch].split()
    mit = int(ev[(ev.kind == "swing_ob_mitigated") & (ev.ob_bar == 19)].bar.iloc[0])
    assert "SWING_BULL_OB_MITIGATED" in f.smc_event.iat[mit].split()
    # every structure break in the event list shows up on its bar, and nothing else is invented
    for e in ev[ev.kind.str.contains("BOS|CHOCH")].itertuples():
        assert e.kind.upper() in f.smc_event.iat[e.bar].split()
    names = {x for cell in f.smc_event for x in cell.split()}
    assert names <= {f"{s}_{t}_{d}" for s in ("SWING", "INTERNAL") for t in ("BOS", "CHOCH") for d in ("UP", "DN")} \
        | {f"{s}_{b}_OB_MITIGATED" for s in ("SWING", "INTERNAL") for b in ("BULL", "BEAR")} | {"EQH", "EQL"}


def test_equal_highs_event_and_bars_since():
    # two peaks at 120 and 120.05 (within 0.1 x ATR) -> EQH when the second is confirmed
    shape = [(0, 110), (5, 100), (12, 120), (19, 105), (26, 120.05), (33, 108), (40, 112)]
    df = frame(path(shape))
    ev, f = events(df, eq_size=3, atr_length=5)
    eqh = ev[ev.kind == "EQH"].iloc[0]
    bar = int(eqh.bar)
    assert (bar, eqh.pivot_bar) == (29, 26) and f.smc_event.iat[bar] == "EQH"
    assert f.eq_level.iat[bar] == df.high.iat[26] and f.eq_prev_level.iat[bar] == df.high.iat[12]
    assert f.eq_prev_date.iat[bar] == df.index[12]
    assert f.bars_since_eqh.iat[bar] == 0 and f.bars_since_eqh.iat[bar + 4] == 4
    assert np.isnan(f.bars_since_eqh.iat[bar - 1]) and np.isnan(f.eq_level.iat[bar + 1])
    assert f.eqh.iat[-1] == df.high.iat[26] and f.eqh_prev.iat[-1] == df.high.iat[12]
