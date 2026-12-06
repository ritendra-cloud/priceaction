"""Ratings (PA + SMC + OB), smc_ob signals, E4 stop, journal rating columns."""

from __future__ import annotations

import csv

import numpy as np
import pandas as pd
import pytest

from pa_scanner import journal, ratings

NAN = float("nan")


def features(n=1, **values):
    """A hand-made feature row (arrays of length n; every bar the same unless given as a list)."""
    base = dict(
        open=99.0, high=102.0, low=99.5, close=101.0,
        swing_bias=0, last_swing_event="", last_internal_event="", bars_since_internal_event=NAN,
        zone="none", zone_half="", liquidity_sweep_low=False, liquidity_sweep_high=False,
        trailing_top=NAN, trailing_bottom=NAN, last_up_break=NAN, last_down_break=NAN,
    )
    for src in ("swing", "internal", "w"):
        for side in ("bull", "bear"):
            for k in ("top", "bottom", "age", "touches", "distance_atr"):
                base[f"{src}_{side}_ob_{k}"] = NAN
            base[f"{src}_{side}_ob_inside_now"] = False
    base.update(values)
    return {k: np.array(v if isinstance(v, list) else [v] * n, dtype=object if isinstance(v, str) else None)
            for k, v in base.items()}


def test_scores_on_a_hand_made_long():
    F = features(swing_bias=1, last_swing_event="BOS_UP", zone="discount", zone_half="discount",
                 last_internal_event="BOS_UP", bars_since_internal_event=30.0,   # agrees, but old
                 liquidity_sweep_low=True, trailing_top=130.0,
                 internal_bull_ob_top=101.5, internal_bull_ob_bottom=98.0, internal_bull_ob_distance_atr=0.0,
                 internal_bull_ob_touches=1, internal_bull_ob_age=4,
                 w_bear_ob_top=112.0, w_bear_ob_bottom=108.0)          # beyond T1 (106), before T2 (110)
    r = ratings.rate(F, 0, 1, entry=102.0, stop=98.0, fires=True, confluence=2, n_filters=5)
    assert r["pa"] == 10                                  # 4 + 2 + min(5, 4)
    assert r["smc"] == 10                                 # 3 + 3 + 1 + 2 + 2 = 11, capped
    assert r["ob"] == 8                                   # 4 near + 2 fresh + 2 from break, no room bonus
    assert r["total"] == 28
    assert r["tags"] == ("Brooks setup | confluence 2 | 4 filters | swing BOS up | discount band | low swept | "
                         "swing high beyond T1 | in fresh bull OB (LuxAlgo internal, from break) | bear OB before T2")


def test_ob_minus_three_before_t1_and_short_mirror():
    F = features(swing_bias=-1, last_internal_event="BOS_DN", bars_since_internal_event=30.0,
                 zone_half="discount", swing_bull_ob_top=97.5, swing_bull_ob_bottom=96.0)
    r = ratings.rate(F, 0, -1, entry=99.0, stop=101.0)    # short: T1 97, bull OB 96-97.5 reaches past T1
    assert r["pa"] == 0 and r["smc"] == 3 and r["ob"] == 0  # 0 - 3, floored
    assert "bull OB before T1" in r["tags"] and "discount" in r["tags"]
    room = ratings.rate(features(), 0, 1, entry=102.0, stop=98.0)
    assert room["ob"] == 2 and room["tags"] == "room to T2"


def test_wugamlo_block_counts_as_break_only_with_a_break():
    kw = dict(w_bull_ob_top=101.5, w_bull_ob_bottom=99.0, w_bull_ob_distance_atr=0.2, w_bull_ob_touches=3,
              w_bull_ob_age=[0, 0, 0, 0, 0, 0, 0, 0, 0, 1])
    no_break = features(n=10, **kw)
    assert ratings.rate(no_break, 9, 1, 102.0, 98.0)["ob"] == 4 + 2      # near, stale, no break, room
    with_break = features(n=10, last_up_break=[NAN, NAN, NAN, 3, 3, 3, 3, 3, 3, 3], **kw)
    # known at bar 8, OB candle at bar 2, an up break at bar 3 -> displacement
    assert ratings.rate(with_break, 9, 1, 102.0, 98.0)["ob"] == 4 + 2 + 2


def test_buckets():
    assert [ratings.bucket(x) for x in (0, 10, 11, 15, 16, 20, 21, 30)] == \
        ["0-10", "0-10", "11-15", "11-15", "16-20", "16-20", "21-30", "21-30"]


