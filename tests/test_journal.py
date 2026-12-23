"""Paper journal: recording, dedupe, outcome resolution on hand-made bars, marking, report."""

from __future__ import annotations

import csv

import numpy as np
import pandas as pd
import pytest

from pa_scanner import journal

SESSION = "2026-12-04"


def bars(rows, start="2026-12-04"):
    """rows of (open, high, low, close); the first row is the signal bar."""
    idx = pd.bdate_range(start, periods=len(rows), name="date")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).assign(volume=1e6)


def entry_row(**kw):
    row = {c: "" for c in journal.COLUMNS}
    row.update(added_on=SESSION, kind="signal", symbol="ABC", setup="h2_bull", signal_date=SESSION, side="BUY",
               entry="100.00", stop="95.00", t1="105.00", t2="110.00", t3="115.00", expiry="1", status="pending")
    row.update(kw)
    return row


SIGNAL_BAR = (99, 99.5, 97, 99)


# ---- outcome resolution ------------------------------------------------------------------

def test_gap_fill_at_open_and_all_targets():
    df = bars([SIGNAL_BAR, (102, 104, 101, 103), (103, 120, 101, 118)])
    out = journal.resolve(entry_row(), df)
    risk, cost = 100 - 95, 0.1 / 100 * 102           # R over the logged entry - SL; P&L from the fill
    assert out["status"] == "closed" and out["fill"] == "102.00" and out["fill_date"] == "2026-12-07"
    assert float(out["r_t1"]) == pytest.approx((3 - cost) / risk, abs=1e-4)
    assert float(out["r_t3"]) == pytest.approx((13 - cost) / risk, abs=1e-4)
    assert float(out["r_scaled"]) == pytest.approx(((3 + 8 + 13) / 3 - cost) / risk, abs=1e-4)
    assert out["exit_date"] == "2026-12-08"


def test_stop_wins_when_a_bar_touches_stop_and_target():
    df = bars([SIGNAL_BAR, (99, 101, 98.5, 100.5), (100, 116, 94, 100)])
    out = journal.resolve(entry_row(), df)
    for col in ("r_t1", "r_t2", "r_t3", "r_scaled"):
        assert float(out[col]) == pytest.approx(-1.02, abs=1e-4)       # -1R and 0.1% costs


def test_entry_bar_target_needs_the_close():
    # entry bar trades through T1 (106) but closes below it: not hit; next bar stops out
    df = bars([SIGNAL_BAR, (99.5, 106, 99, 104), (104, 104.5, 94.5, 95)])
    out = journal.resolve(entry_row(), df)
    assert float(out["r_t1"]) == pytest.approx(-1.02, abs=1e-4)


def test_scaling_moves_stop_to_breakeven_after_t1():
    df = bars([SIGNAL_BAR,
               (99.5, 100.5, 99, 100.2),      # fill at 100
               (100.5, 106, 99.5, 105.5),     # T1 hit (stop still 95 on this bar)
               (105, 105.5, 99.8, 100.5),     # back to the fill: breakeven stop for the rest
               (100, 100.5, 94, 94.5)])       # the plain T2 / T3 trades stop out here
    out = journal.resolve(entry_row(), df)
    assert out["status"] == "closed" and out["exit_date"] == "2026-12-10"
    assert float(out["r_scaled"]) == pytest.approx((5 / 3 - 0.1) / 5, abs=1e-4)
    assert float(out["r_t1"]) == pytest.approx(0.98, abs=1e-4)
    assert float(out["r_t2"]) == pytest.approx(-1.02, abs=1e-4)


def test_gap_through_stop_exits_at_open():
    df = bars([SIGNAL_BAR, (99.5, 100.5, 99, 100.2), (93, 94, 92, 93.5)])
    out = journal.resolve(entry_row(), df)
    assert float(out["r_t2"]) == pytest.approx((-7 - 0.1) / 5, abs=1e-4)


