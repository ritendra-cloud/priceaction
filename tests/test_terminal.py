"""The terminal renderer: number format, merge, sort order, filters, header, colours."""

import pandas as pd

from pa_scanner.engine.setups import SETUPS
from pa_scanner.terminal import FOOTER, fmt_inr, merge_setups, render, select_rows, with_history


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
                universe_win_rate=0.38, universe_avg_r=0.04, score=0.1, disabled=False)
    base.update(kw)
    return base


def frame(rows, disabled=(), source="config"):
    df = pd.DataFrame(rows) if rows else pd.DataFrame(columns=list(row()))
    df.attrs.update(session="2026-12-04", skipped={"low_price": 3}, universe_size=500, scanned=497,
                    disabled=list(disabled), disabled_source=source, target_r=2.0)
    return df


def table_rows(text, title):
    """Data lines of the table under ``title`` (STOCK, EDGE pairs)."""
    lines = text.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith(title))
    out = []
    for line in lines[start + 3:]:
        if not line or not line.lstrip()[:1].isdigit():
            break
        out.append(line)
    return out


# ---- merge ---------------------------------------------------------------------------

def test_merge_same_stock_and_side():
    rows = with_history(pd.DataFrame([
        row(setup="db_bull_flag", entry_stop=2920.0, stop_loss=2850.0, stock_avg_r=0.10, risk_pct=2.4),
        row(setup="h2_bull", stock_avg_r=0.30),                                       # best edge
        row(setup="wedge_bottom", stock_trades=3, universe_avg_r=-0.02),               # universe edge
        row(symbol="RELIANCE", side="SELL", setup="l2_bear", stock_avg_r=0.2),         # other side
        row(symbol="TCS", setup="h2_bull"),
    ]))
    merged = merge_setups(rows).set_index(["symbol", "side"])
    assert len(merged) == 3
    rel = merged.loc[("RELIANCE", "BUY")]
    assert rel.setup_names == "High 2 buy + Double bottom flag + Wedge bottom"
    assert rel.confluence == 3
    assert (rel.entry_stop, rel.stop_loss, rel.edge) == (2915.05, 2860.95, 0.30)   # from h2_bull
    assert merged.loc[("RELIANCE", "SELL")].confluence == 1
    assert merged.loc[("TCS", "BUY")].confluence == 1


def test_render_shows_one_row_per_stock_and_side():
    df = frame([row(setup="db_bull_flag", stock_avg_r=0.10), row(setup="h2_bull", stock_avg_r=0.30)])
    text = render(df, "nifty500", color=False)
    lines = table_rows(text, "BULLISH")
    assert len(lines) == 1 and "High 2 buy + Double bottom flag" in lines[0]
    assert lines[0].split()[-3:] == ["12", "50%", "+0.30"]          # N, WIN%, EDGE of the best setup


# ---- N and universe fallback ---------------------------------------------------------

def test_n_uses_stock_only_with_10_trades():
    rows = with_history(pd.DataFrame([row(stock_trades=10), row(symbol="TCS", stock_trades=9)]))
    assert list(rows.n) == [10, 900] and list(rows.universe) == [False, True]
    assert list(rows.edge) == [0.21, 0.04]
    text = render(frame([row(stock_trades=9, universe_avg_r=0.06)]), "x", color=False)
    assert table_rows(text, "BULLISH")[0].split()[-3:] == ["900*", "38%*", "+0.06*"]


# ---- sort order ----------------------------------------------------------------------

def test_sorted_by_edge_then_confluence_then_risk():
    df = frame([
        row(symbol="LOW", stock_avg_r=0.08),
        row(symbol="TOP", stock_avg_r=0.40),
        row(symbol="TIE_RISKY", stock_avg_r=0.2, risk_pct=5.0),
        row(symbol="TIE_SAFE", stock_avg_r=0.2, risk_pct=1.0),
        row(symbol="TIE_CONF", stock_avg_r=0.2, risk_pct=9.0),
        row(symbol="TIE_CONF", setup="db_bull_flag", stock_avg_r=0.1, risk_pct=9.0),
        row(symbol="ALMOST", stock_avg_r=0.2004, risk_pct=8.0),     # shows as +0.20: a tie
    ])
    lines = table_rows(render(df, "x", color=False), "BULLISH")
    assert [l.split()[1] for l in lines] == ["TOP", "TIE_CONF", "TIE_SAFE", "TIE_RISKY", "ALMOST", "LOW"]
    edges = [float(l.split()[-1]) for l in lines]
    assert edges == sorted(edges, reverse=True)


# ---- filters -------------------------------------------------------------------------

