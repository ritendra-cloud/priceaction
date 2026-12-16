"""Provisional levels for ZONE and EVENT rows (pa_scanner/provisional.py), how sections 0 and 4
show them, the journal's kind "provisional", and the CLOSE / TO ENT columns."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pa_scanner import daily, journal, provisional, tables, zones
from test_curated import DAILY, section0, section0_result
from test_zones import last

TICK = 0.05


def bars(highs, lows, closes=None) -> pd.DataFrame:
    n = len(highs)
    closes = closes or [(h + l) / 2 for h, l in zip(highs, lows)]
    idx = pd.bdate_range(end="2026-12-04", periods=n)
    return pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes}, index=idx, dtype=float)


def feats(p: pd.DataFrame, **cols) -> dict:
    n = len(p)
    F = {"close": p["close"].to_numpy(float), "high": p["high"].to_numpy(float), "low": p["low"].to_numpy(float)}
    for k, v in cols.items():
        F[k] = np.full(n, v, dtype=float) if np.isscalar(v) else np.asarray(v, dtype=float)
    return F


# 10 bars; today (bar 9): high 110, low 104, close 108
HIGHS = [105, 106, 104, 103, 104, 105, 106, 112, 108, 110]
LOWS = [99, 100, 98, 97, 98, 99, 100, 103, 102, 104]
CLOSES = [102, 103, 101, 100, 101, 102, 103, 106, 105, 108]


def candidate(tag, d, band=None, **cols):
    p = bars(HIGHS, LOWS, CLOSES)
    return provisional.event_candidate(tag, d, p, feats(p, **cols), band, TICK)


# ---- each event type -------------------------------------------------------------------------------

def test_tapped_bull_ob():
    c = candidate("tapped bull OB", {"kind": "ob", "bar": 9, "ob_top": 104.0, "ob_bottom": 101.02,
                                     "ob_source": "swing bull OB"})
    assert (c["entry"], c["sl"]) == (110.05, 100.95)          # high + tick; bottom - tick rounded down
    assert c["how"][1] == "SL 100.95 = OB bottom 101.02 - tick (swing bull OB)"


def test_choch_up_uses_the_break_bar_high_and_its_pivot_low():
    lows = np.full(10, np.nan)
    lows[7] = 97.0                                             # the pivot the break started from
    c = candidate("CHoCH up today", {"kind": "structure", "structure": "internal", "bar": 7},
                  internal_low_level=lows)
    assert (c["entry"], c["sl"]) == (112.05, 96.95)           # break bar high 112 > today's 110
    assert c["how"][0] == "ENTRY 112.05 = the break bar's high 112.00 + tick"
    c = candidate("CHoCH up today", {"kind": "structure", "structure": "internal", "bar": 9},
                  internal_low_level=np.r_[lows[:9], 97.0])
    assert c["entry"] == 110.05 and "today's high" in c["how"][0]
    # swing: no internal swing low known -> the 10-bar low 97 (below the close 108)
    c = candidate("CHoCH up today", {"kind": "structure", "structure": "swing", "bar": 9})
    assert (c["entry"], c["sl"]) == (110.05, 96.95) and "10-bar low 97.00" in c["how"][1]


def test_band_green_takes_the_lower_of_band_bottom_and_5_bar_low():
    band = pd.DataFrame({"band_bottom": [101.0] * 10})
    c = candidate("band green", {"kind": "band", "bar": 9}, band=band)
    assert (c["entry"], c["sl"]) == (110.05, 98.95)           # 5-bar low 99 below the band bottom 101
    assert c["how"][1] == "SL 98.95 = 5-bar low 99.00 (the lower) - tick"
    band["band_bottom"] = 98.5
    c = candidate("band green", {"kind": "band", "bar": 9}, band=band)
    assert c["sl"] == 98.45 and "band bottom 98.50" in c["how"][1]


def test_cloud_breakout():
    c = candidate("cloud breakout", {"kind": "cloud", "bar": 9, "cloud_top": 106.0})
    assert (c["entry"], c["sl"]) == (110.05, 103.95)          # min(cloud top 106, bar low 104) - tick
    assert "breakout bar low 104.00" in c["how"][1]
    c = candidate("cloud breakout", {"kind": "cloud", "bar": 9, "cloud_top": 103.5})
    assert c["sl"] == 103.45 and "cloud top 103.50" in c["how"][1]


def test_eql_swept_uses_the_sweep_bar():
    c = candidate("EQL swept", {"kind": "sweep", "bar": 8, "level": 101.0})
    # the sweep bar's high 108 is below today's high 110: the entry is today's high + tick
    assert (c["entry"], c["sl"]) == (110.05, 101.95)
    assert c["how"] == ["ENTRY 110.05 = today's high 110.00 + tick (the rule gave 108.05, below it)",
                        "SL 101.95 = sweep low 102.00 - tick"]


def test_tightest_valid_sl_wins_and_the_rest_go_to_reason():
    p = bars(HIGHS, LOWS, CLOSES)
    happened = {"events": ["tapped bull OB", "cloud breakout", "EQL swept"],
                "details": {"tapped bull OB": {"kind": "ob", "bar": 9, "ob_bottom": 95.0},
                            "cloud breakout": {"kind": "cloud", "bar": 9, "cloud_top": 106.0},
                            "EQL swept": {"kind": "sweep", "bar": 8}}}
    lv = provisional.event_levels(p, feats(p), None, happened, TICK)
    # SL%: OB (110.05-94.95)/110.05 = 13.7 (too wide); cloud 5.5; sweep (110.05-101.95)/110.05 = 7.4
    assert lv["event"] == "cloud breakout" and lv["others"] == ["tapped bull OB", "EQL swept"]
    assert lv["how"][0] == "from cloud breakout" and lv["flags"] == ["provisional"]
    assert lv["what"] == "EVENT" and lv["close"] == 108.0 and lv["invalid"] == ""
    happened["details"]["tapped bull OB"]["ob_bottom"] = 111.0           # SL above the entry: no levels
    happened["events"] = ["tapped bull OB", "EQL swept"]
    lv = provisional.event_levels(p, feats(p), None, happened, TICK)
    assert lv["event"] == "EQL swept" and lv["others"] == ["tapped bull OB"]
    assert provisional.event_levels(p, feats(p), None, {"events": ["tapped bull OB"], "details": {
        "tapped bull OB": {"kind": "ob", "bar": 9, "ob_bottom": 111.0}}}, TICK) is None


# ---- ZONE ------------------------------------------------------------------------------------------

def test_zone_sl_is_the_higher_of_range_bottom_and_10_bar_low_below_the_entry():
    p = bars(HIGHS, LOWS, CLOSES)
    lv = provisional.zone_levels(p, feats(p, trailing_bottom=95.0, trailing_top=140.0), TICK)
    assert lv["entry"] == 112.05                                         # 3-bar high 112 + tick
    assert lv["sl"] == 96.95                                             # 10-bar low 97 > range bottom 95
    assert lv["how"][1] == "SL 96.95 = 10-bar low 97.00 - tick (the higher of it and the range bottom 95.00)"
    lv = provisional.zone_levels(p, feats(p, trailing_bottom=98.32, trailing_top=140.0), TICK)
    assert lv["sl"] == 98.25 and lv["how"][1].startswith("SL 98.25 = range bottom 98.32 - tick")
    lv = provisional.zone_levels(p, feats(p, trailing_bottom=120.0, trailing_top=140.0), TICK)
    assert lv["sl"] == 96.95                                             # range bottom above the entry: skipped
    assert lv["what"] == "ZONE" and lv["event"] == "discount zone turning up"


# ---- targets ---------------------------------------------------------------------------------------

def test_t3_basis():
    p = bars(HIGHS, LOWS, CLOSES)
    F = feats(p)
    t1, t2, t3, basis = provisional.targets(F, 9, 100.0, 95.0, TICK)
    assert (t1, t2, t3, basis) == (105.0, 110.0, 115.0, "3R")
    assert provisional.targets(F, 9, 100.0, 95.0, TICK, eq=120.0)[2:] == (120.0, "equilibrium 120.00")
    assert provisional.targets(F, 9, 100.0, 95.0, TICK, eq=108.0)[3] == "3R"        # not beyond T2
    F["w_bear_ob_bottom"] = np.full(10, 113.0)
    F["swing_high_level"] = np.full(10, 125.0)
    assert provisional.targets(F, 9, 100.0, 95.0, TICK, eq=120.0)[2:] == (113.0, "bear OB bottom 113.00")
    F["w_bear_ob_bottom"] = np.full(10, np.nan)
    assert provisional.targets(F, 9, 100.0, 95.0, TICK)[2:] == (125.0, "swing high 125.00")


def test_flags_wide_sl_and_gap():
    p = bars(HIGHS, LOWS, [102, 103, 101, 100, 101, 102, 103, 106, 105, 104])
    lv = provisional.event_levels(p, feats(p), None, {"events": ["tapped bull OB"], "details": {
        "tapped bull OB": {"kind": "ob", "bar": 9, "ob_bottom": 90.0}}}, TICK)
    assert lv["flags"] == ["provisional", "wide SL", "gap>3%"]          # SL 18%, entry 5.8% above 104


# ---- sections 0 and 4 ------------------------------------------------------------------------------

def levels(what="EVENT", entry=110.05, sl=103.95, close=108.0, score=14, event="cloud breakout", others=()):
    return dict(what=what, event=event, entry=entry, sl=sl, sl_pct=(entry - sl) / entry * 100, t1=116.15,
                t2=122.25, t3=128.35, t3_basis="3R", score=score, flags=["provisional"], others=list(others),
                how=[f"from {event}", "ENTRY ...", "SL ...", "T1 ..."], close=close)


def provisional_result():
    result = section0_result()
    c = result.candidates
    ev = c.attrs["curated_events"]["FFF"]
    ev["levels"] = levels(others=["CHoCH up today"])
    zl = levels("ZONE", entry=103.05, sl=96.95, close=104.0, score=9, event="discount zone turning up")
    zrows = pd.DataFrame([zones.zone_row(s, {**last(close=104.0, swing=1, in_event="BOS_UP", in_bars=3),
                                             **provisional.flat(zl)}) for s in ("EEE", "AAA", "ZZZ")])
    return daily.DailyResult(c, zrows, result.journal)


def test_p_marker_score_and_first_flag_in_section_0():
    result = provisional_result()
    rows = {r["symbol"]: r for r in tables.curated_rows(result, DAILY)}
    fff, eee = rows["FFF"], rows["EEE"]
    assert fff["score"] == "14p" and fff["flags"][0] == "provisional" and fff["provisional"]
    assert fff["reason"] == ["cloud breakout", "CHoCH up today"]
    assert eee["flags"] == ["provisional", "above entry", "BSE"] and eee["score"] == "9p"   # close 104 > 103.05
    text = tables.render(result, DAILY)
    table = {x.split()[1]: x for x in section0(text) if x.split() and x.split()[0].isdigit()}
    assert " 110.05p " in table["FFF"] and " 14p " in table["FFF"] and "provisional" in table["FFF"]
    assert " 103.05p " in table["EEE"] and " 9p " in table["EEE"]
    assert " 100.00 " in table["FFF"] and " +10.1% " in table["FFF"]    # CLOSE, TO ENT (110.05 / 100)
    assert " 104.00 " in table["EEE"] and " -0.9% " in table["EEE"]      # FLAGS 22: "above entry" cut here
    assert max(len(x) for x in text.splitlines()) <= tables.LINE_WIDTH


def test_section_4_shows_the_levels_with_p():
    text = tables.render(provisional_result(), DAILY)
    s4 = text.split("4. DISCOUNT ZONES")[1].split("\n---- ")[0].splitlines()
    head = next(x for x in s4 if x.lstrip().startswith("#"))
    assert head.split()[-6:] == ["ENTRY", "SL", "SL%", "T1", "T2", "T3"]
    assert not any(" EEE" in x for x in s4)                              # curated: section 0 only
    zzz = next(x for x in s4 if " ZZZ" in x)                              # not curated: shown here
    assert "103.05p" in zzz and " 96.95 " in zzz and " 5.9 " in zzz
    s4 = tables.render(section0_result(), DAILY).split("4. DISCOUNT ZONES")[1].split("\n---- ")[0]
    assert "AAA" not in s4 and "None today." in s4                       # both zone stocks are curated


def test_close_and_to_ent_columns_in_sections_1_to_3():
    text = tables.render(provisional_result(), DAILY)
    for title in ("1. PRICE ACTION + SMC SETUPS", "2. EARLY ACCUMULATION", "3. BAND + CLOUD PULLBACKS"):
        if title not in text:
            continue
        part = text.split(title)[1].split("\n---- ")[0].splitlines()
        if "None today." in part:
            continue
        head = next(x for x in part if x.lstrip().startswith("#")).split()
        assert head[:5] == ["#", "STOCK", "CLOSE", "ENTRY", "TO"] and head[5] == "ENT"
    assert tables.price(1234.6) == "1,235" and tables.price(999.5) == "999.50"
    assert tables.to_entry(102.0, 100.0) == pytest.approx(2.0)


# ---- journal -------------------------------------------------------------------------------------------

def test_journal_kind_provisional_apart_from_every_statistic(tmp_path, monkeypatch):
    result = provisional_result()
    c = result.candidates
    c.attrs.update(session="2026-12-04", provider="offline")
    rows = journal.provisional_rows(result.zone_rows, c)
    assert {(r["symbol"], r["setup"]) for r in rows} >= {("FFF", "event"), ("EEE", "zone")}
    fff = next(r for r in rows if r["symbol"] == "FFF")
    assert fff["kind"] == "provisional" and fff["entry"] == "110.05" and fff["stop"] == "103.95"
    assert fff["setups"] == "cloud breakout + CHoCH up today" and fff["total"] == "14"
    assert fff["tags"].startswith("provisional | from cloud breakout")
    path = tmp_path / "j.csv"
    journal._append(rows, path)
    assert len(journal.read(path)) == len(rows)
    report = journal.report(path)
    assert "Signals       : 0  (" in report and f"{len(rows)} provisional levels kept apart" in report
    assert "0 outside the rules" in report
    assert "provisional: ZONE (not validated)" in report and "provisional: EVENT (not validated)" in report
    assert "0 signals" in journal.summary_line(path)


def test_record_adds_provisional_rows_once(tmp_path):
    from test_journal import FakeStore, candidates, walk
    store = FakeStore({f"S{i}": walk(i) for i in range(10)})
    path = tmp_path / "j.csv"
    prov = [dict(journal.provisional_rows(None, _with_events())[0])]
    first = journal.record(candidates(), store, path, provisional=prov)
    assert first["provisional"] == 1 and first["signals"] == 2              # S1's two setups: one trade
    assert journal.record(candidates(), store, path, provisional=prov)["provisional"] == 0
    kinds = [r["kind"] for r in journal.read(path)]
    assert kinds.count("provisional") == 1


def _with_events():
    from test_journal import candidates
    c = candidates()
    c.attrs["curated_events"] = {"S1": {"events": ["cloud breakout"], "levels": levels()}}
    return c


# ---- pa stock ------------------------------------------------------------------------------------

def test_report_lines_show_how_each_level_was_derived():
    p = bars(HIGHS, LOWS, CLOSES)
    lv = provisional.event_levels(p, feats(p), None, {"events": ["tapped bull OB"], "details": {
        "tapped bull OB": {"kind": "ob", "bar": 9, "ob_bottom": 101.02, "ob_source": "swing bull OB"}}}, TICK)
    lines = provisional.report_lines(None, lv)
    assert lines[0].startswith("Provisional levels (not a validated setup")
    text = "\n".join(lines)
    assert "EVENT entry 110.05p, SL 100.95" in text
    assert "SL 100.95 = OB bottom 101.02 - tick (swing bull OB)" in text
    assert "T3 " in text and "3R" in text
    assert provisional.report_lines(None, None) == []