def test_short_mirror():
    row = entry_row(side="SELL", entry="100.00", stop="105.00", t1="95.00", t2="90.00", t3="85.00")
    df = bars([(101, 103, 100.5, 101), (99, 100.5, 98, 99), (99, 99.5, 89, 90)])
    out = journal.resolve(row, df)
    assert out["fill"] == "99.00"                                    # gapped below the entry
    assert float(out["r_t2"]) == pytest.approx((9 - 0.099) / 5, abs=1e-4)      # risk = SL - entry
    assert "r_t3" not in out                                         # T3 still open
    assert out["status"] == "open"


def test_expired_pending_and_max_hold():
    assert journal.resolve(entry_row(), bars([SIGNAL_BAR]))["status"] == "pending"
    assert journal.resolve(entry_row(), bars([SIGNAL_BAR, (98, 99, 97, 98)]))["status"] == "expired"
    assert journal.resolve(entry_row(expiry="2"), bars([SIGNAL_BAR, (98, 99, 97, 98)]))["status"] == "pending"
    # never stops or reaches a target: out at the close 30 bars after the entry bar
    flat = [SIGNAL_BAR, (99.5, 100.5, 99, 100)] + [(100, 101, 99, 100.5)] * 30
    out = journal.resolve(entry_row(), bars(flat))
    assert out["status"] == "closed"
    assert float(out["r_t3"]) == pytest.approx((0.5 - 0.1) / 5, abs=1e-4)
    assert journal.resolve(entry_row(), bars(flat[:-1]))["status"] == "open"


# ---- recording / dedupe ---------------------------------------------------------------------

class FakeStore:
    def __init__(self, frames):
        self.frames = frames

    def load(self, symbol):
        if symbol not in self.frames:
            raise FileNotFoundError(symbol)
        return self.frames[symbol]


def walk(seed, end=SESSION, n=120):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, n)))
    high, low = close * 1.01, close * 0.99
    idx = pd.bdate_range(end=end, periods=n, name="date")
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close, "volume": 1e6}, index=idx)


def candidates():
    base = dict(side="BUY", signal_date=pd.Timestamp(SESSION).date(), close=100.0, entry_stop=101.05,
                stop_loss=97.95, t1=104.15, t2=107.25, t3=110.0, t3_basis="MM leg", risk_pct=3.07, expiry=1,
                filters="F1 F4", n_filters=2, disabled=False, qty=322)
    df = pd.DataFrame([dict(base, symbol="S1", setup="h2_bull"), dict(base, symbol="S1", setup="db_bull_flag"),
                       dict(base, symbol="S2", setup="wedge_bottom", qty=np.nan)])
    df.attrs.update(session=SESSION, provider="offline", eligible=[f"S{i}" for i in range(10)])
    return df


@pytest.fixture
def store():
    frames = {}
    for i in range(10):                    # every stock closes at 100, the close the candidates log
        df = walk(i)
        df[["open", "high", "low", "close"]] *= 100 / df["close"].iloc[-1]
        frames[f"S{i}"] = df
    return FakeStore(frames)


def test_record_appends_once(tmp_path, store):
    path = tmp_path / "paper_journal.csv"
    first = journal.record(candidates(), store, path)
    # S1 h2_bull and db_bull_flag: one trade (same stock, module and entry), logged once
    assert first == {"signals": 2, "early": 0, "random": 5, "duplicates": 1, "provisional": 0, "plans": 0,
                     "skipped": {"duplicate": 1}}
    second = journal.record(candidates(), store, path)
    assert {k: second[k] for k in ("signals", "early", "random", "provisional")} == \
        {"signals": 0, "early": 0, "random": 0, "provisional": 0}
    rows = journal.read(path)
    assert len(rows) == 7 and len({journal.key(r) for r in rows}) == 7
    assert all(r["invalid"] == "false" for r in rows)
    s1 = [r for r in rows if r["symbol"] == "S1" and r["kind"] == "signal"]
    assert s1[0]["setups"] == "High 2 buy + Double bottom flag" and s1[0]["confluence"] == "2"
    assert s1[0]["qty"] == "322" and s1[0]["filters"] == "F1 F4" and s1[0]["my_take"] == ""
    random = [r for r in rows if r["kind"] == "random"]
    assert all(r["side"] == "BUY" and r["t3_basis"] == "3R" and r["expiry"] == "1" for r in random)
    for r in random:                      # entry one tick above the high, stop one tick below the low
        last = store.load(r["symbol"]).iloc[-1]
        assert float(r["entry"]) == pytest.approx(np.ceil((last.high + 0.05) / 0.05 - 1e-6) * 0.05, abs=1e-6)


