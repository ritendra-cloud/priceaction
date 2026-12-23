"""Scorecard: the vectorised simulator follows journal.resolve, controls take the market out."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pa_scanner import journal, scorecard

DAYS = pd.bdate_range("2026-01-05", periods=200, name="date")


def ohlc(rng, n=200, vol=0.02, start=100.0, drift=0.0):
    close = start * np.exp(np.cumsum(rng.normal(drift, vol, n)))
    open_ = np.r_[start, close[:-1]] * np.exp(rng.normal(0, vol / 2, n))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, vol / 2, n)))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, vol / 2, n)))
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": 1e7}, index=DAYS[:n])


def row(**kw):
    out = {c: "" for c in journal.COLUMNS}
    out.update(added_on="x", kind="signal", symbol="S0", setup="h2_bull", side="BUY", status="open", invalid="false")
    out.update(kw)
    return out


def test_simulate_many_matches_the_journal():
    rng = np.random.default_rng(7)
    horizon = 5 + journal.MAX_HOLD
    checked = 0
    for limit in (False, True):
        for _ in range(400):
            n = int(rng.integers(3, 60))                          # often cut short: trades still open
            df = ohlc(rng, n)
            d = int(rng.choice([1, -1]))
            base = float(df["close"].iat[0])
            entry = base * (1 + d * (-1 if limit else 1) * rng.uniform(0, 0.03))
            risk = base * rng.uniform(0.01, 0.06)
            t = [entry + d * risk * m for m in (1, 2, rng.uniform(2, 5))]
            expiry = int(rng.integers(1, 6))
            r = row(side="BUY" if d > 0 else "SELL", setup="plan_pb" if limit else "h2_bull",
                    signal_date=DAYS[0].date().isoformat(), entry=str(entry), stop=str(entry - d * risk),
                    t1=str(t[0]), t2=str(t[1]), t3=str(t[2]), expiry=str(expiry))
            expected = journal.resolve(r, df).get("r_now", "")
            windows = [np.r_[df[k].to_numpy()[1:horizon + 1], np.full(horizon, np.nan)][:horizon][None, :]
                       for k in scorecard.FIELDS]
            got = scorecard.simulate_many(np.array([d]), np.array([entry]), np.array([entry - d * risk]),
                                          np.array([t]), np.array([expiry]), np.array([limit]), *windows)[0]
            if expected == "":
                assert np.isnan(got)
            else:
                assert got == pytest.approx(float(expected), abs=1e-4)
                checked += 1
    assert checked > 300


class Store:
    def __init__(self, frames):
        self.frames = frames

    def load(self, symbol, full=False):
        return self.frames[symbol]


def _scored(boost: float):
    """100 stocks sharing one falling market; the journal's picks (S0-S9) get ``boost`` a day after bar 150."""
    rng = np.random.default_rng(3)
    market = rng.normal(-0.004, 0.004, 200)
    frames = {"^NSEI": ohlc(rng)}
    for i in range(100):
        extra = np.where(np.arange(200) > 150, boost if i < 10 else 0, 0)
        close = 100 * np.exp(np.cumsum(market + extra + rng.normal(0, 0.01, 200)))
        open_ = np.r_[100, close[:-1]]
        frames[f"S{i}"] = pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.005,
                                        "low": np.minimum(open_, close) * 0.995, "close": close, "volume": 1e8},
                                       index=DAYS)
    rows = []
    for bar in range(151, 160):
        for i in range(10):
            last = frames[f"S{i}"].iloc[bar]
            entry, stop = last.close * 1.001, last.close * 0.96
            r = row(symbol=f"S{i}", signal_date=DAYS[bar].date().isoformat(), close=f"{last.close:.2f}",
                    entry=f"{entry:.2f}", stop=f"{stop:.2f}", expiry="5",
                    **{f"t{k}": f"{entry + k * (entry - stop):.2f}" for k in (1, 2, 3)})
            r.update(journal.resolve(r, frames[f"S{i}"]))
            rows.append(r)
    df = pd.DataFrame(rows, columns=journal.COLUMNS).fillna("")
    df["r_now"] = pd.to_numeric(df["r_now"])
    return scorecard.add_controls(df, Store(frames), [f"S{i}" for i in range(100)], min_bars=60)


def test_a_falling_market_is_not_blamed_on_the_picks():
    x = _scored(0.0)
    x = x[x["excess"].notna()]
    assert len(x) > 40 and x["r_now"].mean() < -0.3          # every buy loses ...
    assert abs(x["excess"].mean()) < 0.15                    # ... and so do the same bets elsewhere


def test_better_picks_show_as_excess():
    x = _scored(0.012)
    assert x["excess"].mean() > 0.5


def _by_hand(until=None):
    """One trade on S0 and seven other stocks of very different volatility; S7 is illiquid."""
    rng = np.random.default_rng(11)
    frames = {"^NSEI": ohlc(rng), **{f"S{i}": ohlc(rng, vol=0.008 * (i + 1), start=100 * (i + 1)) for i in range(8)}}
    frames["S7"]["volume"] = 1.0
    if until:
        frames = {k: v.iloc[:until] for k, v in frames.items()}
    return frames


def _atr(df):
    before = df["close"].shift(1)
    spread = pd.concat([df["high"] - df["low"], (df["high"] - before).abs(), (df["low"] - before).abs()], axis=1).max(axis=1)
    return spread.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()


