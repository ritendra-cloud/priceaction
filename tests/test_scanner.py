"""Offline tests for pa_scanner.scanner."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from pa_scanner.config import Settings
from pa_scanner.data.calendar import IST
from pa_scanner.data.store import DailyStore
from pa_scanner.engine.bars import prepare
from pa_scanner.scanner import blend_score, open_candidates, position_size, scan, skip_reason


def walk(n=400, seed=0, base=100.0, volume=1e6, start="2024-01-01") -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    drift = np.repeat(rng.choice([-0.004, 0.0, 0.004], size=n // 50 + 1), 50)[:n]
    close = base * np.exp(np.cumsum(drift + rng.normal(0, 0.015, n)))
    open_ = close * np.exp(rng.normal(0, 0.008, n))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.008, n)))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.008, n)))
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": volume},
                        index=pd.bdate_range(start, periods=n, name="date"))


def settings(**kw) -> Settings:
    base = dict(min_bars=100, min_price=10, min_avg_turnover_cr=1, target_r=2.0, max_hold=20, cost_pct=0.1,
                disabled_setups=[])
    base.update(kw)
    return Settings(**base)


# ---- helpers ------------------------------------------------------------------------

def test_position_size():
    assert position_size(1_000_000, 105.0, 100.0) == 2000            # 1% of 10 lakh / 5 per share
    assert position_size(1_000_000, 100.0, 103.0, 0.5) == 1666         # short; floor
    assert position_size(1_000_000, 100.0, 100.0) == 0


def test_blend_score():
    assert blend_score(0, np.nan, 0.2) == pytest.approx(0.2)           # no history: universe only
    assert blend_score(10, 1.0, 0.0) == pytest.approx(0.5)             # w = 10/20
    assert blend_score(30, 1.0, 0.0) == pytest.approx(0.75)            # w = 30/40


def test_skip_reasons():
    s = settings(min_bars=100, min_price=50, min_avg_turnover_cr=5)
    df = walk(200)
    session = df.index[-1].date()
    assert skip_reason(df.iloc[:50], s, df.index[49].date()) == "too_few_bars"
    assert skip_reason(df, s, session + dt.timedelta(days=3)) == "stale"
    assert skip_reason(df.assign(close=df.close / 10), s, session) == "low_price"
    # 20-day average turnover: ~100 x 1e5 = 1 crore < 5 crore
    assert skip_reason(df.assign(volume=1e5), s, session) == "low_turnover"
    assert skip_reason(df, s, session) is None


def test_open_candidates_trigger_and_expiry():
    df = pd.DataFrame({"open": [10.0] * 5, "high": [11.0, 11.0, 11.0, 12.0, 10.8],
                       "low": [9.0] * 5, "close": [10.0] * 5, "volume": 1.0},
                      index=pd.bdate_range("2024-01-01", periods=5, name="date"))
    signals = pd.DataFrame([
        # bar, setup, direction, entry, stop, expiry
        (4, "today", 1, 11.05, 8.95, 1),        # on the last bar -> candidate
        (3, "triggered", 1, 10.50, 8.95, 3),    # bar 4 high 10.8 >= 10.50 -> already triggered
        (3, "expired", 1, 12.05, 8.95, 1),      # 1-bar order used up by bar 4
        (3, "waiting", 1, 12.05, 8.95, 3),      # 3-bar order, 2 bars left
        (2, "too_old", 1, 12.05, 8.95, 3),      # outside lookback 2
    ], columns=["bar", "setup", "direction", "entry", "stop", "expiry"])
    signals["date"] = df.index[signals["bar"]]

    assert open_candidates(df, signals, lookback=1)["setup"].tolist() == ["today"]
    two = open_candidates(df, signals, lookback=2)
    assert two["setup"].tolist() == ["today", "waiting"]
    assert two["orders_left"].tolist() == [1, 2]


# ---- end to end -------------------------------------------------------------------------

@pytest.fixture
def store(tmp_path):
    frames = {f"S{i}": walk(400, seed=i) for i in range(30)}
    frames["PENNY"] = walk(400, seed=99, base=5.0)
    frames["SHORT"] = walk(400, seed=98).iloc[-60:]                 # current but only 60 bars
    last = max(f.index[-1] for f in frames.values())
    frames["OLD"] = walk(400, seed=97, start="2023-01-02")          # ends months earlier
    root = tmp_path / "hist"
    (root / "equities").mkdir(parents=True)
    for name, f in frames.items():
        f.rename(columns=str.capitalize).to_parquet(root / "equities" / f"{name}.NS.parquet")
    (root / "equities" / "BROKEN.NS.parquet").write_bytes(b"not a parquet file")
    clock = lambda: dt.datetime.combine(last.date(), dt.time(18, 0), tzinfo=IST)  # noqa: E731
    return DailyStore(root=root, clock=clock), frames


def test_scan_end_to_end(store):
    daily, frames = store
    symbols = [*[f"S{i}" for i in range(30)], "PENNY", "SHORT", "OLD", "BROKEN", "MISSING"]
    candidates, trades = scan(settings(), lookback=5, update=False, symbols=symbols, store=daily,
                              capital=1_000_000)

    assert candidates.attrs["skipped"] == {
        "low_price": 1, "too_few_bars": 1, "stale": 1, "error": 1, "no_data": 1}
    assert set(trades["symbol"]) <= {f"S{i}" for i in range(30)}
    assert len(candidates) > 0 and set(candidates["symbol"]) <= {f"S{i}" for i in range(30)}

    # Backtest history never includes a signal on the last bar.
    for sym, group in trades.groupby("symbol"):
        assert (group["signal_bar"] < len(frames[sym]) - 1).all()

    # Candidate fields
    for row in candidates.itertuples():
        sign = 1 if row.side == "BUY" else -1
        risk = abs(row.entry_stop - row.stop_loss)
        assert row.target == pytest.approx(row.entry_stop + sign * 2.0 * risk)
        assert row.risk_pct == pytest.approx(risk / row.entry_stop * 100)
        assert row.trend in {"bull", "bear", "range"} and row.always_in in {-1, 0, 1}
        assert row.close == pytest.approx(frames[row.symbol]["close"].iloc[-1])
        assert row.qty == position_size(1_000_000, row.entry_stop, row.stop_loss, max_position_pct=20)
        assert row.qty * row.entry_stop <= 200_000
        assert row.score == pytest.approx(blend_score(row.stock_trades, row.stock_avg_r, row.universe_avg_r))
        # universe numbers match the trades table
        closed = trades[(trades.setup == row.setup) & (trades.exit_reason != "open")]
        assert row.universe_trades == len(closed)
        assert row.universe_avg_r == pytest.approx(closed["r"].mean())
        mine = closed[closed.symbol == row.symbol]
        assert row.stock_trades == len(mine)

    assert candidates["score"].is_monotonic_decreasing


def test_scan_respects_disabled_setups(store):
    daily, _ = store
    symbols = [f"S{i}" for i in range(30)]
    candidates, trades = scan(settings(disabled_setups=["wedge_top", "wedge_bottom"]), lookback=5,
                              update=False, symbols=symbols, store=daily)
    assert not candidates["setup"].str.startswith("wedge").any()
    assert not trades["setup"].str.startswith("wedge").any()


def test_scan_lookback_1_only_last_bar(store):
    daily, frames = store
    candidates, _ = scan(settings(), lookback=1, update=False, symbols=[f"S{i}" for i in range(30)], store=daily)
    for row in candidates.itertuples():
        assert pd.Timestamp(row.signal_date) == frames[row.symbol].index[-1]


def test_default_settings_disable_everything_and_scan_warns(store, caplog):
    daily, _ = store
    default = settings()
    default.disabled_setups = Settings().disabled_setups          # the validated default
    candidates, trades = scan(default, lookback=5, update=False, symbols=["S8", "S12"], store=daily)
    smc_only = {"smc_ob_long", "smc_ob_short",          # not part of the validation (pa_scanner/ratings.py)
                "band_cloud_pullback_long", "band_cloud_pullback_short"}     # nor engine/band_cloud.py
    assert set(candidates["setup"]) <= smc_only and set(trades["setup"]) <= smc_only
    assert "Every setup is disabled" in caplog.text


def test_tick_away_rounds_away_from_the_bar():
    from pa_scanner.scanner import tick_away
    assert tick_away(204.0137, -1) == 204.0       # long stop goes down
    assert tick_away(79.9612, +1) == 80.0         # long entry goes up
    assert tick_away(144.68, +1) == 144.70        # short stop goes up
    assert tick_away(150.95, +1) == 150.95        # already on the tick
    assert tick_away(150.95, -1) == 150.95


def test_position_cap():
    from pa_scanner.scanner import sized
    # risk-based: 1% of 10 lakh / 5 = 2,000 shares = 2,10,000 > 20% of capital
    assert sized(1_000_000, 105.0, 100.0, 1.0, 20) == (1904, True)       # floor(2,00,000 / 105)
    assert sized(1_000_000, 105.0, 100.0, 1.0, None) == (2000, False)
    assert sized(1_000_000, 100.0, 90.0, 1.0, 20) == (1000, False)       # 1,00,000 < cap
    assert sized(1_000_000, 100.0, 103.0, 1.0, 20) == (2000, True)       # short: 3,333 by risk, capped
    assert sized(1_000_000, 100.0, 95.0, 1.0, 20) == (2000, False)       # exactly the cap: not capped
    assert position_size(1_000_000, 105.0, 100.0, max_position_pct=20) == 1904


def test_skip_check_values():
    from pa_scanner.scanner import skip_check
    import datetime as dt
    s = settings(min_bars=10, min_price=50, min_avg_turnover_cr=5)
    idx = pd.bdate_range("2026-11-02", periods=20, name="date")
    df = pd.DataFrame({"open": 40.0, "high": 41.0, "low": 39.0, "close": 40.0, "volume": 1e5}, index=idx)
    last = idx[-1].date()
    assert skip_check(df, s, last) == ("low_price", 40.0, "price 40.00")
    df["close"] = 100.0                                                 # 100 x 1e5 = 1 crore
    assert skip_check(df, s, last) == ("low_turnover", 1.0, "turnover 1.00 cr")
    assert skip_check(df.iloc[:5], s, idx[4].date())[2] == "history 5 bars"
    assert skip_check(df, s, last + dt.timedelta(days=3))[0] == "stale"
