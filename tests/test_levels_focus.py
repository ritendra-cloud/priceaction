"""Level sanity check (pa_scanner/levels.py), its use in every section, the early-accumulation
stop that caused dead rows, provisional levels (DATAPATTNS / MANAKSIA cases), WATCH hiding,
de-duplication of sections 1 and 2, and TODAY'S FOCUS (pa_scanner/focus.py)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pa_scanner import config, daily, focus, levels, provisional, tables, zones
from pa_scanner.engine import footprints as fpm
from test_cards import candidate, frame
from test_curated import entry
from test_provisional import bars, feats
from test_tables import DAILY, INFO, early_row, table_lines
from test_zones import last

TICK = 0.05


# ---- 1. check_levels ------------------------------------------------------------------------------

def check(close, entry_, sl, t1=None, t2=None, t3=None, side="BUY", **cfg):
    r = abs(entry_ - sl)
    d = 1 if side == "BUY" else -1
    t1 = entry_ + d * r if t1 is None else t1
    t2 = entry_ + d * 2 * r if t2 is None else t2
    t3 = entry_ + d * 3 * r if t3 is None else t3
    return levels.check_levels(side, close, entry_, sl, t1, t2, t3, cfg or None)


def test_dead_row_close_below_sl():
    # KIRLOSENG: close 1,678, entry 1,696.05, SL 1,690
    assert check(1678.0, 1696.05, 1690.0) == (False, "close below SL")
    assert check(1690.0, 1696.05, 1690.0) == (False, "close below SL")          # at the SL: dead too
    assert check(281.35, 360.85, 284.45)[1] == "close below SL"                 # TARIL WATCH
    assert check(1700.0, 1720.0, 1690.0) == (True, "")


def test_above_entry_kept_within_1r_else_ran_past():
    assert check(102.0, 100.0, 95.0) == (True, "")                  # 2 above a 5-point R: triggered, kept
    assert check(105.0, 100.0, 95.0) == (True, "")                  # exactly 1R
    assert check(105.5, 100.0, 95.0) == (False, "ran past entry")


def test_sl_too_wide_and_the_wide_band_and_entry_too_far():
    assert check(100.0, 100.5, 87.0) == (False, "SL too wide")      # 13.4% > 12
    assert check(100.0, 100.5, 91.0) == (True, "")                  # 9.5%: kept (flagged by screen)
    assert check(100.0, 111.0, 99.5) == (False, "entry too far")    # TO ENT 11% > 10 (SL 10.4%)
    assert check(100.0, 111.0, 99.5, max_to_entry_pct=12.0) == (True, "")
    assert check(100.0, 100.5, 87.0, max_sl_pct=15.0) == (True, "")


def test_order_and_shorts_mirror():
    assert check(100.0, 101.0, 99.0, t1=100.5)[1] == "levels out of order"
    assert check(100.0, 101.0, 99.0, t3=102.5)[1] == "levels out of order"     # T3 below T2
    assert check(100.0, 101.0, -1.0)[1] == "levels out of order"
    assert check(100.0, 99.0, 101.0, side="SELL") == (True, "")
    assert check(101.5, 99.0, 101.0, side="SELL") == (False, "close above SL")
    assert levels.check_levels("BUY", 100, float("nan"), 95, 105, 110, 115) == (False, "no levels")


def test_t3_cap_and_screen_flags():
    assert levels.cap_t3("BUY", 100.0, 95.0, 140.0) == (125.0, True)            # 5R = 125
    assert levels.cap_t3("BUY", 100.0, 95.0, 120.0) == (120.0, False)
    assert levels.cap_t3("SELL", 100.0, 105.0, 60.0) == (75.0, True)
    row = dict(close=100.0, entry=100.5, sl=91.0, t1=110.0, t2=119.5, t3=200.0, flags=[])
    assert levels.screen(row) == (True, "")
    assert row["t3"] == 148.0 and row["flags"] == ["T3 capped", "wide SL"]       # 100.5 + 5 x 9.5
    assert levels.summary(["close below SL"] * 2 + ["SL too wide"]) == "close below SL 2, SL too wide 1"


def test_config_sections_are_added_and_checked(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[daily]\nuniverse = \"nifty50\"\n")
    assert config.ensure_config(path) == "added"
    text = path.read_text()
    for name in ("[levels]", "[early]", "[focus]", "[journal]", "max_t3_r = 5.0", "show_watch = false"):
        assert name in text
    assert config.load_section("levels", path) == config.LEVELS_DEFAULTS
    assert config.load_view(path)["curated_show_watch"] is True
    path.write_text(text.replace("max_sl_pct = 12.0", "max_sl_pct = 10"))
    assert config.load_section("levels", path)["max_sl_pct"] == 10.0              # int accepted for float
    path.write_text(text + "\n[focus]\n")
    with pytest.raises(Exception):
        config.load_section("focus", path)                                         # duplicate table
    path.write_text(text.replace("[focus]\n", "[focus]\nbogus = 1\n"))
    with pytest.raises(ValueError, match="Unknown settings in \\[focus\\]"):
        config.load_section("focus", path)
    config.Settings.from_toml(tmp_path / "config.toml")                            # the new tables are known


# ---- 1. the cause: an undercut swing low as the early-accumulation stop -------------------------------

def _stop(lows: list[float]):
    l = np.asarray(lows, dtype=float)
    fp = pd.DataFrame({"spring_bar": np.full(len(l), -1)})
    return fpm.stop_for(fp, fpm._Swings(l, 3, True), l, len(l) - 1, entry=20.0, tick=TICK)


def test_undercut_swing_low_is_never_the_stop():
    #       pivot low 7 at bar 3, higher pivot low 8.5 at bar 9, confirmed by bar 12
    base = [10, 9, 8.6, 7, 8.2, 9, 10, 9.5, 9, 8.5, 9, 9.5, 10, 10.5, 11]
    assert _stop(base + [10.0]) == (8.45, "higher low")         # holds: 1 tick below 8.5
    assert _stop(base + [8.2]) is None                          # today traded below 8.5: no stop there
    assert _stop(base + [8.2, 9.0]) is None                     # and it stays broken


def test_latest_early_row_has_its_stop_below_the_close():
    rng = np.random.default_rng(3)
    n = 260
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.012, n)))
    p = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close,
                      "volume": rng.uniform(5e5, 2e6, n)}, index=pd.bdate_range(end="2026-12-04", periods=n))
    fp = fpm.compute(p, None, None, fpm.config(None), TICK)
    staged = fp[fp["stage"].isin(["WATCH", "TRIGGER"])]
    lows = p["low"].to_numpy()
    for t in (fp.index.get_loc(i) for i in staged.index):          # every stop: below that bar's low
        assert fp["stop"].iat[t] < lows[t]


# ---- 2. provisional levels ------------------------------------------------------------------------

def test_swing_bos_uses_the_internal_low_not_the_swing_leg_start():
    # DATAPATTNS-like: a long swing leg from 2,126; the break today at 5,049
    highs = [4700, 4750, 4800, 4850, 4900, 4950, 4980, 5000, 5020, 5079]
    lows = [4600, 4650, 4700, 4760, 4810, 4850, 4880, 4900, 4930, 4960]
    closes = [4650, 4700, 4750, 4800, 4850, 4900, 4950, 4980, 5000, 5049]
    p = bars(highs, lows, closes)
    F = feats(p, swing_low_level=2126.0, internal_low_level=4880.0, swing_high_level=13936.0)
    lv = provisional.event_levels(p, F, None, {"events": ["swing BOS up today"], "details": {
        "swing BOS up today": {"kind": "structure", "structure": "swing", "bar": 9}}}, TICK)
    assert lv["entry"] == 5079.05 and lv["sl"] == 4879.95                      # internal low 4,880 > 10-bar low
    assert lv["sl_pct"] < 5 and lv["invalid"] == ""
    assert lv["t3"] == pytest.approx(5079.05 + 5 * 199.1) and "T3 capped" in lv["flags"]   # not 13,936
    F["internal_low_level"] = np.full(10, 5060.0)                             # above the close: broken
    lv = provisional.event_levels(p, F, None, {"events": ["swing BOS up today"], "details": {
        "swing BOS up today": {"kind": "structure", "structure": "swing", "bar": 9}}}, TICK)
    assert lv["sl"] == 4599.95 and "10-bar low" in lv["how"][2]           # how[0]: "from swing BOS up today"


def test_old_sweep_entry_is_raised_to_today_and_then_fails():
    # MANAKSIA-like: "low swept" 6 bars ago at 52.40 (high 55.80), price now 65.40
    highs = [56, 55.8, 57, 59, 61, 62, 63, 64, 65, 66.0]
    lows = [53, 52.4, 54, 56, 58, 60, 61, 62, 63, 64.5]
    closes = [54, 55, 56, 58, 60, 61, 62, 63, 64, 65.4]
    p = bars(highs, lows, closes)
    lv = provisional.event_levels(p, feats(p), None, {"events": ["low swept"], "details": {
        "low swept": {"kind": "sweep", "bar": 1}}}, TICK)
    assert lv["entry"] == 66.05                                               # not 55.85: today's high + tick
    assert lv["sl"] == 52.35 and lv["invalid"] == "SL too wide"               # 20.7%
    row = tables._provisional_row("MANAKSIA", lv, ["low swept"], 65.4, {})
    assert row["flags"] == ["no valid levels"] and np.isnan(row["entry"]) and not row.get("provisional")
    assert row["csv"]["levels_invalid"] == "SL too wide"
    flat = provisional.unflat(pd.Series(provisional.flat(lv)))
    assert flat["invalid"] == "SL too wide" and not provisional.valid(flat)
    assert "NOT SHOWN in pa: SL too wide" in "\n".join(provisional.report_lines(None, lv))


def test_zone_level_failures_show_a_dash_and_a_line():
    good = provisional.flat(dict(what="ZONE", event="discount zone turning up", entry=105.05, sl=101.95,
                                 sl_pct=2.95, t1=108.15, t2=111.25, t3=114.35, t3_basis="3R", score=9,
                                 flags=["provisional"], others=[], how=["x"], close=104.0, invalid=""))
    bad = dict(good, p_entry=116.05, p_sl=103.0, p_t1=129.1, p_t2=142.15, p_t3=155.2)   # TO ENT 11.6%
    zrows = pd.DataFrame([zones.zone_row("GOOD", {**last(close=104.0, swing=1, in_event="BOS_UP", in_bars=3),
                                                  **good}),
                          zones.zone_row("FAR", {**last(close=104.0, swing=1, in_event="BOS_UP", in_bars=3),
                                                 **bad})])
    result = daily.DailyResult(frame([candidate()]), zrows, dict(INFO))
    s4 = table_lines(tables.render(result, DAILY), "4. DISCOUNT ZONES")
    assert "105.05p" in next(x for x in s4 if " GOOD " in x)
    assert next(x for x in s4 if " FAR " in x).rstrip().endswith(" -")
    assert s4[-1] == "no valid levels on 1 row (entry too far 1) - pa stock SYMBOL for detail"


# ---- 1 + 3: hidden lines in the sections -------------------------------------------------------------

def test_invalid_rows_hidden_with_one_line_and_watch_count():
    dead = early_row("DEAD", "TRIGGER", 5, close=96.0, entry=101.05, stop=97.0)        # close below SL
    far = early_row("FAR", "TRIGGER", 5, entry=112.05, stop=99.5, t1=124.6, t2=137.15, t3=149.7)
    rows = [candidate(), candidate(symbol="WIDE", stop_loss=4700.0, t1=6150.0, t2=6875.0, t3=7600.0),
            candidate(symbol="RAN", close=6000.0)]
    early = [dead, far, early_row("OK"), early_row("W1", "WATCH", 4, expiry=10),
             early_row("W2", "WATCH", 3, expiry=10, close=90.0)]
    text = tables.render(_result(rows, early), DAILY)
    s1 = table_lines(text, "1. PRICE ACTION + SMC SETUPS")
    assert [x.split()[1] for x in s1[1:-1]] == ["JKCEMENT"]
    assert s1[-1] == "hidden 2 invalid rows (SL too wide 1, ran past entry 1) - pa stock SYMBOL for detail"
    s2 = table_lines(text, "2. EARLY ACCUMULATION")
    assert "EARLY ACCUMULATION (1)" in text and " OK " in s2[1]
    assert s2[-2] == "hidden 2 invalid rows (close below SL 1, entry too far 1) - pa stock SYMBOL for detail"
    assert s2[-1] == "+ 2 WATCH rows hidden (config: early.show_watch = true)"
    folder_rows = tables.sections(_result(rows, early), DAILY).all[2]
    assert {r["symbol"]: r["hidden"] for r in folder_rows} == {
        "DEAD": "close below SL", "FAR": "entry too far", "OK": "", "W1": "WATCH", "W2": "WATCH"}


def _result(cands, early=(), zone_symbols=(), curated_names=()):
    c = frame(cands)
    c.attrs["early"] = list(early)
    if curated_names:
        c.attrs["curated"] = {"entries": [entry(n) for n in curated_names], "summary": "", "max_rows": 0,
                              "file": "curated.csv"}
        c.attrs["eligible"] = list(curated_names)
    zrows = pd.DataFrame([zones.zone_row(s, last(close=104.0, swing=1, in_event="BOS_UP", in_bars=3))
                          for s in zone_symbols])
    return daily.DailyResult(c, zrows, dict(INFO))


# ---- 4. de-duplication ------------------------------------------------------------------------------

def test_one_row_per_stock_in_the_section_with_the_smaller_sl():
    rows = [candidate(symbol="BOTH"), candidate(symbol="TIGHT")]                  # SL 4.5%
    early = [early_row("BOTH"),                                                  # 5.0%: section 1 wins
             early_row("TIGHT", stop=99.0, t1=103.1, t2=105.15, t3=107.2)]        # 2.0%: section 2 wins
    text = tables.render(_result(rows, early), DAILY)
    s1 = table_lines(text, "1. PRICE ACTION + SMC SETUPS")
    s2 = table_lines(text, "2. EARLY ACCUMULATION")
    assert [x.split()[1] for x in s1[1:]] == ["BOTH"] and s1[1].rstrip().endswith(" 2")
    assert [x.split()[1] for x in s2[1:]] == ["TIGHT"] and s2[1].rstrip().endswith(" 1")


def test_curated_stock_only_in_section_0_with_also():
    rows = [candidate(symbol="MINE"), candidate(symbol="OTHER")]
    early = [early_row("MINE")]
    text = tables.render(_result(rows, early, zone_symbols=("MINE",), curated_names=("MINE",)), DAILY)
    for title in ("1. PRICE ACTION", "2. EARLY ACCUMULATION", "4. DISCOUNT ZONES"):
        assert "MINE" not in "\n".join(table_lines(text, title))
    s0 = text.split("0. MY CURATED STOCKS")[1].split("\n---- 1.")[0].splitlines()
    mine = next(x for x in s0 if x.split()[:2] == ["1", "MINE"])
    assert " SETUP " in mine and mine.rstrip().endswith("2,4")


# ---- 5. TODAY'S FOCUS -----------------------------------------------------------------------------

def setup(symbol, close, entry_, sl, total=20, **kw):
    r = entry_ - sl
    return candidate(symbol=symbol, close=close, entry_stop=entry_, stop_loss=sl, t1=entry_ + r, t2=entry_ + 2 * r,
                     t3=entry_ + 3 * r, risk_pct=r / entry_ * 100, total=total, **kw)


def focus_result():
    rows = [setup("NEAR", 100.0, 100.55, 97.5, total=20),          # +0.55%, SL 3.0%, 20/30
            setup("FAR", 100.0, 103.0, 100.5),                     # TO ENT 3%: out
            setup("WIDESL", 100.0, 100.5, 94.5),                   # SL 6%: out
            setup("ABOVE", 101.0, 100.5, 98.0),                    # already above the entry: out
            setup("MULTI", 100.0, 101.0, 97.0, total=10),          # + a zone row: one more module
            setup("MINE", 100.0, 100.2, 98.0, total=8)]            # curated: +2
    early = [early_row("EARLYT", "TRIGGER", 7, entry=100.8, stop=97.0, t1=104.6, t2=108.4, t3=112.2),
             early_row("WAT", "WATCH", 9, entry=100.5, stop=98.0, t1=103.0, t2=105.5, t3=108.0, expiry=10)]
    return _result(rows, early, zone_symbols=("MULTI",), curated_names=("MINE",))


def test_focus_filters_and_ranking():
    result = focus_result()
    secs = tables.sections(result, DAILY)
    picked = focus.pick(secs, tables.curated_rows(result, DAILY, secs), {"max_rows": 10})
    assert [r["symbol"] for r in picked] == ["MINE", "MULTI", "EARLYT", "NEAR"]
    mine, multi, early_t, near = picked
    assert mine["points"] == 2 and multi["points"] == 1 and early_t["score"] == pytest.approx(0.7)
    assert near["score"] == pytest.approx(20 / 30)
    assert mine["why"].startswith("curated, MA gap") and "zone" in multi["why"]
    assert early_t["why"].startswith("ACCUM 7, base 36d") and all(len(r["why"]) <= 30 for r in picked)
    assert [r["symbol"] for r in focus.pick(secs, tables.curated_rows(result, DAILY, secs), {"max_rows": 2})] == \
        ["MINE", "MULTI"]
    assert focus.pick(secs, [], {"max_rows": 10, "max_sl_pct": 3.5, "max_to_entry_pct": 0.9})[0]["symbol"] == "NEAR"


def test_focus_block_at_the_top_and_focus_only():
    text = tables.render(focus_result(), DAILY)
    lines = text.splitlines()
    assert lines[3] == focus.HEADER
    assert lines[4].startswith("Measured: picks made like this did no better than random stocks")
    assert lines[6].split() == ["#", "STOCK", "CLOSE", "ENTRY", "TO", "ENT", "SL", "SL%", "T1", "T2", "T3", "WHY"]
    assert [x.split()[1] for x in lines[7:11]] == ["MINE", "MULTI", "EARLYT", "NEAR"] and lines[11] == ""
    assert text.index("TODAY'S FOCUS") < text.index("0. MY CURATED STOCKS")
    only = tables.render(focus_result(), dict(DAILY, view={"focus": {"only": True}}))
    out = only.splitlines()
    assert out[0].startswith("NSE DAILY") and out[2] == focus.HEADER
    assert out[-1].startswith("Too early to judge") and "---- " not in only
    none = tables.render(_result([setup("FAR", 100.0, 103.0, 100.5)]), DAILY)
    assert none.splitlines()[3:5] == [focus.HEADER, "No clean setups today."]
    assert max(len(x) for x in text.splitlines()) <= tables.LINE_WIDTH
