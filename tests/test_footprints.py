"""Early accumulation footprints (pa_scanner/engine/footprints.py, pa_scanner/early.py)."""

import datetime as dt
import re

import numpy as np
import pandas as pd
import pytest

from pa_scanner import early, journal
from pa_scanner.config import FOOTPRINT_DEFAULTS, ensure_config, load_footprints
from pa_scanner.engine import footprints as fpm
from pa_scanner.engine.footprints import _Swings, _stages


def frame(close, volume=None, spread=1.0, high=None, low=None, start="2024-01-01"):
    """OHLCV bars: open = previous close, high / low = close +- spread unless given."""
    c = np.asarray(close, dtype=float)
    n = len(c)
    h = np.asarray(high, dtype=float) if high is not None else c + spread
    lo = np.asarray(low, dtype=float) if low is not None else c - spread
    o = np.r_[c[0], c[:-1]]
    h, lo = np.maximum(h, np.maximum(o, c)), np.minimum(lo, np.minimum(o, c))
    v = np.asarray(volume, dtype=float) if volume is not None else np.full(n, 1e6)
    idx = pd.bdate_range(start, periods=n, name="date")
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c, "volume": v}, index=idx)


def ramp_then_flat(n_ramp=60, n_flat=40, wiggle=2.0, period=6):
    """+40% in ``n_ramp`` bars, then a flat range around the top (a base)."""
    ramp = np.linspace(100, 140, n_ramp)
    flat = 140 + wiggle * np.sin(np.arange(1, n_flat + 1) * 2 * np.pi / period)
    return np.r_[ramp, flat]


def run(p, F=None, index_close=None, **cfg):
    return fpm.compute(p, F if F is not None else {}, index_close, fpm.config(cfg))


# ---- base and its footprints -------------------------------------------------------------------

def test_base_after_a_move_and_not_in_a_trend():
    p = frame(ramp_then_flat())
    fp = run(p)
    last = fp.iloc[-1]
    assert last["base"] and 15 <= last["base_length"] <= 60
    assert 141 <= last["base_high"] <= 143 and 125 <= last["base_low"] < 140   # longest window: some of the ramp
    trend = run(frame(np.linspace(100, 200, 100)))            # a straight rise is not a base
    assert not trend["base"].iloc[-1]


def test_volume_dryup_needs_quiet_volume_in_a_base():
    c = ramp_then_flat()
    quiet = np.r_[np.full(90, 1e6), np.full(10, 3e5)]
    assert run(frame(c, quiet))["volume_dryup"].iloc[-1]
    assert not run(frame(c))["volume_dryup"].iloc[-1]


def test_range_contraction_needs_shallower_pullbacks_and_low_atr():
    # wide swings first, then three ever shallower pullbacks and tiny bars
    legs = [(100, 130, 12), (130, 112, 8), (112, 128, 8), (128, 118, 6), (118, 127, 6), (127, 122, 5),
            (122, 126.5, 5), (126.5, 124.5, 4), (124.5, 126, 4), (126, 125.6, 4), (125.6, 125.9, 3)]
    c = np.concatenate([np.linspace(a, b, k, endpoint=False) for a, b, k in legs] + [[125.8] * 4])
    c = np.r_[np.linspace(80, 100, 40), c]
    spread = np.r_[np.full(60, 2.0), np.full(len(c) - 60, 0.15)]
    fp = run(frame(c, spread=spread), contraction_ratio=0.75)
    hit = fp["range_contraction"]
    assert hit.any()
    t = int(np.flatnonzero(hit.to_numpy())[0])
    assert fp["atr_ratio"].iat[t] < 0.75 and fp["base"].iat[t]
    # the same path with constant bar size: ATR does not contract
    assert not run(frame(c, spread=2.0))["range_contraction"].any()


def test_higher_lows():
    # three rising swing lows (pivot 3), each a V
    seg = lambda a, b, k: np.linspace(a, b, k, endpoint=False)
    c = np.concatenate([seg(110, 100, 6), seg(100, 112, 6), seg(112, 103, 6), seg(103, 114, 6),
                        seg(114, 106, 6), seg(106, 116, 8)])
    fp = run(frame(c, spread=0.5))
    assert fp["higher_lows"].iloc[-1]
    falling = np.concatenate([seg(110, 100, 6), seg(100, 108, 6), seg(108, 97, 6), seg(97, 105, 6),
                              seg(105, 94, 6), seg(94, 100, 8)])
    assert not run(frame(falling, spread=0.5))["higher_lows"].iloc[-1]


