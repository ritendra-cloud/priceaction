"""EMA band, Ichimoku cloud, trendlines and the band + cloud pullback setup."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pa_scanner import band_research, cards
from pa_scanner.engine import band_cloud
from pa_scanner.engine.bars import prepare
from pa_scanner.engine.ema_band import ema_band, mtf_grid
from pa_scanner.engine.ichimoku import ichimoku
from pa_scanner.engine.trendline import trendlines
from tests.test_cards import candidate, frame
from tests.test_scanner import walk


# ---- EMA band ----------------------------------------------------------------------------------

def hand_ema(values, length):
    alpha, out = 2 / (length + 1), []
    for v in values:
        out.append(v if not out else alpha * v + (1 - alpha) * out[-1])
    return out


def test_band_colours_match_a_hand_calculation():
    close = [10, 11, 12, 13, 12, 11, 10, 9, 10, 12, 14, 15]
    lengths = (2, 3, 4, 5, 6)
    band = ema_band(pd.Series(close, dtype=float), lengths)
    emas = {L: hand_ema(close, L) for L in lengths}
    for i in range(len(close)):
        ups = [i >= 2 and emas[L][i] > emas[L][i - 2] for L in lengths]
        for L, up in zip(lengths, ups):
            assert band[f"ema_{L}"].iat[i] == pytest.approx(emas[L][i])
            assert bool(band[f"ema_{L}_up"].iat[i]) == up
        assert band["up_count"].iat[i] == sum(ups)
        assert band["band_top"].iat[i] == pytest.approx(max(emas[L][i] for L in lengths))
        assert band["band_bottom"].iat[i] == pytest.approx(min(emas[L][i] for L in lengths))
        expected = "green" if all(ups) else "purple" if not any(ups) else "mixed"
        assert band["band_state"].iat[i] == expected
    assert band["band_state"].iat[3] == "green"           # 10..13 rising
    assert band["band_state"].iat[7] == "purple"          # 13..9 falling
    assert band["turns_down"].sum() > 0 and band["turns_up"].sum() > 0
    for L in lengths:                                     # arrows: a colour change from the bar before
        up = band[f"ema_{L}_up"].to_numpy()
        turn = band[f"ema_{L}_turn"].to_numpy()
        for i in range(3, len(close)):
            assert turn[i] == (1 if up[i] and not up[i - 1] else -1 if up[i - 1] and not up[i] else 0)


def test_mtf_daily_row_is_the_band_and_partial_week_uses_todays_close():
    df = walk(300, seed=3)
    band = ema_band(df["close"])
    grid = mtf_grid(df)
    for L in (20, 30, 40, 50, 60):
        assert (grid[f"1D_{L}"] == band[f"ema_{L}_up"].to_numpy()).all()
    assert grid["mtf_up_count"].max() <= 25 and grid["mtf_up_count"].min() >= 0
    # causal: values for a day do not change when later days are added
    short = mtf_grid(df.iloc[:200])
    for key, values in short.items():
        assert (values == grid[key][:200]).all(), key


# ---- Ichimoku ------------------------------------------------------------------------------------

def test_cloud_on_bar_t_uses_spans_from_t_minus_26():
    df = walk(200, seed=1)
    cloud = ichimoku(df)
    h, l = df["high"].to_numpy(), df["low"].to_numpy()
    mid = lambda j, n: (h[j - n + 1:j + 1].max() + l[j - n + 1:j + 1].min()) / 2   # noqa: E731
    t = 150
    j = t - 26
    span_a = (mid(j, 9) + mid(j, 26)) / 2
    span_b = mid(j, 52)
    assert cloud["cloud_top"].iat[t] == pytest.approx(max(span_a, span_b))
    assert cloud["cloud_bottom"].iat[t] == pytest.approx(min(span_a, span_b))
    assert bool(cloud["cloud_green"].iat[t]) == (span_a > span_b)
    c = df["close"].iat[t]
    pos = "above" if c > max(span_a, span_b) else "below" if c < min(span_a, span_b) else "inside"
    assert cloud["cloud_pos"].iat[t] == pos
    # bars after t - 26 do not change the cloud on bar t
    changed = df.copy()
    changed.iloc[j + 1:, :4] *= 3
    assert ichimoku(changed)["cloud_top"].iat[t] == pytest.approx(cloud["cloud_top"].iat[t])
    assert np.isnan(cloud["cloud_top"].iat[51 + 26 - 1]) and not np.isnan(cloud["cloud_top"].iat[51 + 26])
    assert cloud["cloud_pos"].iat[10] == ""


# ---- trendlines ----------------------------------------------------------------------------------

def test_down_trendline_known_only_after_the_pivot_length_and_breaks_once():
    n = 60
    high = np.full(n, 100.0)
    high[10], high[25] = 120.0, 110.0                 # two falling swing highs
    low, close = high - 5, high - 2
    df = pd.DataFrame({"open": close, "high": high, "low": low, "close": close},
                      index=pd.bdate_range("2024-01-01", periods=n))
    close_up = df.copy()
    close_up.loc[close_up.index[40]:, ["close", "high"]] = 115.0
    close_up["low"] = np.minimum(close_up["low"], 110.0)
    for frame_ in (df, close_up):
        tl = trendlines(frame_)
        assert tl["dl_p2_bar"].iat[29] == -1                         # pivot 25 not known at bar 29
        assert tl["dl_p2_bar"].iat[30] == 25 and tl["dl_p1_bar"].iat[30] == 10
        slope = (110 - 120) / 15
        assert tl["dl_value"].iat[35] == pytest.approx(110 + slope * 10)
    tl = trendlines(close_up)
    assert tl["trendline_break_up"].sum() == 1 and tl["trendline_break_up"].iat[40]
    # flat closes at 98: the falling line (110 - 2/3 per bar) drops under them on bar 44, once
    flat = trendlines(df)["trendline_break_up"]
    assert flat.sum() == 1 and flat.iat[44]


# ---- the setup on hand-made bars ----------------------------------------------------------------------

def bars(n=30, b=10):
    """Long view arrays: flat below the band before b, breakout on b, band green on b+1."""
    a = dict(h=np.full(n, 101.0), l=np.full(n, 99.0), c=np.full(n, 100.0), band_top=np.full(n, 102.0),
             band_bottom=np.full(n, 98.0), cloud_top=np.full(n, 101.0), green=np.zeros(n, bool),
             count=np.zeros(n, int), good=np.zeros(n, bool), tl=np.zeros(n, bool))
    a["l"][:b] = 90.0                                            # the leg starts at 90
    a["h"][b:], a["l"][b:], a["c"][b:] = 106.0, 103.0, 105.0     # above band (102) and cloud (101)
    a["green"][b + 1:] = True
    return a


def scan(a, **kw):
    kw = {"tick": 0.05, "trendline_required": False, "require_trigger": True, "start": 0, **kw}
    return band_cloud._scan(a, 1, kw.pop("tick"), kw.pop("trendline_required"), kw.pop("require_trigger"),
                            kw.pop("start"))


def pullback(a, b=10):
    a["l"][b + 2], a["c"][b + 2], a["h"][b + 2] = 102.5, 103.0, 105.0      # lower low: the pullback
    a["l"][b + 3], a["c"][b + 3], a["h"][b + 3] = 102.8, 104.5, 104.8      # H1 bull signal bar
    a["count"][b + 3], a["good"][b + 3] = 1, True


def test_breakout_pullback_h1_entry_and_stop_at_pullback_low():
    a = bars()
    pullback(a)
    a["h"][14:], a["l"][14:] = 104.5, 103.0                   # never trades above 104.85
    rows = scan(a)
    assert [r["bar"] for r in rows] == [13]
    r = rows[0]
    assert r["breakout_bar"] == 10 and r["bar_count"] == 1
    assert r["entry"] == pytest.approx(104.85)                # 1 tick above the signal bar
    assert r["stop"] == pytest.approx(102.45)                 # 1 tick below the pullback low 102.5
    risk = 104.85 - 102.45
    leg = 106.0 - 90.0                                        # leg high since b-20 minus low before b
    assert r["t3"] == pytest.approx(round((102.5 + leg) / 0.05) * 0.05)
    assert r["t3"] > 104.85 + 2 * risk and r["t3_basis"] == "MM breakout leg"


def test_close_back_inside_cancels_the_setup():
    a = bars()
    pullback(a)
    a["c"][12] = 97.5                                         # below min(band_bottom 98, cloud_top 101)
    assert scan(a) == []


def test_untriggered_h1_is_replaced_by_h2_and_a_fill_ends_the_setup():
    a = bars()
    pullback(a)
    a["h"][14], a["l"][14], a["c"][14] = 104.6, 102.2, 104.4  # below 104.85: H1 not triggered; new low
    a["count"][14], a["good"][14] = 2, True                   # H2 signal bar
    a["h"][15] = 105.5                                        # triggers the H2 order
    a["count"][16], a["good"][16] = 2, True                   # later signal bars: setup is done
    a["count"][17], a["good"][17] = 1, True
    rows = scan(a)
    assert [r["bar"] for r in rows] == [13, 14]
    assert rows[1]["bar_count"] == 2
    assert rows[1]["stop"] == pytest.approx(102.15)           # lowest low since b+1 is now 102.2


def test_needs_green_band_within_3_bars_and_a_quiet_breakout():
    a = bars()
    pullback(a)
    a["green"][:] = False
    a["green"][14:] = True                                    # turns green on b+4: too late
    assert scan(a) == []
    a = bars()
    pullback(a)
    a["c"][6] = 104.0                                         # closed above both 4 bars before b
    assert scan(a) == [] or all(r["breakout_bar"] != 10 for r in scan(a))


def test_stop_more_than_8_percent_away_is_skipped_and_trendline_filter():
    a = bars()
    pullback(a)
    a["l"][12] = 95.5                                         # pullback low 95.5: 8.9% below 104.85
    a["c"][12] = 101.5
    assert scan(a) == []
    a = bars()
    pullback(a)
    assert scan(a, trendline_required=True) == []
    a["tl"][3] = True                                         # b - 7: inside b-10..signal bar
    rows = scan(a, trendline_required=True)
    assert len(rows) == 1 and rows[0]["trendline"]


def test_short_is_the_mirror():
    df = walk(900, seed=11)
    p = prepare(df)
    sig = band_cloud.signals(p)
    shorts = sig[sig["direction"] == -1]
    assert len(shorts) and (shorts["entry"] < shorts["stop"]).all()
    longs = sig[sig["direction"] == 1]
    assert len(longs) and (longs["entry"] > longs["stop"]).all()
    assert ((longs["entry"] - longs["stop"]) / longs["entry"] <= 0.08 + 1e-9).all()


# ---- no look-ahead -----------------------------------------------------------------------------------

@pytest.mark.parametrize("ema_set", ["20-60", "40-120"])
def test_no_look_ahead(ema_set):
    df = walk(900, seed=5)
    full_p = prepare(df)
    full_f = band_cloud.features(full_p, ema_set)
    full = band_cloud.signals(full_p, full_f, ema_set=ema_set)
    assert len(full) >= 4
    for k in (400, 600, 750):
        p = prepare(df.iloc[:k])
        f = band_cloud.features(p, ema_set)
        cols = ["band_top", "band_bottom", "up_count", "cloud_top", "cloud_bottom", "dl_value", "ul_value",
                "trendline_break_up", "trendline_break_down", "mtf_up_count"]
        pd.testing.assert_frame_equal(f[cols], full_f[cols].iloc[:k])
        part = band_cloud.signals(p, f, ema_set=ema_set)
        expected = full[full["bar"] < k].reset_index(drop=True)
        pd.testing.assert_frame_equal(part, expected)


# ---- research exit X -------------------------------------------------------------------------------

def test_exit_x_leaves_at_the_next_open_after_a_close_below_the_band():
    idx = pd.bdate_range("2024-01-01", periods=8)
    df = pd.DataFrame({"open": [10, 10, 10.5, 11, 11.5, 11, 10.2, 10],
                       "high": [10.5, 10.5, 11, 11.5, 12, 11.5, 10.5, 10.5],
                       "low": [9.5, 9.5, 10, 10.5, 11, 10.5, 9.9, 9.8],
                       "close": [10, 10.2, 10.8, 11.2, 11.8, 10.6, 10, 10]}, index=idx)
    sig = pd.DataFrame([dict(bar=1, setup="x", direction=1, entry=10.55, stop=9.0, expiry=1)])
    bottom = np.array([9, 9, 9, 9, 9, 10.8, 9, 9.0])        # bar 5 closes 10.6 < 10.8
    t = band_research.simulate_x(df, sig, bottom, cost_pct=0)
    assert len(t) == 1 and t["exit_reason"].iat[0] == "band"
    assert t["r"].iat[0] == pytest.approx((10.2 - 10.55) / (10.55 - 9.0))   # out at bar 6's open


# ---- cards -----------------------------------------------------------------------------------------

def band_row(**kw):
    return candidate(setup="band_cloud_pullback_long",
                     tags="Brooks setup | discount | band breakout 6 bars ago | High 2 | trendline break | "
                          "EMA 20-60 | band green | above cloud | cloud green | MTF 18/25",
                     band_up=5, band_n=5, cloud_pos="above", cloud_green=True, mtf_up=18, mtf_n=25, **kw)


def test_band_card_why_trend_and_watch_out():
    text = cards.render_cards(frame([band_row()]), color=False)
    assert "Trend       Band green (5/5 EMAs up) | above cloud (green) | MTF 18/25 up" in text
    flat = " ".join(text.split())
    assert ("Price broke above the EMA band and the Ichimoku cloud 6 days ago, pulled back without closing "
            "back inside, and this bar turned up (High 2); the down trendline also broke") in flat
    assert "the video's author would skip this" not in flat
    no_tl = band_row()
    no_tl["tags"] = no_tl["tags"].replace("| trendline break", "| no trendline break")
    flat = " ".join(cards.render_cards(frame([no_tl]), color=False).split())
    assert "No trendline break (the video's author would skip this)" in flat
    assert "the down trendline also broke" not in flat


def test_other_setups_get_the_trend_line_and_a_cloud_warning():
    row = candidate(band_up=2, band_n=5, cloud_pos="inside", cloud_green=False, mtf_up=9, mtf_n=25)
    text = cards.render_cards(frame([row]), color=False)
    assert "Trend       Band mixed (2/5 EMAs up) | inside cloud (red) | MTF 9/25 up" in text
    assert "Below or inside the cloud" in " ".join(text.split())


# ---- scanner rows and journal ----------------------------------------------------------------------

def test_candidate_rows_and_journal_carry_the_band_tags():
    from pa_scanner import journal, ratings
    from pa_scanner.scanner import _candidate_rows
    p = prepare(walk(900, seed=5))
    band = band_cloud.features(p)
    sig = band_cloud.signals(p, band)
    live = sig[sig["direction"] == 1].tail(1).assign(orders_left=1)
    rows = _candidate_rows("TEST", p, live, 2.0, 0.05, features=ratings.stock_features(p), band=band)
    assert len(rows) == 1
    row = rows[0]
    tags = row["tags"].split(" | ")
    assert "Brooks setup" in tags and "EMA 20-60" in tags
    assert ("trendline break" in tags) != ("no trendline break" in tags)
    assert any(t.startswith("band breakout ") for t in tags) and any(t.startswith("MTF ") for t in tags)
    assert row["t3"] == pytest.approx(float(live["t3"].iat[0])) and row["t3_basis"] == live["t3_basis"].iat[0]
    assert row["band_n"] == 5 and 0 <= row["mtf_up"] <= 25 and np.isnan(row["ob_stop"])
    cands = pd.DataFrame([dict(row, disabled=False, qty=1)])
    logged = journal.signal_rows(cands, "offline", "2026-12-04")
    assert logged[0]["setup"] == "band_cloud_pullback_long"
    assert "EMA 20-60" in logged[0]["tags"] and "trendline" in logged[0]["tags"]
    assert logged[0]["setups"] == "Band + cloud breakout, pullback buy"


# ---- daily section and `pa band` ---------------------------------------------------------------------

def test_daily_band_section_lists_every_band_buy():
    from pa_scanner import daily
    rows = [band_row(symbol="AAA"), band_row(symbol="BBB", total=12), candidate(symbol="CCC")]
    lines = daily.band_section(frame(rows), "BUY", "1c. BAND + CLOUD PULLBACK BUYS", 15, False,
                               marks={"AAA": "(card above)"})
    text = "\n".join(lines)
    assert "1c. BAND + CLOUD PULLBACK BUYS (2)" in text
    assert "AAA" in text and "BBB" in text and "CCC" not in text
    aaa = next(x for x in lines if " AAA " in x)
    assert "6d ago" in aaa and "H2" in aaa and "yes" in aaa and "(card above)" in aaa
    empty = daily.band_section(frame([candidate()]), "BUY", "1c. X", 15, False)
    assert empty[-1] == "None today."


def test_pa_band_command_is_routed():
    from pa_scanner import cli
    assert "band" in cli.COMMANDS
    assert "pa band" in __import__("pa_scanner.daily", fromlist=["HELP"]).HELP
