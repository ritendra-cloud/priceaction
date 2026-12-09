"""Offline tests for the HTML report and the command line."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import pa_scanner.cards as cards
import pa_scanner.cli as cli
import pa_scanner.scanner as scanner_mod
from pa_scanner.data.calendar import latest_completed_session, previous_nse_session
from pa_scanner.report import write_report

SYMBOLS = [f"S{i}" for i in range(30)]


def recent_sessions(n: int) -> pd.DatetimeIndex:
    day = latest_completed_session()
    days = [day]
    while len(days) < n:
        day = previous_nse_session(day)
        days.append(day)
    return pd.DatetimeIndex(sorted(days), name="date")


def walk(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    drift = np.repeat(rng.choice([-0.004, 0.0, 0.004], size=n // 50 + 1), 50)[:n]
    close = 100 * np.exp(np.cumsum(drift + rng.normal(0, 0.015, n)))
    open_ = close * np.exp(rng.normal(0, 0.008, n))
    high = np.maximum(open_, close) * np.exp(np.abs(rng.normal(0, 0.008, n)))
    low = np.minimum(open_, close) * np.exp(-np.abs(rng.normal(0, 0.008, n)))
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": 1e6},
                        index=recent_sessions(n))


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "hist" / "equities"
    root.mkdir(parents=True)
    for i, sym in enumerate(SYMBOLS):
        walk(400, i).to_parquet(root / f"{sym}.NS.parquet")
    config = tmp_path / "config.toml"
    config.write_text(f'store_root = "{tmp_path / "hist"}"\nmin_bars = 100\nmin_price = 10\n'
                      'min_avg_turnover_cr = 1\ndisabled_setups = []\n')
    monkeypatch.setattr(scanner_mod, "load_universe", lambda name: list(SYMBOLS))
    monkeypatch.setattr(cli, "load_universe", lambda name: list(SYMBOLS))
    return tmp_path, config


def test_default_command_is_scan(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "cmd_scan", lambda args: seen.setdefault("args", args))
    cli.main(["--lookback", "3"])
    assert seen["args"].command == "scan" and seen["args"].lookback == 3
    assert seen["args"].provider == "yahoo"


def test_scan_prints_and_writes_only_the_journal_by_default(project, capsys):
    tmp, config = project
    out = tmp / "out"
    text = cli.main(["scan", "--provider", "offline", "--config", str(config), "--out", str(out),
                     "--lookback", "5", "--capital", "1000000", "--all", "--table", "--shorts"])
    printed = capsys.readouterr().out
    assert text in printed and "\033[" not in printed            # not a TTY -> no colours
    assert "BULLISH (buy stop)" in printed and "BEARISH (sell stop)" in printed
    assert "CONFLUENCE" in printed and "STOP LOSS" in printed and "Not investment advice." in printed
    assert "Hidden:" not in printed and "WATCHLIST" in printed
    assert [f.name for f in out.iterdir()] == ["paper_journal.csv"]     # only the journal


def test_scan_csv_and_html_on_request(project, capsys):
    tmp, config = project
    out = tmp / "out"
    cli.main(["scan", "--provider", "offline", "--config", str(config), "--out", str(out),
              "--lookback", "5", "--capital", "1000000", "--target-r", "1.5", "--csv", "--html"])
    folder = out / latest_completed_session().isoformat()
    candidates = pd.read_csv(folder / "candidates.csv")
    trades = pd.read_csv(folder / "trades.csv")
    assert len(candidates) > 0 and len(trades) > 0 and "qty" in candidates
    assert {"t1", "t2", "t3", "t3_basis"} <= set(candidates.columns)
    risk = (candidates.entry_stop - candidates.stop_loss).abs()
    sign = np.where(candidates.side == "BUY", 1, -1)
    assert np.allclose(candidates.target, candidates.entry_stop + sign * 1.5 * risk)   # --target-r
    assert np.allclose(candidates.t2, candidates.entry_stop + sign * 2 * risk, atol=0.051)
    assert (sign * (candidates.t3 - candidates.t2) > 0).all()
    stats = pd.read_csv(folder / "setup_stats.csv", index_col=0)
    assert "ALL" in stats.index

    page = (folder / "report.html").read_text()
    assert page.count('<div class="chart"') == len(candidates)
    assert "Per-setup backtest" in page and 'class="sortable"' in page
    assert "Plotly" in page and "<script src=" not in page          # plotly.js embedded
    for sym in candidates.symbol:
        assert sym in page
    printed = capsys.readouterr()
    assert "CSV :" in printed.err and "CSV :" not in printed.out


def test_csv_only(project):
    tmp, config = project
    out = tmp / "out"
    cli.main(["scan", "--provider", "offline", "--config", str(config), "--out", str(out), "--csv"])
    folder = out / latest_completed_session().isoformat()
    assert (folder / "candidates.csv").exists() and not (folder / "report.html").exists()


def test_backtest_command(project, capsys):
    tmp, config = project
    path = cli.main(["backtest", "--provider", "offline", "--config", str(config), "--out", str(tmp / "out")])
    stats = pd.read_csv(path, index_col=0)
    assert "ALL" in stats.index and stats.loc["ALL", "trades"] > 100
    assert "closed trades" in capsys.readouterr().out


def test_chart_command(project):
    tmp, config = project
    path = cli.main(["chart", "s3", "--provider", "offline", "--config", str(config), "--out", str(tmp / "out")])
    page = path.read_text()
    assert path.name.startswith("chart_S3_") and "every signal since" in page
    assert "win (" in page or "loss (" in page


def test_report_without_candidates(tmp_path):
    empty = pd.DataFrame(columns=["symbol"])
    trades = pd.DataFrame(columns=["setup", "r", "pct", "bars", "exit_reason"])
    path = write_report(empty, trades, lambda s: None, "2026-12-04", out_root=tmp_path)
    assert "No candidates today" in path.read_text()


def test_backtest_tests_disabled_setups_too(project, tmp_path):
    tmp, config = project
    config.write_text(config.read_text().replace("disabled_setups = []", 'disabled_setups = ["wedge_top"]'))
    path = cli.main(["backtest", "--provider", "offline", "--config", str(config), "--out", str(tmp / "out2")])
    stats = pd.read_csv(path, index_col=0)
    assert stats.loc["wedge_top", "status"] == "disabled"
    assert stats.loc["h2_bull", "status"] == "enabled"


def test_default_output_is_cards_step_lines_and_one_summary_line(project, capfd):
    tmp, config = project
    cli.main(["scan", "--provider", "offline", "--config", str(config), "--out", str(tmp / "out"),
              "--lookback", "5", "--capital", "1000000"])
    out, err = capfd.readouterr()
    assert out.startswith("NSE PRICE ACTION WATCHLIST  |  ") and "Capital 10,00,000  |  risk 1% (10,000) per trade" in out
    assert " BUY " in out and "Buy above" in out and "SELL" not in out and "Sell below" not in out
    assert "BULLISH (buy stop)" not in out and "F1" not in out
    assert out.rstrip().endswith(cards.FOOTER)
    lines = err.splitlines()                                       # not a TTY: no "\r" redraws
    assert [x.split(":")[0] for x in lines[:-1]] == ["✓ Universe loaded", "✓ Data update", "✓ Scan"]
    assert lines[-1].startswith("Scanned 30 NSE stocks, data as of ") and "\r" not in err
    assert "[1/4]" not in err


def test_scan_results_on_stdout_progress_on_stderr(project, capfd):
    tmp, config = project
    cli.main(["scan", "--provider", "offline", "--config", str(config), "--out", str(tmp / "out"), "--all",
              "--table", "--verbose"])
    out, err = capfd.readouterr()
    assert "BULLISH (buy stop)" in out and "[1/4]" not in out and "Scanning" not in out
    for phase in ("[1/4] Checking data store", "[2/4] Downloading", "[3/4] Scanning setups", "[4/4] Backtest stats"):
        assert phase in err
    assert "Scanning  [####################]  30/30  100%" in err and "\r" not in err   # not a TTY


def test_ctrl_c_stops_cleanly(project, monkeypatch, capsys):
    tmp, config = project

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "simulate", interrupt, raising=False)
    monkeypatch.setattr(scanner_mod, "simulate", interrupt)
    with pytest.raises(SystemExit) as stop:
        cli.main(["scan", "--provider", "offline", "--config", str(config), "--out", str(tmp / "out")])
    assert stop.value.code == 130
    err = capsys.readouterr().err
    assert "Stopped by user after 0/" in err and err.count("Stopped by user") == 1


def test_scan_twice_adds_no_journal_duplicates(project, capsys):
    tmp, config = project
    out = tmp / "out"
    args = ["scan", "--provider", "offline", "--config", str(config), "--out", str(out), "--lookback", "5"]
    cli.main(args)
    path = out / "paper_journal.csv"
    first = path.read_text()
    rows = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert len(rows) > 0 and (rows.kind == "random").sum() == 5
    assert not rows.duplicated(["symbol", "setup", "signal_date"]).any()
    cli.main(args + ["--verbose"])
    assert path.read_text().count("\n") == first.count("\n")          # nothing appended
    err = capsys.readouterr().err
    assert "Journal: 0 new signals, 0 random baseline" in err

    symbol = rows[rows.kind == "signal"].symbol.iloc[0]
    cli.main(["journal", "mark", symbol, "take", "looks clean", "--out", str(out)])
    marked = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert set(marked[marked.symbol == symbol].query("kind == 'signal'").my_take) == {"take"}
    assert "PAPER JOURNAL" in cli.main(["journal", "report", "--out", str(out)])