# ---- accumulation -----------------------------------------------------------------------------

def zigzag(n=60, base=100.0, step=1.0):
    return base + step * np.array([(i % 2) for i in range(n)], dtype=float)


def test_updown_volume():
    c = zigzag()
    up = np.r_[False, np.diff(c) > 0]
    v = np.where(up, 2e6, 1e6)
    fp = run(frame(c, v))
    assert fp["updown_volume"].iloc[-1] and fp["updown_ratio"].iloc[-1] == pytest.approx(2.0)
    assert not run(frame(c))["updown_volume"].iloc[-1]          # equal volume: ratio 1
    big_move = np.linspace(100, 130, 60)                           # all up days but +6% in 20 bars
    assert not run(frame(big_move, v))["updown_volume"].iloc[-1]


def test_obv_divergence():
    # a peak at bar 20, then a slow drift lower where up days carry the volume
    c = np.r_[np.linspace(100, 120, 21), 118 - 0.05 * np.arange(60) + np.tile([0.0, 0.6], 30)]
    up = np.r_[False, np.diff(c) > 0]
    v = np.where(up, 3e6, 1e6)
    fp = run(frame(c, v))
    last = fp.iloc[-1]
    assert last["obv_divergence"] and last["below_high_pct"] < 0
    assert not run(frame(c, np.where(up, 1e6, 3e6)))["obv_divergence"].iloc[-1]


def test_cmf_positive():
    c = zigzag()
    near_high = frame(c, high=c + 0.1, low=c - 1.0)
    near_low = frame(c, high=c + 1.0, low=c - 0.1)
    assert run(near_high)["cmf_positive"].iloc[-1] and run(near_high)["cmf"].iloc[-1] > 0.1
    assert not run(near_low)["cmf_positive"].iloc[-1]


def absorption_bars(close_pos_high: bool, hold: bool):
    c = np.r_[np.linspace(120, 100, 60), np.full(20, 100.0)]
    h, lo = c + 1, c - 1
    v = np.full(len(c), 1e6)
    j = 62
    v[j] = 4e6
    lo[j] = 97.0
    c[j] = 100.5 if close_pos_high else 97.5
    h[j] = 101.0
    if not hold:
        c[j + 2] = 96.5
        lo[j + 2] = 96.0
    return frame(c, v, high=h, low=lo), j


def test_absorption_upper_half_close_counts_on_the_bar():
    p, j = absorption_bars(close_pos_high=True, hold=True)
    fp = run(p)
    assert fp["absorption"].iat[j] and fp["absorption_bar"].iat[j] == j
    assert fp["absorption"].iat[j + 14] and not fp["absorption"].iat[j + 15]     # 15 bars


def test_absorption_lower_half_close_needs_three_holding_closes():
    p, j = absorption_bars(close_pos_high=False, hold=True)
    fp = run(p)
    assert not fp["absorption"].iat[j] and not fp["absorption"].iat[j + 2]       # not known yet
    assert fp["absorption"].iat[j + 3] and fp["absorption_bar"].iat[j + 3] == j
    p, j = absorption_bars(close_pos_high=False, hold=False)
    assert not run(p)["absorption"].iloc[j:].any()


def test_spring_below_base_low_reclaimed():
    c = ramp_then_flat(n_flat=40)
    p = frame(c)
    base_low = run(p)["base_low"].iloc[-1]
    j = len(c)
    c2 = np.r_[c, base_low + 0.5, base_low + 2]                   # dip below on bar j, close back above
    lo = np.r_[c - 1, base_low - 3, base_low + 1]
    fp = run(frame(c2, low=lo))
    assert fp["spring"].iat[j] and fp["spring_bar"].iat[j] == j
    assert fp["spring_kind"].iat[j] == "base low"
    # closing below and staying below for 3 bars is a breakdown, not a spring
    c3 = np.r_[c, base_low - 2, base_low - 2.5, base_low - 3]
    lo3 = np.r_[c - 1, base_low - 3, base_low - 3.5, base_low - 4]
    assert not run(frame(c3, low=lo3))["spring"].iloc[j:].any()


