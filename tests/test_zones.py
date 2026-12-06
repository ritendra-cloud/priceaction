"""zones command: pos% and zone boundaries, A/B split, sort order, SETUP TODAY."""

from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

from pa_scanner import zones

SESSION = dt.date(2026, 12, 4)


def last(close=105.0, bottom=100.0, top=200.0, swing=-1, internal=-1, sw_event="BOS_DN", sw_bars=30,
         in_event="BOS_DN", in_bars=20, **kw):
    if internal == 1 and in_event == "BOS_DN":          # an internal up bias comes from an up event
        in_event, in_bars = "BOS_UP", 5
    base = {
        "close": close, "trailing_bottom": bottom, "trailing_top": top,
        "swing_bias": swing, "internal_bias": internal,
        "last_swing_event": sw_event, "bars_since_swing_event": sw_bars,
        "last_internal_event": in_event, "bars_since_internal_event": in_bars,
        "bottom_strength": "weak", "top_strength": "strong",
        "eql": np.nan, "eqh": np.nan, "liquidity_sweep_low": False, "liquidity_sweep_high": False,
    }
    for src in ("swing", "internal", "w"):
        for side in ("bull", "bear"):
            p = f"{src}_{side}_ob_"
            base.update({p + "top": np.nan, p + "bottom": np.nan, p + "touches": np.nan,
                         p + "distance_atr": np.nan, p + "inside_now": False})
    base.update(kw)
    return base


def frame(*rows):
    return pd.DataFrame([r for r in rows if r is not None])


@pytest.mark.parametrize("pos,label", [
    (0, "Discount"), (5, "Discount"), (5.01, "Lower half"), (47.49, "Lower half"),
    (47.5, "Equilibrium"), (52.5, "Equilibrium"), (52.51, "Upper half"), (94.99, "Upper half"),
    (95, "Premium"), (100, "Premium"),
])
def test_zone_boundaries(pos, label):
    assert zones.zone_label(pos) == label


def test_pos_and_distances():
    r = zones.zone_row("ABC.NS", last(close=110.0, bottom=100.0, top=200.0))
    assert r["symbol"] == "ABC"
    assert r["pos"] == pytest.approx(10.0)
    assert r["zone"] == "Lower half"
    assert r["to_bottom"] == pytest.approx((100 - 110) / 110 * 100)
    assert r["to_eq"] == pytest.approx((150 - 110) / 110 * 100)
    # boundary prices land in the band they close on
    assert zones.zone_row("X", last(close=105.0))["zone"] == "Discount"          # pos 5
    assert zones.zone_row("X", last(close=152.5))["zone"] == "Equilibrium"       # pos 52.5
    assert zones.zone_row("X", last(close=195.0))["zone"] == "Premium"           # pos 95
    assert zones.zone_row("X", last(top=np.nan)) is None


def test_split_a_b():
    falling = zones.zone_row("FALL", last(close=102.0))
    swing_up_internal_down = zones.zone_row("SWINGUP", last(close=103.0, swing=1, in_event="BOS_DN", in_bars=11))
    internal_up = zones.zone_row("INT", last(close=104.0, in_event="BOS_UP", in_bars=3))
    recent_choch = zones.zone_row("CHOCH", last(close=110.0, in_event="CHOCH_UP", in_bars=20))
    old_choch = zones.zone_row("OLD", last(close=111.0, swing=1, in_event="CHOCH_UP", in_bars=21))
    a, b = zones.select(frame(falling, swing_up_internal_down, internal_up, recent_choch, old_choch), "discount")
    assert list(a["symbol"]) == ["INT", "CHOCH"]
    assert list(b["symbol"]) == ["FALL", "SWINGUP", "OLD"]       # an old bullish swing bias is not enough
    assert swing_up_internal_down["structure"] == "int BOS down 11d | swing up"
    assert internal_up["structure"] == "int BOS up 3d | swing down"
    assert zones.zone_row("X", last(swing=1, in_event="BOS_UP", in_bars=3))["structure"] == "int BOS up 3d"