@pytest.mark.parametrize("bar", range(150, 160))
def test_controls_by_hand(bar):
    """Exactly the six liquid other stocks, each with the order at the same distances in ITS OWN ATR,
    traded from the bar after the signal: checked against the journal's own resolver."""
    frames = _by_hand()
    own, day = frames["S0"], DAYS[bar].date().isoformat()
    close, unit = own["close"].iloc[bar], _atr(own.iloc[30:]).iloc[bar - 30]
    at = {"entry": 0.4, "stop": -1.1, "t1": 1.9, "t2": 3.4, "t3": 4.9}

    def order(symbol, base, atr):
        return row(symbol=symbol, signal_date=day, close=f"{base:.8f}", expiry="5",
                   **{k: f"{base + x * atr:.8f}" for k, x in at.items()})
    mine = order("S0", close, unit)
    mine.update(journal.resolve(mine, own))
    mine.update(fill_date=day, r_now=0.0)               # the trade itself need not fill for this check
    df = pd.DataFrame([mine], columns=journal.COLUMNS).fillna("")
    df["r_now"] = 0.0
    got = scorecard.add_controls(df, Store(frames), list(frames)[1:], min_bars=60).iloc[0]
    expected = []
    for i in range(1, 7):
        x = frames[f"S{i}"]
        r = journal.resolve(order(f"S{i}", x["close"].iloc[bar], _atr(x.iloc[30:]).iloc[bar - 30]), x).get("r_now")
        if r not in (None, ""):
            expected.append(float(r))
    if len(expected) < scorecard.MIN_CONTROLS:
        assert np.isnan(got["control"])
    else:
        assert got["n_control"] == len(expected)
        assert got["control"] == pytest.approx(np.mean(expected), abs=2e-3)


def test_controls_stop_at_the_last_bar_of_the_trades_own_stock():
    """A stock whose bars end earlier must not be compared with controls that ran on."""
    def control(cut_all):
        frames = _by_hand(until=158 if cut_all else None)
        frames["S0"] = frames["S0"].iloc[:158]
        close = frames["S0"]["close"].iloc[150]
        r = row(symbol="S0", signal_date=DAYS[150].date().isoformat(), close=str(close), entry=str(close * 1.0001),
                stop=str(close * 0.97), t1=str(close * 1.05), t2=str(close * 1.10), t3=str(close * 1.15), expiry="5",
                fill_date="x")
        df = pd.DataFrame([r], columns=journal.COLUMNS).fillna("")
        df["r_now"] = 0.0
        return scorecard.add_controls(df, Store(frames), [f"S{i}" for i in range(8)], min_bars=60)["control"].iloc[0]
    assert control(False) == pytest.approx(control(True)) and not np.isnan(control(True))


def test_verdict_needs_trades_days_and_a_high_t():
    assert scorecard.verdict(500, 119, 200, 9.0) == "too early"
    assert scorecard.verdict(99, 120, 200, 9.0) == "too early"
    assert scorecard.verdict(500, 120, 30, 9.0) == "too early"
    assert scorecard.verdict(500, 120, 200, 5.0) == "no edge shown"          # 6 blocks: 3 is not enough
    assert scorecard.verdict(500, 120, 200, 5.6) == "better than chance"
    assert scorecard.verdict(500, 240, 400, -4.0) == "worse than chance"


def test_critical_t():
    """Two-sided 0.27% points of Student's t (published tables)."""
    for df, t in ((5, 5.51), (6, 4.90), (8, 4.28), (11, 3.85)):
        assert scorecard.critical_t(df + 1) == pytest.approx(t, abs=0.03)
    assert 3 < scorecard.critical_t(200) < 3.1


def test_luck_with_overlapping_trades_is_rarely_called_an_edge():
    """Pure noise with neighbouring days overlapping for 10 days, about as persistent as real EXCESS (stops
    end many trades early): under 1% at any one look. The first version's Newey-West t gave several %."""
    rng = np.random.default_rng(5)
    noise = rng.normal(size=(3000, 250))
    total = np.cumsum(noise, axis=1)
    held = total[:, 10:] - total[:, :-10]                             # 10-day moving sums
    days = pd.Series([d.isoformat() for d in pd.bdate_range("2026-01-01", periods=240)])
    for n in (120, 240):
        hits = 0
        for x in held[:, :n]:
            t, blocks, count = scorecard.block_stat(pd.Series(x), days[:n])
            hits += scorecard.verdict(500, count, 200, t) != "no edge shown"
        assert hits / len(held) < 0.01


def test_a_hole_in_the_store_does_not_remove_the_controls():
    frames = _by_hand()
    hole = DAYS[153]
    cut = {k: v if k in ("^NSEI", "S0") else v.drop(hole) for k, v in frames.items()}
    close = frames["S0"]["close"].iloc[150]
    r = row(symbol="S0", signal_date=DAYS[150].date().isoformat(), close=str(close), entry=str(close * 1.0001),
            stop=str(close * 0.97), t1=str(close * 1.05), t2=str(close * 1.1), t3=str(close * 1.15), expiry="5", fill_date="x")
    df = pd.DataFrame([r], columns=journal.COLUMNS).fillna("")
    df["r_now"] = 0.0
    got = scorecard.add_controls(df, Store(cut), [f"S{i}" for i in range(8)], min_bars=60).iloc[0]
    assert got["n_control"] >= scorecard.MIN_CONTROLS