def test_spring_from_smc_sweep():
    p = frame(zigzag())
    F = {"liquidity_sweep_low": np.r_[np.zeros(59, bool), True]}
    fp = run(p, F)
    assert fp["spring"].iloc[-1] and fp["spring_kind"].iloc[-1] == "SMC liquidity sweep"


def test_pocket_pivot():
    c = zigzag(30)
    v = np.full(30, 1e6)
    c = np.r_[c, c[-1] + 2]
    v = np.r_[v, 1.5e6]
    p = frame(c, v, high=c + 0.2, low=c - 1)
    assert run(p)["pocket_pivot"].iloc[-1]
    v[-1] = 0.9e6                                                   # below the biggest down-day volume
    assert not run(frame(c, v, high=c + 0.2, low=c - 1))["pocket_pivot"].iloc[-1]


def test_rs_leading_needs_the_index():
    c = np.r_[np.linspace(100, 110, 30), np.full(40, 108.0)]
    p = frame(c)
    idx = pd.Series(np.r_[np.full(30, 1000.0), np.linspace(1000, 900, 40)], index=p.index)
    fp = run(p, index_close=idx)
    assert fp["rs_leading"].iloc[-1]
    assert not run(p)["rs_leading"].any()                           # no index: never


def test_band_turn_after_a_down_leg():
    c = np.r_[np.linspace(150, 100, 80), np.linspace(100, 125, 30)]
    fp = run(frame(c))
    assert not fp["band_turn"].iloc[:80].any()
    assert fp["band_turn"].iloc[80:].any()
    assert fp["band_turn_today"].sum() >= 1


def test_choch_up_and_discount_ob_from_smc_features():
    n = 60
    p = frame(zigzag(n))
    F = {"last_internal_event": np.array(["CHOCH_UP"] * n, dtype=object),
         "bars_since_internal_event": np.r_[np.full(n - 1, 20.0), 3.0],
         "internal_event": np.array([""] * (n - 1) + ["CHOCH_UP"], dtype=object),
         "zone_pos": np.full(n, 0.3), "swing_bull_ob_inside_now": np.r_[np.zeros(n - 1, bool), True],
         "swing_bull_ob_touches": np.zeros(n)}
    fp = run(p, F)
    assert fp["choch_up"].iloc[-1] and not fp["choch_up"].iloc[-2] and fp["choch_today"].iloc[-1]
    assert fp["in_discount_ob"].iloc[-1] and not fp["in_discount_ob"].iloc[-2]
    F["zone_pos"] = np.full(n, 0.8)                                 # premium: no
    assert not run(p, F)["in_discount_ob"].iloc[-1]


def test_tight_near_high():
    c = np.r_[np.linspace(100, 120, 40), np.full(6, 119.5)]
    spread = np.r_[np.full(40, 2.0), np.full(6, 0.3)]
    assert run(frame(c, spread=spread))["tight_near_high"].iloc[-1]
    c2 = np.r_[np.linspace(100, 120, 40), np.full(6, 110.0)]       # 8% below the high
    assert not run(frame(c2, spread=spread))["tight_near_high"].iloc[-1]


# ---- causality -----------------------------------------------------------------------------------

def random_bars(n=400, seed=3):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    spread = c * rng.uniform(0.005, 0.03, n)
    v = rng.lognormal(13, 0.6, n)
    return frame(c, v, high=c + spread * rng.uniform(0, 1, n), low=c - spread * rng.uniform(0, 1, n))


def test_every_value_on_a_bar_uses_only_bars_up_to_it():
    p = random_bars()
    idx = pd.Series(np.linspace(1000, 1300, len(p)), index=p.index)
    full = fpm.compute(p, None, idx)                                # SMC features computed inside
    skip = {"obv"}                                                  # running sum: same up to a constant
    for cut in (150, 233, 310, 399):
        part = fpm.compute(p.iloc[:cut + 1], None, idx)
        for col in full.columns:
            if col in skip:
                continue
            a, b = full[col].iloc[:cut + 1].to_numpy(), part[col].to_numpy()
            if a.dtype.kind == "f" or b.dtype.kind == "f":
                assert np.allclose(a.astype(float), b.astype(float), equal_nan=True), (cut, col)
            else:
                assert (a == b).all(), (cut, col)