def test_sort_and_zone_choice():
    rows = frame(*(zones.zone_row(s, last(close=c, swing=1, in_event="BOS_UP", in_bars=2)) for s, c in
                   [("MID", 140.0), ("DEEP", 101.0), ("BAND", 104.0), ("EQ", 150.0),
                    ("HIGH", 199.0), ("UPPER", 180.0), ("TOP", 196.0)]))
    a, _ = zones.select(rows, "discount")
    assert list(a["symbol"]) == ["DEEP", "BAND", "MID"]                # deepest first, no Equilibrium
    a, _ = zones.select(rows, "discount-band")
    assert list(a["symbol"]) == ["DEEP", "BAND"]
    bearish = frame(*(zones.zone_row(s, last(close=c, swing=-1, in_bars=5)) for s, c in
                      [("UPPER", 180.0), ("HIGH", 199.0), ("TOP", 196.0)]))
    a, b = zones.select(bearish, "premium")
    assert list(a["symbol"]) == ["HIGH", "TOP", "UPPER"]               # highest first
    assert b.empty
    a, _ = zones.select(bearish, "premium-band")
    assert list(a["symbol"]) == ["HIGH", "TOP"]


def test_setup_today_column_and_render():
    cand = pd.DataFrame([
        dict(symbol="BANKBARODA.NS", setup="h2_bull", side="BUY", signal_date="2026-12-04", total=21, disabled=False),
        dict(symbol="BANKBARODA.NS", setup="db_bull_flag", side="BUY", signal_date="2026-12-04", total=12,
             disabled=False),
        dict(symbol="OLD.NS", setup="h2_bull", side="BUY", signal_date="2026-12-03", total=25, disabled=False),
        dict(symbol="OFF.NS", setup="smc_ob_long", side="BUY", signal_date="2026-12-04", total=25, disabled=True),
    ])
    cand.attrs["session"] = "2026-12-04"
    setups = zones.today_setups(cand)
    assert set(setups) == {"BANKBARODA"}                     # yesterday's and disabled ones do not count
    row = zones.zone_row("BANKBARODA.NS", last(
        close=229.40, bottom=224.10, top=400.00, internal=1, in_event="CHOCH_UP", in_bars=4,
        w_bull_ob_top=231.0, w_bull_ob_bottom=226.0, w_bull_ob_touches=0, w_bull_ob_distance_atr=0.0,
        w_bull_ob_inside_now=True, eql=225.0, liquidity_sweep_low=True), setups["BANKBARODA"])
    assert row["buy_setup"] == "High 2 buy" and row["buy_total"] == 21
    text = zones.render(frame(row, zones.zone_row("FALL", last(close=102.0))), SESSION, "nifty500", 478)
    line = next(x for x in text.splitlines() if "BANKBARODA" in x)
    assert "3%" in line and "Discount" in line and "224.10 - 400.00" in line
    assert "int CHoCH up 4d" in line and "inside (wugamlo)" in line and "High 2 buy 21/30" in line
    assert "B: 1 stock still falling, use --falling to list them." in text
    assert "Discount 2 | Lower half 0 |" in text and text.splitlines()[0].startswith("NSE DISCOUNT ZONES  |  Fri 4 Dec 2026")
    assert text.endswith(zones.FOOTER[True])
    detail = zones.explain(row)
    assert detail.startswith("Price is in the bottom 3% of its range; structure turned up 4 days ago")
    assert "inside a fresh bullish order block (wugamlo)" in detail
    assert "a sweep of equal lows at 225.00 was reclaimed" in detail


def test_falling_lists_b():
    rows = frame(zones.zone_row("FALL", last(close=102.0)))
    text = zones.render(rows, SESSION, "nifty500", 1, falling=True)
    assert "B) Discount, still falling: 1 stock" in text and "FALL" in text
