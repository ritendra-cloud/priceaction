"""`pa` compact tables (pa_scanner/tables.py), wide-stop rows, the Ichimoku cloud colour."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pytest

from pa_scanner import daily, journal, tables, zones
from pa_scanner.config import DAILY_DEFAULTS
from pa_scanner.engine import band_cloud
from pa_scanner.engine.bars import prepare
from pa_scanner.engine.ichimoku import ichimoku
from test_band_cloud import band_row, walk
from test_cards import candidate, frame
from test_zones import last

DAILY = dict(DAILY_DEFAULTS)
WATCH = dict(DAILY, view={"early": {"show_watch": True}})       # section 2 with its WATCH rows
INFO = dict(open=0, waiting=0, filled=0, t1=0, t2=0, stopped=0, closed=0, summary=None)


def early_row(symbol, stage="TRIGGER", accum=6, **kw):
    out = {"symbol": symbol, "date": "2026-12-04", "stage": stage, "pattern": "A", "pattern_name": "Base accumulation",
           "accum": accum, "footprints": ["volume_dryup", "pocket_pivot", "higher_lows"], "close": 100.0,
           "why": ["quiet base"], "skip": "", "new_flag": True, "pivot": 104.0,
           "entry": 101.05 if stage == "TRIGGER" else 104.05, "stop": 95.95, "t1": 106.15, "t2": 111.25,
           "t3": 120.0, "risk_pct": 5.0, "base_high": 104.0, "base_low": 96.0, "volx": 1.0, "base_length": 36,
           "b_depth": float("nan"), "stop_basis": "higher low", "t3_basis": "measured move", "expiry": 1,
           "rule_ok": True, "wide_sl": False, "zone_pos": 0.3, "cloud_pos": "above"}
    out.update(kw)
    return out


def result(cands, early=(), zone_symbols=("JKCEMENT",)):
    c = frame(cands)
    c.attrs["early"] = list(early)
    zrows = pd.DataFrame([zones.zone_row(s, last(close=104.0, swing=1, in_event="BOS_UP", in_bars=3))
                          for s in zone_symbols])
    return daily.DailyResult(c, zrows, dict(INFO))


def table_lines(text: str, title: str) -> list[str]:
    part = text.split(title)[1].split("\n---- ")[0].splitlines()[1:]
    return [x for x in part if x.strip()]


# ---- formatting -----------------------------------------------------------------------------------

def test_join_tags_drops_whole_tags_to_fit():
    tags = ["H2 pullback", "CHoCH up 3d", "bull OB", "discount", "room to T2"]
    assert tables.join_tags(tags, 40) == "H2 pullback, CHoCH up 3d, bull OB"       # 33; +discount = 43
    assert tables.join_tags(tags, 100) == ", ".join(tags)
    assert tables.join_tags(["a very long single tag indeed"], 10) == "a very lon"
    assert tables.join_tags([], 10) == ""


def test_prices_and_targets():
    assert tables.price(1745.0) == "1,745" and tables.price(float("nan")) == "-"     # no decimals from 1,000
    assert tables.price(999.5) == "999.50" and tables.price(31970.05) == "31,970"
    assert (tables.target(18.354), tables.target(153.45), tables.target(31970.2)) == ("18.35", "153.4", "31,970")


def test_rows_fit_140_characters_and_long_text_is_cut():
    long_tags = ("Brooks setup | confluence 3 | internal CHoCH up 12 bars ago | swing BOS up | discount band | "
                 "low swept | room to T2 | in fresh bull OB (LuxAlgo internal, from break) | premium | "
                 "bear OB before T1")
    rows = [candidate(symbol="BAJAJHLDNG", entry_stop=31970.05, stop_loss=29950.95, t1=33989.15, t2=36008.25,
                      t3=40120.0, close=31000.0, tags=long_tags, risk_pct=6.3, cloud_pos="below")]
    text = tables.render(result(rows), DAILY)
    line = table_lines(text, "1. PRICE ACTION + SMC SETUPS")[1]
    assert len(line) <= tables.LINE_WIDTH
    for cell in ("BAJAJHLDNG", " 31,000 ", " 31,970 ", " +3.1% ", "29,951", " 6.3 ", "22/30"):
        assert cell in line                                # CLOSE, ENTRY, TO ENT, SL
    reason = line.split("22/30")[1].split("wide SL")[0].strip()
    flags = "wide SL" + line.split("wide SL")[1].rstrip()
    assert len(reason) <= 26 and reason.startswith("MA gap, CHoCH up 12d")
    assert len(flags) <= 22 and flags.startswith("wide SL, premium")
    assert max(len(x) for x in text.splitlines()) <= tables.LINE_WIDTH


def test_section_order_and_band_setup_only_in_section_3():
    rows = [candidate(), band_row(symbol="SYRMA")]
    text = tables.render(result(rows), DAILY)
    heads = [x.split(" (")[0].strip("- ") for x in text.splitlines() if x.startswith("---- ")]
    assert heads == ["1. PRICE ACTION + SMC SETUPS", "2. EARLY ACCUMULATION", "3. BAND + CLOUD PULLBACKS",
                     "4. DISCOUNT ZONES, TURNING UP", "5. JOURNAL"]
    assert "SYRMA" not in "\n".join(table_lines(text, "1. PRICE ACTION"))
    band = table_lines(text, "3. BAND + CLOUD PULLBACKS")
    assert "SYRMA" in band[1] and "band+cloud break 6d, H2" in band[1]       # REASON cut at 26
    assert "17/20" in band[1]                              # 5 band + 5 above cloud + 18/25 MTF x 10 = 7.2
    assert text.split("2. EARLY ACCUMULATION (0)")[1].splitlines()[1] == "None today."
    extra = tables.render(result(rows), dict(DAILY, show_shorts=True, show_falling=True))
    assert "1b. SELL SETUPS, F&O ONLY" in extra and "4b. DISCOUNT ZONES, STILL FALLING" in extra


def test_trend_score():
    assert tables.trend_score(dict(band_up=5, band_n=5, cloud_pos="above", mtf_up=25, mtf_n=25)) == 20
    assert tables.trend_score(dict(band_up=0, band_n=5, cloud_pos="below", mtf_up=0, mtf_n=25)) == 0
    assert tables.trend_score(dict(band_up=3, band_n=5, cloud_pos="inside", mtf_up=10, mtf_n=25)) == 9


def test_also_column_lists_the_other_sections():
    rows = [candidate(symbol="JKCEMENT"), candidate(symbol="ABB", total=15)]
    early = [early_row("JKCEMENT"), early_row("XYZ")]
    text = tables.render(result(rows, early, zone_symbols=("JKCEMENT", "XYZ")), DAILY)
    s1 = table_lines(text, "1. PRICE ACTION + SMC SETUPS")
    assert s1[0].rstrip().endswith("ALSO")
    # JKCEMENT is in sections 1 and 2: one row, in section 1 (SL 4.5% < 5.0%), ALSO names section 2
    assert next(x for x in s1 if " JKCEMENT " in x).rstrip().endswith("2,4")
    assert not re.search(r"\d,\d$", next(x for x in s1 if " ABB " in x).rstrip())
    s2 = table_lines(text, "2. EARLY ACCUMULATION")
    assert not any(" JKCEMENT " in x for x in s2)
    assert next(x for x in s2 if " XYZ " in x).rstrip().endswith("4")
    s4 = table_lines(text, "4. DISCOUNT ZONES")
    assert " 1,2 " in next(x for x in s4 if " JKCEMENT " in x)                # ALSO, then the levels


def test_watch_rows_show_the_alert_marker_and_trigger_first():
    early = [early_row("WAT", "WATCH", 9, expiry=10), early_row("TRG", "TRIGGER", 3),
             early_row("TR2", "TRIGGER", 8)]
    hidden = tables.render(result([candidate()], early), DAILY)          # default: WATCH hidden
    s2 = table_lines(hidden, "2. EARLY ACCUMULATION")
    assert [x.split()[1] for x in s2[1:3]] == ["TR2", "TRG"]
    assert s2[-1] == "+ 1 WATCH row hidden (config: early.show_watch = true)"
    text = tables.render(result([candidate()], early), WATCH)
    s2 = table_lines(text, "2. EARLY ACCUMULATION")
    assert [x.split()[1] for x in s2[1:]] == ["TR2", "TRG", "WAT"]
    watch = s2[3]
    assert "104.05a" in watch and "watch: base 36d" in watch and " W9 " in watch
    assert " T8 " in s2[1] and "base 36d, pocket pivot" in s2[1] and "101.05a" not in s2[2]


def test_wide_stop_rows_are_shown_flagged_and_last():
    early = [early_row("WIDE", "TRIGGER", 9, rule_ok=False, wide_sl=True, stop=85.0, risk_pct=15.9,
                       skip="stop 15.9% below the entry (max 8%)"),
             early_row("LOW20", "WATCH", 9, rule_ok=False, stop_basis="20d low", stop=99.0, expiry=10,
                       skip="no higher low or spring low below the entry"),
             early_row("OK", "WATCH", 2, expiry=10)]
    band = [band_row(symbol="BWIDE", rule_ok=False, stop_loss=4794.0, risk_pct=11.6),
            band_row(symbol="BOK", total=10)]
    text = tables.render(result([candidate()] + band, early), WATCH)
    s2 = table_lines(text, "2. EARLY ACCUMULATION")
    # WIDE (SL 15.9% > 12%) is hidden by the level check; LOW20 (4.9%) stays, flagged, last
    assert [x.split()[1] for x in s2[1:3]] == ["OK", "LOW20"]
    assert "SL=20d low" in s2[2]
    assert s2[3] == "hidden 1 invalid row (SL too wide 1) - pa stock SYMBOL for detail"
    s3 = table_lines(text, "3. BAND + CLOUD PULLBACKS")
    assert [x.split()[1] for x in s3[1:]] == ["BOK", "BWIDE"] and "wide SL" in s3[2]


def test_colour_and_no_colour():
    early = [early_row("WAT", "WATCH", 4, expiry=10), early_row("TRG")]
    rows = [candidate(cloud_pos="inside")]
    plain = tables.render(result(rows, early), DAILY, color=False)
    assert "\033[" not in plain
    coloured = tables.render(result(rows, early), DAILY, color=True)
    assert "\033[32mJKCEMENT" in coloured and "\033[32mTRG" in coloured            # green STOCK
    assert "\033[33m" in coloured and "in cloud" in coloured                       # yellow FLAGS
    watch = next(x for x in coloured.splitlines() if "WAT" in x)
    assert watch.startswith("\033[2m")                                             # dim WATCH row


def test_csv_per_section(tmp_path):
    rows = [candidate(), candidate(symbol="ABB", total=15), band_row(symbol="SYRMA")]
    early = [early_row("TRG"), early_row("WAT", "WATCH", 4, expiry=10),
             early_row("LATE", "BROKE OUT", 5, broke_date="2026-12-03", broke_volx=2.1)]
    r = result(rows, early)
    folder = tables.write_csvs(r, dict(DAILY, rows_setups=1), tmp_path)
    assert folder == tmp_path / "2026-12-04"
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["1_setups.csv", "2_early.csv", "2_early_broke_out.csv", "3_band.csv", "4_zones.csv"]
    s1 = pd.read_csv(folder / "1_setups.csv")
    assert list(s1["stock"]) == ["JKCEMENT", "ABB"]                                # every row, not rows_setups
    assert {"entry", "sl", "sl_pct", "t1", "t2", "t3", "score", "reason", "flags", "also", "rule_ok"} <= set(s1)
    s2 = pd.read_csv(folder / "2_early.csv")
    assert list(s2["stock"]) == ["TRG", "WAT"] and list(s2["alert"]) == [False, True]
    assert pd.read_csv(folder / "4_zones.csv")["symbol"].tolist() == ["JKCEMENT"]
    assert pd.read_csv(folder / "2_early_broke_out.csv")["symbol"].tolist() == ["LATE"]
    tables.write_csvs(result([candidate()], []), DAILY, tmp_path)                 # overwritten
    assert pd.read_csv(folder / "1_setups.csv")["stock"].tolist() == ["JKCEMENT"]


# ---- engines: wide band signals, the 20-day-low stop, the journal ---------------------------------

def test_wide_band_signals_add_rows_without_changing_the_rule_ones():
    for seed in (1, 5, 9):
        p = prepare(walk(900, seed=seed))
        f = band_cloud.features(p, mtf=False)
        rule = band_cloud.signals(p, f)
        shown = band_cloud.signals(p, f, wide=True)
        assert rule["rule_ok"].all()
        ok = shown[shown["rule_ok"]].reset_index(drop=True)
        pd.testing.assert_frame_equal(ok, rule.reset_index(drop=True))
        bad = shown[~shown["rule_ok"].astype(bool)]
        assert ((bad["entry"] - bad["stop"]).abs() / bad["entry"] * 100 > band_cloud.MAX_STOP_PCT).all()


def test_no_swing_low_uses_the_20_day_low_outside_the_rule():
    from test_footprints import stage_frame
    from pa_scanner.config import FOOTPRINT_DEFAULTS
    from pa_scanner.engine.footprints import _Swings, _stages
    n = 40
    c = np.linspace(110, 100, n)                                    # falling: no higher swing low
    h, lo = c + 0.5, c - 0.5
    lo[-5] = 97.0
    A = np.zeros(n, bool)
    A[-1] = True
    fp = stage_frame(n, pattern_a=A, base_high=np.full(n, 101.0), base_low=np.full(n, 97.0))
    _stages(fp, h, lo, c, _Swings(h, 3, False), _Swings(lo, 3, True), FOOTPRINT_DEFAULTS, 0.05)
    last_row = fp.iloc[-1]
    assert last_row["stage"] == "WATCH" and last_row["stop_basis"] == "20d low"
    assert last_row["stop"] == 96.95 and last_row["skip"].startswith("no higher low")
    assert last_row["t1"] == pytest.approx(last_row["entry"] + (last_row["entry"] - 96.95))


def test_journal_keeps_rows_outside_the_rules_apart(tmp_path):
    path = tmp_path / "j.csv"
    base = {c: "" for c in journal.COLUMNS}
    rows = [dict(base, kind="signal", symbol="A", setup="band_cloud_pullback_long", signal_date="2026-12-01",
                 status="closed", r_t1="1", r_t2="2", r_t3="3", r_scaled="2", added_on="2026-12-01", rule_ok="true"),
            dict(base, kind="signal", symbol="B", setup="band_cloud_pullback_long", signal_date="2026-12-01",
                 status="closed", r_t1="-1", r_t2="-1", r_t3="-1", r_scaled="-1", added_on="2026-12-01",
                 rule_ok="false"),
            dict(base, kind="signal", symbol="C", setup="h2_bull", signal_date="2026-12-01", status="pending",
                 added_on="2026-12-01")]                                           # old row: blank = true
    journal._rewrite(rows, path)
    text = journal.report(path)
    line = lambda name: next(x for x in text.splitlines() if x.startswith(name))   # noqa: E731
    assert line("all signals").split()[2] == "1"                                   # only A closed inside the rules
    assert line("outside the rules").split()[-5] == "1"
    assert "1 outside the rules" in text
    assert journal.signal_rows(frame([candidate(rule_ok=False)]), "yahoo", "2026-12-04")[0]["rule_ok"] == "false"
    assert journal.signal_rows(frame([candidate()]), "yahoo", "2026-12-04")[0]["rule_ok"] == "true"


# ---- Ichimoku cloud colour ------------------------------------------------------------------------

def test_cloud_colour_uses_the_spans_of_26_bars_ago_and_ahead_uses_todays():
    # 120 bars falling 200 -> 100, then 20 bars rising to 160: the cloud under today was computed
    # in the fall (red), the cloud computed today (drawn ahead) is green
    close = np.r_[np.linspace(200, 100, 120), np.linspace(103, 160, 20)]
    df = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close},
                      index=pd.bdate_range("2026-01-01", periods=len(close)))
    ich = ichimoku(df)
    t = len(df) - 1
    hi, lo = df["high"].to_numpy(), df["low"].to_numpy()
    mid = lambda j, n: (hi[j - n + 1:j + 1].max() + lo[j - n + 1:j + 1].min()) / 2     # noqa: E731
    span_a = lambda j: (mid(j, 9) + mid(j, 26)) / 2                                  # noqa: E731
    assert ich["cloud_a"].iat[t] == pytest.approx(span_a(t - 26))
    assert ich["cloud_b"].iat[t] == pytest.approx(mid(t - 26, 52))
    assert ich["span_a"].iat[t] == pytest.approx(span_a(t)) and ich["span_b"].iat[t] == pytest.approx(mid(t, 52))
    assert not ich["cloud_green"].iat[t] and span_a(t - 26) < mid(t - 26, 52)        # red under today
    assert ich["ahead_green"].iat[t] and span_a(t) > mid(t, 52)                     # green ahead
    assert ich["cloud_pos"].iat[t] == "above"
    from pa_scanner.cards import trend_text
    row = dict(band_up=5, band_n=5, cloud_pos="above", cloud_green=False, cloud_ahead_green=True, mtf_up=25, mtf_n=25)
    assert "above cloud (red now, green ahead)" in trend_text(row)


def test_zero_rows_means_every_row_and_no_more_line():
    rows = [candidate(), candidate(symbol="ABB", total=15)]
    early = [early_row("TRG"), early_row("TR2", "TRIGGER", 4)]
    r = result(rows, early)
    every = tables.render(r, DAILY)                              # defaults: sections 1 and 2 in full
    assert DAILY["rows_setups"] == 0 and DAILY["rows_early"] == 0
    assert "PRICE ACTION + SMC SETUPS (2)" in every and "EARLY ACCUMULATION (2)" in every
    assert "more: output/" not in every
    one = tables.render(r, dict(DAILY, rows_setups=1, rows_early=1))
    assert "(1 of 2)" in one and "1 more: output/2026-12-04/1_setups.csv" in one
    assert "1 more: output/2026-12-04/2_early.csv" in one