# ---- stages ---------------------------------------------------------------------------------------

def stage_frame(n, **cols):
    """A footprint frame for _stages: every column off unless given."""
    base = {"pattern_a": np.zeros(n, bool), "pattern_b": np.zeros(n, bool), "volx": np.ones(n),
            "close_pos": np.full(n, 0.8), "pocket_pivot": np.zeros(n, bool),
            "band_turn_today": np.zeros(n, bool), "choch_today": np.zeros(n, bool),
            "base_high": np.full(n, np.nan), "base_low": np.full(n, np.nan), "b_pivot": np.full(n, np.nan),
            "b_high": np.full(n, np.nan), "spring_bar": np.full(n, -1)}
    base.update(cols)
    return pd.DataFrame(base)


def test_watch_then_trigger_then_broke_out():
    # higher lows at 92 (bar 12) and 95 (bar 26) under a base 95-105; pattern A from bar 30
    n = 45
    c = np.full(n, 100.0)
    c[5:20] = 99.0
    h, lo = c + 1, c - 1
    lo[12], lo[26] = 92.0, 95.0
    A = np.zeros(n, bool)
    A[30:40] = True
    pp = np.zeros(n, bool)
    pp[34] = True
    c[38], h[38] = 106.0, 106.5                                    # close above the base high...
    volx = np.ones(n)
    volx[38] = 2.0                                                  # ... on 2x volume
    fp = stage_frame(n, pattern_a=A, pocket_pivot=pp, volx=volx, base_high=np.full(n, 105.0),
                     base_low=np.full(n, 95.0))
    _stages(fp, h, lo, c, _Swings(h, 3, False), _Swings(lo, 3, True), FOOTPRINT_DEFAULTS, 0.05)
    st = fp["stage"]
    assert st.iat[29] == "" and st.iat[30] == "WATCH" and st.iat[33] == "WATCH"
    assert st.iat[34] == "TRIGGER" and st.iat[35] == "WATCH"
    assert st.iat[38] == "BROKE OUT" and st.iat[42] == "BROKE OUT" and st.iat[43] != "BROKE OUT"
    w = fp.iloc[30]
    assert w["entry"] == 105.05 and w["stop"] == 94.95 and w["stop_basis"] == "higher low"
    assert w["t1"] == pytest.approx(105.05 + 10.1) and w["t2"] == pytest.approx(105.05 + 20.2)
    assert w["t3"] == pytest.approx(105.05 + 30.3) and w["t3_basis"] == "3R"   # measured move 115 < T2
    t = fp.iloc[34]
    assert t["entry"] == 101.05                                     # today's high + 1 tick
    assert fp["new_flag"].iat[30] and not fp["new_flag"].iat[31] and fp["new_flag"].iat[34]


def test_stop_too_far_skips_the_card():
    n = 40
    c = np.full(n, 100.0)
    h, lo = c + 1, c - 1
    lo[10], lo[20] = 70.0, 80.0                                     # the higher low is 24% below
    A = np.zeros(n, bool)
    A[30:] = True
    fp = stage_frame(n, pattern_a=A, base_high=np.full(n, 105.0), base_low=np.full(n, 80.0))
    _stages(fp, h, lo, c, _Swings(h, 3, False), _Swings(lo, 3, True), FOOTPRINT_DEFAULTS, 0.05)
    assert fp["stage"].iat[35] == "WATCH" and "max 8%" in fp["skip"].iat[35]


# ---- cards and journal --------------------------------------------------------------------------

def row(symbol, stage, accum, **kw):
    out = {"symbol": symbol, "date": "2026-12-08", "stage": stage, "pattern": "A", "pattern_name": "Base accumulation",
           "accum": accum, "footprints": ["volume_dryup", "spring", "higher_lows"], "close": 100.0,
           "why": ["quiet base for 30 days with volume drying up", "a shakeout below 95 on 01 Dec was bought back"],
           "skip": "", "new_flag": True, "prev_stage": "", "pivot": 105.0, "entry": 105.05 if stage == "WATCH"
           else 101.05, "stop": 94.95, "t1": 115.15, "t2": 125.25, "t3": 135.35, "risk_pct": 9.6,
           "base_high": 105.0, "base_low": 95.0, "volx": 1.0, "stop_basis": "higher low", "t3_basis": "3R",
           "expiry": 10 if stage == "WATCH" else 1}
    out.update(kw)
    return out