def test_hide_weak_and_disabled_unless_all():
    df = frame([
        row(symbol="GOOD", stock_avg_r=0.06),
        row(symbol="WEAK", stock_avg_r=0.049),
        row(symbol="NEG", stock_avg_r=-0.3),
        row(symbol="OFF", setup="wedge_bottom", stock_avg_r=0.9, disabled=True),
    ], disabled=["wedge_bottom"])
    text = render(df, "x", color=False)
    assert [l.split()[1] for l in table_rows(text, "BULLISH")] == ["GOOD"]
    assert "Hidden: 2 rows with edge below 0.05, 1 rows from disabled setups (use --all to show)" in text
    assert "Disabled      : Wedge bottom (set in config.toml)" in text

    everything = render(df, "x", color=False, show_all=True)
    assert [l.split()[1] for l in table_rows(everything, "BULLISH")] == ["OFF", "GOOD", "WEAK", "NEG"]
    assert "Wedge bottom [off]" in everything and "Hidden" not in everything

    stricter = render(df, "x", color=False, min_edge=0.1)
    assert "Hidden: 3 rows with edge below 0.10" in stricter


def test_select_rows_counts_setup_rows():
    rows = with_history(pd.DataFrame([row(stock_avg_r=0.0), row(setup="db_bull_flag", stock_avg_r=0.0)]))
    shown, hidden = select_rows(rows)
    assert shown.empty and hidden == {"weak": 2, "disabled": 0}


# ---- header, details, qty, colours ---------------------------------------------------

def test_disabled_header():
    assert "Disabled      : none (validation overridden in config.toml)" in render(frame([]), "x", color=False)
    text = render(frame([], disabled=list(SETUPS), source="validation"), "x", color=False)
    assert "all 12 (failed the walk-forward check, output/validation.json)" in text
    assert text.count("  none") == 2


def test_details_sentences_only_on_request():
    df = frame([row(), row(symbol="TCS", setup="l2_bear", side="SELL", entry_stop=3989.95, stop_loss=4050.05,
                           t1=3929.85, t2=3869.75, t3=3700.0, t3_basis="3R", orders_left=3)])
    plain = render(df, "nifty500", color=False)
    assert "buy above" not in plain
    text = render(df, "nifty500", color=False, details=True)
    assert ("RELIANCE  BULLISH  High 2 buy: buy above 2,915.05, stop loss 2,860.95, T1 2,969.15, "
            "T2 3,023.25, T3 3,120.00 (MM leg). Valid for the next session only.") in text
    assert "TCS  BEARISH  Low 2 sell: sell below 3,989.95" in text and "next 3 sessions" in text
    assert text.rstrip().endswith(FOOTER) and "\033[" not in text


def test_qty_capped_colours_and_top():
    rows = [row(symbol=f"S{i}", qty=68, qty_capped=i == 0) for i in range(5)]
    text = render(frame(rows), "nifty50", top=2, color=True, risk_pct=1, max_position_pct=20)
    assert "\033[32m" in text and "QTY" in text and "68 (capped)" in text
    assert "at most 20% of capital per position" in text
    assert "BULLISH (buy stop): 5, top 2 shown" in text
    header = next(l for l in text.splitlines() if "STOCK" in l)
    assert ["CONFLUENCE", "N", "WIN%", "EDGE", "QTY"] == [w for w in header.replace("\033[32m", "")
                                                         .replace("\033[0m", "").split()
                                                         if w in {"CONFLUENCE", "N", "WIN%", "EDGE", "QTY"}]


def test_filters_line_and_skipped_listing():
    from pa_scanner.terminal import render_skipped
    df = frame([])
    df.attrs["filters"] = {"min_price": 50.0, "min_turnover_cr": 5.0, "min_bars": 250}
    assert "Filters       : price >= 50, 20d turnover >= 5 cr, history >= 250 bars" in render(df, "x", color=False)
    rows = [dict(symbol=f"T{i}", reason="low_turnover", value=i / 10, detail=f"turnover {i / 10:.1f} cr")
            for i in range(35)]
    rows.append(dict(symbol="NEW.NS", reason="too_few_bars", value=57.0, detail="history 57 bars, listed 2026-09-10"))
    text = render_skipped(rows, limit=30, csv_path="output/skipped_2026-12-04.csv")
    assert text.startswith("SKIPPED: 36 symbols (full list: output/skipped_2026-12-04.csv)")
    assert "Short history: 1\n  NEW  history 57 bars, listed 2026-09-10" in text
    assert "Low turnover: 35\n  T34  turnover 3.4 cr" in text            # closest to passing first
    assert "  +5 more" in text and "T4 " not in text