def test_smc_ob_long_signal_on_hand_made_bars():
    dates = pd.bdate_range("2026-01-01", periods=3, name="date")
    F = features(n=3, open=[100.0, 101.0, 100.5], high=[101.0, 102.0, 101.0], low=[99.0, 99.6, 99.2],
                 close=[99.5, 101.8, 99.4],                 # bar 1 closes up, bar 2 closes down
                 swing_bias=1, last_internal_event="BOS_UP", bars_since_internal_event=30.0,
                 zone_half="discount", trailing_top=130.0,
                 internal_bull_ob_top=100.0, internal_bull_ob_bottom=95.0, internal_bull_ob_distance_atr=0.0)
    sig = ratings.smc_ob_signals(F, dates)
    long = sig[sig.setup == "smc_ob_long"]
    assert long.bar.tolist() == [1]                       # bar 0 closes down, bar 2 closes down
    row = long.iloc[0]
    assert (row.entry, row.stop, row.expiry) == (102.05, 94.95, 1)
    risk = row.entry - row.stop
    assert row.t3 == 130.0 and row.t3_basis == "swing high" and 130 > row.entry + 2 * risk
    assert row.ob_source == "LuxAlgo internal"
    control = ratings.smc_ob_signals(F, dates, require_trigger=False)
    assert control[control.setup == "smc_ob_long"].bar.tolist() == [0, 1, 2]
    # premium half or no trend: nothing
    assert ratings.smc_ob_signals({**F, "zone_half": np.array(["premium"] * 3, dtype=object)}, dates).empty
    assert ratings.smc_ob_signals({**F, "swing_bias": np.zeros(3)}, dates).empty      # old internal BOS alone
    # swing up but the latest internal event is down: no entry
    down = {**F, "last_internal_event": np.array(["BOS_DN"] * 3, dtype=object),
            "bars_since_internal_event": np.full(3, 2.0)}
    assert ratings.smc_ob_signals(down, dates).empty
    # a recent internal BOS up counts even with the swing bias down
    recent = {**F, "swing_bias": np.full(3, -1), "bars_since_internal_event": np.full(3, 5.0)}
    assert ratings.smc_ob_signals(recent, dates)["setup"].tolist() == ["smc_ob_long"]
    # T3 falls back to 3R when the nearest level is not beyond T2
    near = ratings.smc_ob_signals({**F, "trailing_top": np.full(3, 110.0)}, dates).iloc[0]
    assert near.t3_basis == "3R" and near.t3 == pytest.approx(near.entry + 3 * (near.entry - near.stop), abs=0.051)


def test_ob_stop_for_e4():
    F = features(low=99.5, internal_bull_ob_top=100.0, internal_bull_ob_bottom=97.0,
                 w_bull_ob_top=99.8, w_bull_ob_bottom=98.0)
    assert ratings.ob_stop(F, 0, 1) == 96.95              # below the lowest OB the low sits in
    assert np.isnan(ratings.ob_stop(features(), 0, 1))


# ---- journal ------------------------------------------------------------------------------

def test_journal_rows_carry_ratings_and_old_files_get_the_new_columns(tmp_path):
    path = tmp_path / "paper_journal.csv"
    old_columns = [c for c in journal.COLUMNS if c not in journal.RATING_COLUMNS]
    old = {c: "" for c in old_columns}
    old.update(added_on="2026-12-03", kind="signal", symbol="OLD", setup="h2_bull", signal_date="2026-12-03",
               side="BUY", entry="100.00", stop="95.00", t1="105.00", t2="110.00", t3="115.00", expiry="1",
               status="pending", close="99.10")
    with path.open("w", newline="") as handle:
        w = csv.DictWriter(handle, fieldnames=old_columns)
        w.writeheader()
        w.writerow(old)
    cand = pd.DataFrame([dict(symbol="NEW", setup="smc_ob_long", side="BUY", signal_date=pd.Timestamp("2026-12-04").date(),
                              close=100.0, entry_stop=101.05, stop_loss=97.95, t1=104.15, t2=107.25, t3=110.0,
                              t3_basis="swing high", risk_pct=3.07, expiry=1, filters="F1", n_filters=1,
                              disabled=False, pa=1, smc=9, ob=8, total=18, tags="swing BOS up | discount")])
    cand.attrs.update(session="2026-12-04", provider="offline", eligible=[])
    journal.record(cand, store=None, path=path, ctx=pd.DataFrame())
    with path.open(newline="") as handle:
        assert next(csv.reader(handle)) == journal.COLUMNS
    rows = {r["symbol"]: r for r in journal.read(path)}
    assert rows["OLD"]["close"] == "99.10" and rows["OLD"]["total"] == "" and rows["OLD"]["tags"] == ""
    assert (rows["NEW"]["pa"], rows["NEW"]["smc"], rows["NEW"]["ob"], rows["NEW"]["total"]) == ("1", "9", "8", "18")
    assert rows["NEW"]["tags"] == "swing BOS up | discount" and rows["NEW"]["setups"] == "SMC OB buy"
    text = journal.report(path)
    assert "TOTAL 16-20" in text and "not rated (older rows)" in text and "SMC 7-10" in text


def test_structure_uses_the_latest_internal_event():
    assert ratings.turning("BOS_UP", 20, 1) and ratings.turning("CHOCH_UP", 0, 1)
    assert not ratings.turning("BOS_UP", 21, 1) and not ratings.turning("BOS_DN", 3, 1)
    assert ratings.structure_ok(1, "BOS_UP", 80, 1)          # swing up, internal up (old): intact
    assert not ratings.structure_ok(1, "BOS_DN", 4, 1)       # swing up, internal broke down: no
    assert ratings.structure_ok(-1, "CHOCH_UP", 4, 1)        # turning up against the swing
    assert not ratings.structure_ok(-1, "CHOCH_UP", 25, 1)   # ... but only while recent
    up_down = features(swing_bias=1, last_swing_event="BOS_UP", last_internal_event="BOS_DN",
                       bars_since_internal_event=11.0)
    r = ratings.rate(up_down, 0, 1, entry=102.0, stop=98.0)
    assert r["smc"] == 0 and "swing up but internal down" in r["tags"]
    turned = features(swing_bias=-1, last_internal_event="CHOCH_UP", bars_since_internal_event=4.0)
    r = ratings.rate(turned, 0, 1, entry=102.0, stop=98.0)
    assert r["smc"] == 3 and "internal CHoCH up 4 bars ago" in r["tags"]