def test_watch_card_says_alert_not_order():
    text = "\n".join(early.card(1, row("AZAD", "WATCH", 4), dt.date(2026, 12, 8), color=False, capital=1e6))
    assert "WATCH" in text and "ACCUM 4/10" in text and "Base accumulation" in text
    assert "Alert above" in text and "105.05" in text and "(base high 105.00), not an order yet" in text
    assert "Buy above" not in text
    assert "Stop loss" in text and "below the higher low" in text and "Quantity" in text
    assert "Why" in text and "Quiet base for 30 days" in text and "Footprints  volume dry-up, spring" in text


def test_trigger_card_is_an_order_for_the_next_session():
    text = "\n".join(early.card(1, row("AZAD", "TRIGGER", 5), dt.date(2026, 12, 8), color=False))
    assert "Buy above" in text and "101.05" in text and "order valid Wed 9 Dec only" in text


def section_of(rows, buys=()):
    c = pd.DataFrame({"symbol": list(buys)})
    c.attrs["early"] = rows
    marks = {b: "(also a buy card above)" for b in buys}
    return early.section(c, {"capital": 1e6, "risk_pct": 1.0, "max_position_pct": 20}, dt.date(2026, 12, 8),
                         False, marks)


def test_section_trigger_first_then_watch_by_accum_max_ten():
    rows = [row(f"W{i}", "WATCH", i % 7) for i in range(12)] + [row("T1", "TRIGGER", 3), row("T2", "TRIGGER", 6)]
    rows += [row("BO", "BROKE OUT", 5, broke_date="2026-12-07", broke_volx=2.3), row("SK", "WATCH", 9, skip="stop")]
    text = "\n".join(section_of(rows, buys=["T1"]))
    heads = [x for x in text.splitlines() if re.match(r"\s*\d+\. ", x)]
    assert len(heads) == 10
    assert heads[0].split()[1] == "T2" and heads[1].split()[1] == "T1" and "(also a buy card above)" in heads[1]
    accums = [int(h.split("ACCUM ")[1].split("/")[0]) for h in heads[2:]]
    assert accums == sorted(accums, reverse=True)
    assert "(2 TRIGGER, 12 WATCH)" in text and "4 more:" in text
    assert "Broke out already (late, no order): BO Mon 7 Dec 2.3x vol" in text
    assert "No card for 1" in text and "Not proven" in text


def test_section_without_footprint_rows():
    c = pd.DataFrame()
    assert "Not computed" in "\n".join(early.section(c, {}, dt.date(2026, 12, 8)))
    assert "None today." in "\n".join(section_of([]))


def test_journal_rows_trigger_and_new_watch_only():
    c = pd.DataFrame()
    c.attrs["early"] = [row("A", "TRIGGER", 5), row("B", "WATCH", 4), row("C", "WATCH", 4, new_flag=False),
                        row("D", "WATCH", 4, skip="stop 9%"), row("E", "BROKE OUT", 4)]
    out = early.journal_rows(c, "yahoo", "2026-12-08")
    assert [(r["symbol"], r["setup"], r["expiry"]) for r in out] == [("A", "early_trigger", "1"),
                                                                     ("B", "early_watch", "10")]
    assert all(r["kind"] == "early" and r["total"] in ("5", "4") for r in out)
    assert set(out[0]) == set(journal.ENTRY_COLUMNS + journal.DECISION_COLUMNS + ["status"])


# ---- config ---------------------------------------------------------------------------------------

def test_config_footprints_section(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[daily]\ncapital = 500000\n", encoding="utf-8")
    assert ensure_config(path) == "added"
    text = path.read_text(encoding="utf-8")
    assert "[footprints]" in text and "[daily]" in text
    assert load_footprints(path) == FOOTPRINT_DEFAULTS
    assert ensure_config(path) == "ok"
    path.write_text("[footprints]\nmax_stop_pct = 6\nbase_min_bars = 20\n", encoding="utf-8")
    cfg = load_footprints(path)
    assert cfg["max_stop_pct"] == 6.0 and cfg["base_min_bars"] == 20
    path.write_text("[footprints]\nbase_min_bars = 2.5\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_footprints(path)
    path.write_text("[footprints]\nnot_a_setting = 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_footprints(path)
