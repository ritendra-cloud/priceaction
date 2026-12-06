"""Card output: snapshot, number format, rating labels, NSE dates, shorts hidden by default."""

from __future__ import annotations

import datetime as dt

import pandas as pd

from pa_scanner import cards
from pa_scanner.data.calendar import next_nse_session, nse_sessions_ahead
from pa_scanner.terminal import fmt_inr


def candidate(**kw):
    base = dict(symbol="JKCEMENT", setup="ma_gap_bull", side="BUY", signal_date="2026-12-04", close=5198.0,
                entry_stop=5425.05, stop_loss=5181.45, target=5912.25, t1=5668.65, t2=5912.25, t3=6056.5,
                t3_basis="MM leg", risk_pct=4.49, trend="bull", always_in=1, orders_left=3, expiry=3,
                filters="F1 F2", n_filters=2, pa=6, smc=8, ob=8, total=22,
                tags="Brooks setup | 2 filters | swing BOS up | discount | swing high beyond T1 | "
                     "in fresh bull OB (LuxAlgo internal, from break) | bear OB before T2",
                ob_stop=5124.95, stock_trades=0, stock_win_rate=float("nan"), stock_avg_r=float("nan"),
                universe_trades=2347, universe_win_rate=0.35, universe_avg_r=-0.05, score=-0.05,
                bse_rows=0, disabled=False, qty=36, qty_capped=True)
    base.update(kw)
    return base


def frame(rows):
    df = pd.DataFrame(rows)
    df.attrs.update(session="2026-12-04", scanned=478, universe_size=504, with_data=500, stale=0)
    return df


SNAPSHOT = """\
NSE PRICE ACTION WATCHLIST  |  Fri 4 Dec 2026  |  478 stocks scanned
Orders are for Mon 7 Dec. These setups are not proven to make money: use your judgment.
Capital 10,00,000  |  risk 1% (10,000) per trade

  1. JKCEMENT  BUY      Rating 22/30 (Good)
      Buy above   5,425.05    order valid until Wed 9 Dec
      Stop loss   5,181.45    -4.5%
      Targets     T1 5,668.65 (+4.5%)   T2 5,912.25 (+9.0%)   T3 6,056.50 (+11.6%)
      Quantity    36 shares   cost 1,95,302   loss at stop 8,770   (capped at 20% of capital)
      Why         First pullback to the 20 EMA after a long run up; price is in a fresh
                  bullish order block; structure broke upward.
      Watch out   A bearish order block sits before T2; needs a big move to trigger (entry
                  4.4% above the last close).

Details: --table (full table), --details (all tags and stats). Mark your decisions: journal mark SYMBOL take|skip"""


def test_card_snapshot():
    text = cards.render_cards(frame([candidate()]), color=False, capital=1_000_000, risk_pct=1.0)
    assert text == SNAPSHOT


def test_details_adds_tags_and_stats_and_hides_codes_by_default():
    plain = cards.render_cards(frame([candidate()]), color=False)
    assert "F1" not in plain and "E4" not in plain and "HIST" not in plain
    text = cards.render_cards(frame([candidate()]), color=False, details=True)
    assert "Tags        Brooks setup | 2 filters | swing BOS up" in text and "OB stop 5,124.95 (E4)" in text
    assert "Stats       FILTERS F1 F2 | N 2,347* | HIST WIN% 35%* | HIST R -0.05* |\n" in text
    assert "PA 6 SMC 8 OB 8" in text


def test_indian_number_format():
    assert fmt_inr(1_000_000, 0) == "10,00,000"
    assert fmt_inr(195301.8, 0) == "1,95,302"
    assert fmt_inr(12_345_678.9) == "1,23,45,678.90"


def test_rating_label_boundaries():
    assert [cards.rating_label(x) for x in (0, 12, 13, 17, 18, 22, 23, 30)] == \
        ["Weak", "Weak", "Fair", "Fair", "Good", "Good", "Strong", "Strong"]


def test_next_session_skips_weekend_and_nse_holiday():
    assert next_nse_session(dt.date(2026, 12, 4)) == dt.date(2026, 12, 7)          # Fri -> Mon
    assert next_nse_session(dt.date(2026, 11, 23)) == dt.date(2026, 11, 25)        # Tue 24 Nov: Guru Nanak Jayanti
    assert nse_sessions_ahead(dt.date(2026, 12, 4), 3) == dt.date(2026, 12, 9)
    assert cards.valid_text(dt.date(2026, 12, 4), 1) == "order valid Mon 7 Dec only"
    assert cards.valid_text(dt.date(2026, 12, 23), 3) == "order valid until Tue 29 Dec"  # 24, (25 holiday), 28, 29


def test_shorts_hidden_by_default_and_fo_filter(tmp_path):
    rows = [candidate(), candidate(symbol="TCS", side="SELL", setup="l2_bear", entry_stop=3000.0, stop_loss=3090.0,
                                   t1=2910.0, t2=2820.0, t3=2730.0, close=3010.0, tags="Brooks setup | premium",
                                   orders_left=1)]
    plain = cards.render_cards(frame(rows), color=False)
    assert "TCS" not in plain and "SELL" not in plain
    missing = cards.render_cards(frame(rows), color=False, shorts=True, fo=None, fo_path=tmp_path / "fo.csv")
    assert "F&O list not found" in missing and "Sell below" in missing
    assert "F&O only: an overnight short needs futures or options" in missing
    only_fo = cards.render_cards(frame(rows), color=False, shorts=True, fo={"RELIANCE"})
    assert "No sell setups today." in only_fo
    with_tcs = cards.render_cards(frame(rows), color=False, shorts=True, fo={"TCS"})
    assert "TCS  SELL" in with_tcs and "F&O only" not in with_tcs
    path = tmp_path / "fo.csv"
    path.write_text("Symbol\nTCS\nRELIANCE\n")
    assert cards.load_fo_symbols(path) == {"TCS", "RELIANCE"}
    assert cards.counts(frame(rows)) == {"BUY": 1}


def test_watch_out_rules():
    long = candidate(tags="Brooks setup | premium | bear OB before T1", risk_pct=7.9, entry_stop=100.0, close=99.5)
    assert cards.watch_out(pd.Series(long), True) == [
        "price is in the upper half of its range, buying high", "a bearish order block sits before T1"]
    clean = candidate(tags="Brooks setup | discount | room to T2", risk_pct=2.0, entry_stop=100.0, close=99.5,
                      universe=False)
    assert cards.watch_out(pd.Series(clean), True) == []
    text = cards.render_cards(frame([dict(clean, stock_trades=20, stock_avg_r=0.1, stock_win_rate=0.4)]),
                              color=False)
    assert "Watch out" not in text
