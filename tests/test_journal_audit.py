"""Journal audit (pa_scanner/journal.py): fills, expiry, R over the logged SL, invalid and
duplicate rows, the one-time re-score and the `pa journal` GROUP table before / after."""

from __future__ import annotations

import csv

import pandas as pd
import pytest

from pa_scanner import journal
from test_journal import SESSION, SIGNAL_BAR, FakeStore, bars, candidates, entry_row, walk


# ---- fills and exits ------------------------------------------------------------------------------

def test_buy_stop_never_reached_expires_after_expiry_bars_not_a_loss():
    row = entry_row(expiry="10")                                       # a WATCH-like 10-bar order
    below = [SIGNAL_BAR] + [(98, 99.5, 97, 98)] * 5
    out = journal.resolve(row, bars(below), expiry_bars=5)
    assert out["status"] == "expired" and "r_scaled" not in out and "fill" not in out
    assert journal.resolve(row, bars(below[:-1]), expiry_bars=5)["status"] == "pending"
    # its own shorter expiry still applies: 1 bar
    assert journal.resolve(entry_row(expiry="1"), bars(below[:2]), expiry_bars=5)["status"] == "expired"
    # the 6th bar would have filled it: too late with expiry_bars 5
    late = below + [(99, 101, 98.5, 100.5)]
    assert journal.resolve(row, bars(late), expiry_bars=5)["status"] == "expired"
    assert journal.resolve(row, bars(late), expiry_bars=10)["status"] == "open"


def test_gap_up_fills_at_the_open_and_gap_down_exits_at_the_open():
    df = bars([SIGNAL_BAR, (101, 102, 100.5, 101.5), (92, 93, 91, 92.5)])   # fill at the open 101 (> 100)
    out = journal.resolve(entry_row(), df)
    assert out["fill"] == "101.00"
    # next bar opens at 92, below the SL 95: out at 92, not at 95; R over the logged 100 - 95
    expected = (92 - 101 - 0.1 / 100 * 101) / 5
    for col in ("r_t1", "r_t2", "r_t3", "r_scaled"):
        assert float(out[col]) == pytest.approx(expected, abs=1e-4)
    assert expected < -1.8


def test_same_bar_entry_and_stop_is_minus_1r():
    df = bars([SIGNAL_BAR, (99, 100.5, 94.5, 96)])                     # fills at 100 and trades through 95
    out = journal.resolve(entry_row(), df)
    assert float(out["r_scaled"]) == pytest.approx(-1 - 0.1 / 5, abs=1e-4)   # costs once: 0.1 of 100 / 5


# ---- invalid and duplicate rows ---------------------------------------------------------------------

def test_mark_invalid_levels_and_duplicates_keep_the_first():
    rows = [entry_row(close="99.00"),                                          # fine, the first
            entry_row(added_on="2026-12-07", signal_date="2026-12-07", close="99.50"),   # same trade, later day
            entry_row(setup="db_bull_flag", close="99.00"),                    # same module (Brooks), same entry
            entry_row(setup="band_cloud_pullback_long", close="99.00"),        # another module: its own trade
            entry_row(symbol="DEAD", close="94.00"),                           # close below the SL
            entry_row(symbol="WIDE", close="99.00", stop="85.00", t1="115.00", t2="130.00", t3="145.00")]
    counts = journal.mark_invalid(rows)
    assert [r["invalid"] for r in rows] == ["false", "true", "true", "false", "true", "true"]
    assert rows[1]["invalid_why"] == "duplicate of 2026-12-04 h2_bull"
    assert rows[4]["invalid_why"] == "close below SL" and rows[5]["invalid_why"] == "SL too wide"
    assert counts == {"duplicate": 2, "close below SL": 1, "SL too wide": 1}
    assert [journal.module(r) for r in rows[2:4]] == ["brooks setups", "band+cloud"]


