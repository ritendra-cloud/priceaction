"""`pa` keeps a permanent line per step (✓ / ✗, counts, time) on screen: the live bar is
the only thing redrawn in place, and nothing clears the screen. The daily flow runs end
to end here on a real store in tmp_path, with yf.download and the bhavcopy faked, and
the captured stderr is replayed the way a terminal shows it."""

from __future__ import annotations

import datetime as dt
import io
import re

import numpy as np
import pandas as pd
import pytest

from pa_scanner import config, daily, scanner
from pa_scanner.data import calendar, store as store_mod, yahoo
from pa_scanner.data.store import MASTER_INDEX, DailyStore
from pa_scanner.data.yahoo import YahooDownloader
from pa_scanner.progress import Reporter, fmt_seconds
from test_completeness import UnpublishedNSE
from test_store import FakeNSE, FakeYahoo, save, sessions

TUE = dt.date(2026, 12, 8)
TUE_EVENING = dt.datetime(2026, 12, 8, 18, 0, tzinfo=calendar.IST)
DAYS = sessions("2025-06-02", "2026-12-08")            # ~375 sessions through Tue 8 Dec
MONDAY_CLOSE = 100.0                                    # the stocks NSE fills: same Monday close
UPDATED = ["UPA", "UPB"]                                # Yahoo has Tuesday's bar
FILLED = ["NSA", "NSB"]                                 # Yahoo lacks it, the bhavcopy fills it
MISSING = ["GAP"]                                       # Yahoo lacks it, NSE's previous close is 2x off
STOCKS = UPDATED + FILLED + MISSING
STEP_LABELS = ["Universe loaded", "Yahoo update", "NSE bhavcopy fill", "Scan", "Journal updated"]


class Tty(io.StringIO):
    """stderr of a terminal: the bar is live (redrawn with "\\r")."""

    encoding = "utf-8"

    def isatty(self):
        return True


def screen(raw: str) -> list[str]:
    """What a terminal shows after ``raw``: each "\\r" returns to the line start and the
    text written after it covers what was there."""
    shown = []
    for line in raw.split("\n"):
        cells: list[str] = []
        for part in line.split("\r"):
            cells[: len(part)] = list(part)
        shown.append("".join(cells).rstrip())
    return [x for x in shown if x]


def walk(seed: int, monday_close: float) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = np.exp(np.cumsum(rng.normal(0.001, 0.015, len(DAYS))))
    close *= monday_close / close[-2]                   # Mon 7 Dec closes at monday_close
    open_ = close * np.exp(rng.normal(0, 0.008, len(DAYS)))
    high = np.maximum(open_, close) * 1.01
    low = np.minimum(open_, close) * 0.99
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": 2e6}, index=DAYS)


@pytest.fixture
def flow(tmp_path, monkeypatch):
    """A store whose files end Mon 7 Dec; run(nse) runs daily.run once and returns
    (result, stderr as the terminal shows it, raw stderr)."""
    monkeypatch.setattr(yahoo.time, "sleep", lambda s: None)
    monkeypatch.setattr(store_mod.time, "sleep", lambda s: None)
    full = {f"{s}.NS": walk(i, MONDAY_CLOSE if s in FILLED else 200.0 + 10 * i) for i, s in enumerate(STOCKS)}
    full[MASTER_INDEX] = walk(99, 25000.0)
    truth = {t: (f if t == MASTER_INDEX or t.removesuffix(".NS") in UPDATED else f.loc[:"2026-12-07"])
             for t, f in full.items()}
    monkeypatch.setattr(yahoo.yf, "download", FakeYahoo(truth))
    store = DailyStore(root=tmp_path / "hist", history_start="2025-06-02",
                       downloader=YahooDownloader(unavailable_dir=tmp_path / "unavail"),
                       clock=lambda: TUE_EVENING)
    for ticker, frame in full.items():
        save(store, ticker, frame.loc[:"2026-12-07"])
    monkeypatch.setattr(scanner, "load_universe", lambda name: list(STOCKS))
    monkeypatch.setattr(daily, "load_universe", lambda name: list(STOCKS))
    settings = config.Settings(disabled_setups=[], min_bars=100, min_price=1.0, min_avg_turnover_cr=0.0)
    params = dict(config.DAILY_DEFAULTS, show_shorts=False)

    def run(nse=None, fresh=True, record=True):
        store._nse_provider = nse or FakeNSE(close=101.0, prev_close=MONDAY_CLOSE)
        stream = Tty()
        reporter = Reporter(stream=stream, compact=True)
        result = daily.run(settings, params, store, reporter, tmp_path / "out", fresh=fresh,
                           record=record, early_cfg=config.load_footprints(tmp_path / "none.toml"))
        return result, screen(stream.getvalue()), stream.getvalue()

    return run


