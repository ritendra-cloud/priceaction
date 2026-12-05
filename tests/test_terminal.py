"""The terminal renderer: number format, columns, sentences, colours."""

import pandas as pd

from pa_scanner.engine.setups import SETUPS
from pa_scanner.terminal import FOOTER, fmt_inr, render


def test_fmt_inr():
    assert fmt_inr(2915.05) == "2,915.05"
    assert fmt_inr(1234567.891) == "12,34,567.89"
    assert fmt_inr(123.4) == "123.40"
    assert fmt_inr(-98765432.1) == "-9,87,65,432.10"
    assert fmt_inr(1500, 0) == "1,500"
    assert fmt_inr(float("nan")) == "-"


def row(**kw):
    base = dict(symbol="RELIANCE", setup="h2_bull", side="BUY", signal_date="2026-12-04", close=2900.0,
                entry_stop=2915.05, stop_loss=2860.95, target=3023.25, t1=2969.15, t2=3023.25, t3=3120.0,
                t3_basis="MM leg", risk_pct=1.86, trend="bull", always_in=1, orders_left=1,
                stock_trades=12, stock_win_rate=0.5, stock_avg_r=0.21, universe_trades=900,
                universe_win_rate=0.38, universe_avg_r=0.04, score=0.1)
    base.update(kw)
    return base


def frame(rows, disabled=()):
    df = pd.DataFrame(rows)
    df.attrs.update(session="2026-12-04", skipped={"low_price": 3}, universe_size=500, scanned=497,
                    disabled=list(disabled))
    return df


def test_render_long_and_short():
    df = frame([row(), row(symbol="TCS", setup="l2_bear", side="SELL", close=4000.0, entry_stop=3989.95,
                           stop_loss=4050.05, t1=3929.85, t2=3869.75, t3=3700.0, t3_basis="3R",
                           stock_trades=4, orders_left=3)])
    text = render(df, "nifty500", color=False)
    assert "Data as of    : Fri 4 Dec 2026" in text
    assert "nifty500, 497 of 500 stocks scanned (skipped: 3 low price)" in text
    assert "Setups found  : 2 (1 bullish, 1 bearish)" in text
    assert ("RELIANCE  BULLISH  High 2 buy: buy above 2,915.05, stop loss 2,860.95, T1 2,969.15, "
            "T2 3,023.25, T3 3,120.00 (MM leg). Valid for the next session only.") in text
    assert "TCS  BEARISH  Low 2 sell: sell below 3,989.95, stop loss 4,050.05" in text
    assert "Valid for the next 3 sessions." in text
    assert "50%" in text and "+0.21" in text           # stock level: 12 trades
    assert "38%*" in text and "+0.04*" in text         # universe level: only 4 stock trades
    assert text.rstrip().endswith(FOOTER) and "\033[" not in text
    header = next(line for line in text.splitlines() if line.startswith("#"))
    assert header.split() == ["#", "STOCK", "SETUP", "CLOSE", "ENTRY", "STOP", "LOSS", "T1", "T2",
                              "T3", "(basis)", "RISK%", "WIN%", "EDGE"]


def test_render_colours_qty_and_top():
    rows = [row(symbol=f"S{i}", qty=1500) for i in range(5)]
    text = render(frame(rows), "nifty50", top=2, color=True, risk_pct=1)
    assert "\033[32m" in text and "QTY" in text and "1,500" in text
    assert "BULLISH (buy stop): 5, top 2 shown" in text
    assert "S1  BULLISH" in text and "S2  BULLISH" not in text


def test_render_empty_with_all_disabled():
    df = pd.DataFrame(columns=list(row()))
    df.attrs.update(session="2026-12-04", skipped={}, universe_size=50, scanned=50, disabled=list(SETUPS))
    text = render(df, "nifty50", color=False)
    assert "Setups found  : 0 (0 bullish, 0 bearish)" in text
    assert "all 12" in text and text.count("  none") == 2