def test_update_only_touches_outcome_columns(tmp_path, store):
    path = tmp_path / "paper_journal.csv"
    journal.record(candidates(), store, path)
    before = journal.read(path)
    # one more bar for S1: high above the entry -> filled
    s1 = store.frames["S1"]
    nxt = pd.DataFrame({"open": [101.0], "high": [102.0], "low": [100.5], "close": [101.5], "volume": [1e6]},
                       index=pd.DatetimeIndex([pd.Timestamp("2026-12-07")], name="date"))
    store.frames["S1"] = pd.concat([s1, nxt])
    counts = journal.update(store, path)
    after = journal.read(path)
    for b, a in zip(before, after):
        assert {c: b[c] for c in journal.ENTRY_COLUMNS} == {c: a[c] for c in journal.ENTRY_COLUMNS}
    s1_rows = [r for r in after if r["symbol"] == "S1" and r["kind"] == "signal"]
    assert len(s1_rows) == 1 and all(r["status"] == "open" and r["fill"] == "101.05" for r in s1_rows)
    assert counts["open"] >= 1


def test_mark_take_and_skip(tmp_path, store):
    path = tmp_path / "paper_journal.csv"
    journal.record(candidates(), store, path)
    assert journal.mark("s1.ns", "take", "clean H2", day=SESSION, path=path) == 1
    assert journal.mark("S2", "skip", day=SESSION, path=path) == 1
    rows = {(r["symbol"], r["setup"]): r for r in journal.read(path) if r["kind"] == "signal"}
    assert rows[("S1", "h2_bull")]["my_take"] == "take" and rows[("S1", "h2_bull")]["my_note"] == "clean H2"
    assert rows[("S2", "wedge_bottom")]["my_take"] == "skip"
    with pytest.raises(ValueError, match="latest rows were added on 2026-12-04"):
        journal.mark("S1", "take", day="2026-12-05", path=path)
    with pytest.raises(ValueError):
        journal.mark("S1", "maybe", day=SESSION, path=path)


def test_report_and_summary_line(tmp_path):
    path = tmp_path / "paper_journal.csv"
    rows = [entry_row(symbol=f"S{i}", signal_date=f"2026-12-0{1 + i % 4}", status="closed",
                      r_t1="0.98", r_t2="-1.02" if i % 2 else "1.98", r_t3="-1.02", r_scaled="0.3",
                      n_filters=str(i % 3), my_take="take" if i < 3 else "")
            for i in range(8)]
    rows += [entry_row(kind="random", setup="random", symbol="R1", status="closed", r_t1="-1.02",
                       r_t2="-1.02", r_t3="-1.02", r_scaled="-1.02")]
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=journal.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    assert journal.summary_line(path) == ("Journal: 1 days, 8 signals, 8 filled (0 still open), "
                                          "avg R +0.30 (random -1.02)")
    text = journal.report(path)
    assert "Too early: need ~100 closed trades and ~3 months" in text
    assert "Triggered     : 100% of 8" in text
    line = next(l for l in text.splitlines() if l.startswith("all signals"))
    assert line.split()[2:] == ["8", "0", "100%", "+0.30", "-"]   # t: one value per day, sd 0
    assert next(l for l in text.splitlines() if l.startswith("my take")).split()[2] == "3"
    assert "random baseline" in text and "setup: High 2 buy" in text and "filters passed: 2" in text