def test_every_step_line_stays_on_screen(flow):
    result, shown, raw = flow()

    steps = [line for line in shown if line[:1] in "✓✗"]
    assert [re.match(r"[✓✗] ([^:]+):", line).group(1) for line in steps] == STEP_LABELS
    assert all(line.startswith("✓") for line in steps), steps
    assert shown == steps                          # the live bars were all covered by step lines
    assert all(re.search(r"\(\d+(\.\d)?s\)$|\(\d+m \d\ds\)$", line) for line in steps)   # time taken
    universe, yahoo_line, nse, scan, journal = steps
    assert universe.startswith("✓ Universe loaded: 5 stocks in ")
    # 2 stocks + ^NSEI got Tuesday from Yahoo; 3 did not (yet)
    assert yahoo_line.startswith("✓ Yahoo update: 0 up to date, 3 updated, 3 without the Tue 8 Dec 2026 bar yet (")
    assert nse.startswith("✓ NSE bhavcopy fill: 2 filled, 1 still missing (GAP) (")
    scanned = result.candidates.attrs["scanned"]
    assert re.match(rf"✓ Scan: {scanned} stocks, \d+ setups, \d+ early, \d+ band, \d+ zones \(", scan)
    assert re.match(r"✓ Journal updated: \d+ new rows? \(", journal)
    assert "\x1b[" not in raw and "\r" in raw      # no clear / cursor codes; the bar was live


def test_a_failed_step_prints_a_cross_and_the_run_goes_on(flow):
    _, shown, _ = flow(nse=UnpublishedNSE())

    [nse] = [line for line in shown if "NSE bhavcopy fill" in line]
    assert nse.startswith("✗ NSE bhavcopy fill: NSE bhavcopy for Tue 8 Dec is not published yet")
    assert "3 still missing (GAP, NSA, NSB)" in nse
    labels = [re.match(r"[✓✗] ([^:]+):", line).group(1) for line in shown if line[:1] in "✓✗"]
    assert labels == STEP_LABELS                   # the later steps still ran and kept their lines


def test_reused_results_say_so_in_the_scan_line(flow, monkeypatch):
    monkeypatch.setattr(daily, "STALE_WARN_SHARE", 0.5)     # GAP (1 of 5) lacks Tuesday: still reusable
    flow(record=False)
    result, shown, _ = flow(fresh=False, record=False)

    assert result.reused
    [scan] = [line for line in shown if line.startswith("✓ Scan:")]
    assert "reused the results saved at" in scan and "pa --fresh to rescan" in scan
    assert [line.split(":")[0] for line in shown] == ["✓ Scan", "✓ Journal updated"]


def test_step_that_raises_prints_a_cross_with_the_error_and_reraises():
    stream = io.StringIO()
    reporter = Reporter(stream=stream, compact=True)
    with pytest.raises(RuntimeError):
        with reporter.step("Universe loaded"):
            raise RuntimeError("universe file not found")
    assert stream.getvalue().startswith("✗ Universe loaded: RuntimeError: universe file not found (")
    assert reporter.failures_shown == 1


def test_step_line_covers_the_live_bar_and_the_next_bar_starts_below():
    stream = Tty()
    reporter = Reporter(stream=stream, compact=True)
    with reporter.bar(3, "Downloading") as bar:
        bar.advance(3)
    reporter.done("Yahoo update", "3 updated", 38.2)
    with reporter.bar(2, "Scanning") as bar:
        bar.advance(2)
    reporter.done("Scan", "2 stocks", 0.42)
    assert screen(stream.getvalue()) == ["✓ Yahoo update: 3 updated (38s)", "✓ Scan: 2 stocks (0.4s)"]


def test_plain_marks_when_the_terminal_cannot_print_ticks():
    class Ascii(io.StringIO):
        encoding = "ascii"

    stream = Ascii()
    Reporter(stream=stream).done("Scan", "2 stocks", 1.0)
    assert stream.getvalue() == "OK Scan: 2 stocks (1.0s)\n"
    assert (fmt_seconds(0.44), fmt_seconds(38.2), fmt_seconds(65)) == ("0.4s", "38s", "1m 05s")


def test_nse_line_tells_new_fills_from_earlier_ones():
    from pa_scanner.scanner import _nse_line
    earlier = {"filled_nse": [f"S{i}.NS" for i in range(5)], "missing": {}, "nse_filled_now": 0}
    assert _nse_line(earlier) == (True, "not needed (every stock has the bar); 5 keep the bar from an earlier fill")
    today = dict(earlier, nse_filled_now=2, missing={f"M{i}.NS": "no bar" for i in range(7)})
    assert _nse_line(today) == (True, "2 filled (3 kept from an earlier fill), 7 still missing "
                                      "(M0, M1, M2, M3, M4, +2)")
    unpublished = dict(today, nse_status="NSE bhavcopy for Tue 8 Dec is not published yet")
    assert _nse_line(unpublished)[0] is False