def test_record_does_not_log_invalid_levels_or_repeats(tmp_path):
    store = FakeStore({f"S{i}": walk(i) for i in range(10)})
    path = tmp_path / "j.csv"
    c = candidates()
    c.loc[2, "close"] = 97.0                                                    # S2: close below its SL 97.95
    out = journal.record(c, store, path)
    assert out["signals"] == 1 and out["skipped"] == {"duplicate": 1, "close below SL": 1}
    later = candidates()
    later["signal_date"] = pd.Timestamp("2026-12-07").date()                  # same trades, a later day
    later.attrs.update(session="2026-12-07")
    out = journal.record(later, store, path)
    assert out["signals"] == 1                                                  # S2 now valid: logged
    assert out["skipped"]["duplicate"] == 2                                     # S1 twice: already logged
    rows = [r for r in journal.read(path) if r["kind"] == "signal"]
    assert [(r["symbol"], r["added_on"]) for r in rows] == [("S1", SESSION), ("S2", "2026-12-07")]


def test_t3_is_capped_when_logged(tmp_path):
    store = FakeStore({f"S{i}": walk(i) for i in range(10)})
    path = tmp_path / "j.csv"
    c = candidates()
    c["t3"] = 140.0                                                             # 101.05 + 5 x 3.1 = 116.55
    journal.record(c, store, path)
    s1 = next(r for r in journal.read(path) if r["symbol"] == "S1")
    assert s1["t3"] == "116.55" and s1["t3_basis"] == "MM leg, capped"


# ---- the one-time audit and the report -----------------------------------------------------------------

OLD_COLUMNS = [c for c in journal.COLUMNS if c not in journal.AUDIT_COLUMNS]


def _old_file(path, rows):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OLD_COLUMNS)
        writer.writeheader()
        writer.writerows([{c: r.get(c, "") for c in OLD_COLUMNS} for r in rows])


def test_audit_once_marks_rescores_and_keeps_the_old_file(tmp_path):
    path = tmp_path / "paper_journal.csv"
    good = entry_row(symbol="GOOD", close="99.00", status="closed", r_scaled="-0.5000", fill="102.00",
                     fill_date="2026-12-07")
    dup = entry_row(symbol="GOOD", added_on="2026-12-07", signal_date="2026-12-07", close="99.00",
                    status="closed", r_scaled="-1.0200")
    dead = entry_row(symbol="DEAD", close="94.00", status="closed", r_scaled="-1.0200")
    _old_file(path, [good, dup, dead])
    df = bars([SIGNAL_BAR, (102, 104, 101, 103), (103, 120, 101, 118)])
    store = FakeStore({"GOOD": df, "DEAD": df})
    assert journal.needs_audit(path)
    journal.update(store, path)
    assert not journal.needs_audit(path)
    assert (tmp_path / journal.BEFORE_AUDIT).exists()
    rows = journal.read(path)
    assert [r["invalid"] for r in rows] == ["false", "true", "true"]
    # re-scored: fill 102 (gap), R over 100 - 95 = 5, not 102 - 95 = 7
    assert float(rows[0]["r_scaled"]) == pytest.approx(((3 + 8 + 13) / 3 - 0.102) / 5, abs=1e-4)
    report = journal.report(path)
    assert "2 invalid (kept, not counted: close below SL 1, duplicate 1)" in report
    head = next(x for x in report.splitlines() if x.startswith("GROUP"))
    assert head.split() == ["GROUP", "LOGGED", "FILLED", "CLOSED", "WIN%", "AVG", "R", "PF"]
    after = report.split("AFTER the audit")[1].split("BEFORE the audit")[0]
    before = report.split("BEFORE the audit")[1].split("DETAIL")[0]
    brooks_after = next(x for x in after.splitlines() if x.startswith("brooks setups")).split()
    brooks_before = next(x for x in before.splitlines() if x.startswith("brooks setups")).split()
    assert brooks_after[2:6] == ["1", "1", "1", "100%"]                 # LOGGED 1 FILLED 1 CLOSED 1 WIN% 100%
    assert brooks_before[2:5] == ["3", "1", "3"] and brooks_before[6] == "-0.85"   # (-0.5 - 1.02 - 1.02) / 3
    journal.update(store, path)                                         # a second run: no second audit
    assert journal.read(path)[1]["invalid"] == "true"


def test_module_groups():
    assert journal.module(entry_row(setup="smc_ob_long")) == "smc_ob"
    assert journal.module(entry_row(kind="early", setup="early_watch")) == "early WATCH"
    assert journal.module(entry_row(kind="provisional", setup="zone")) == "zones"
    assert journal.module(entry_row(kind="provisional", setup="event")) == "provisional"
    assert journal.module(entry_row(kind="random", setup="random")) == "random baseline"
