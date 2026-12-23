"""Daily run: config defaults, flag overrides, pa take, section order, cache reuse."""

from __future__ import annotations

import datetime as dt
import re

import numpy as np
import pandas as pd
import pytest

import pa_scanner.cli as cli
import pa_scanner.config as config
from pa_scanner import daily, journal, tables, zones
from pa_scanner.data.calendar import latest_completed_session
from test_cards import candidate, frame
from test_zones import last

DAILY = dict(config.DAILY_DEFAULTS)


# ---- config.toml -------------------------------------------------------------------------

def test_config_created_with_defaults_and_never_overwritten(tmp_path):
    path = tmp_path / "config.toml"
    assert config.ensure_config(path) == "created"
    assert config.load_daily(path) == config.DAILY_DEFAULTS
    assert "# " in path.read_text()                                   # commented
    edited = path.read_text().replace("top_buys = 10", "top_buys = 4")
    path.write_text(edited)
    assert config.ensure_config(path) == "ok"
    assert path.read_text() == edited
    assert config.load_daily(path)["top_buys"] == 4


def test_config_without_daily_gets_the_section_added(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('history_start = "2018-01-01"\n')
    assert config.ensure_config(path) == "added"
    text = path.read_text()
    assert text.startswith('history_start = "2018-01-01"\n') and "[daily]" in text
    assert config.load_settings(path).history_start == "2018-01-01"   # [daily] is not a Settings key
    assert config.ensure_config(path) == "ok" and path.read_text() == text


def test_bad_daily_value_is_an_error(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[daily]\ntop_buys = "ten"\n')
    with pytest.raises(ValueError):
        config.load_daily(path)


def test_flags_override_config(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('[daily]\nuniverse = "nifty50"\ncapital = 500000\ntop_buys = 3\nmin_price = 20\n'
                    'show_shorts = true\n')
    seen = {}
    monkeypatch.setattr(cli, "cmd_scan", lambda args: seen.setdefault("args", args))
    cli.main(["scan", "--config", str(path)])
    args = seen.pop("args")
    assert (args.capital, args.top, args.risk_pct, args.shorts) == (500000, 3, 1.0, True)
    settings = cli._settings(args)
    assert settings.universe == "nifty50" and settings.min_price == 20
    cli.main(["scan", "--config", str(path), "--top", "7", "--capital", "1000", "--universe", "nifty500",
              "--min-price", "75"])
    args = seen.pop("args")
    assert (args.capital, args.top) == (1000, 7)
    settings = cli._settings(args)
    assert settings.universe == "nifty500" and settings.min_price == 75


def test_no_arguments_runs_daily(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "cmd_daily", lambda args: seen.setdefault("args", args))
    cli.main([])
    assert seen["args"].command == "daily"
    assert config.CONFIG_FILE.exists()                                 # created on first use


# ---- pa take / skip ------------------------------------------------------------------------

def test_pa_take_and_skip_write_to_the_journal(tmp_path):
    day = latest_completed_session().isoformat()
    row = {c: "" for c in journal.COLUMNS}
    row.update(added_on=day, kind="signal", symbol="JKCEMENT", setup="ma_gap_bull", signal_date=day, side="BUY")
    path = tmp_path / journal.JOURNAL_FILE.name
    journal._rewrite([row], path)
    assert cli.main(["take", "JKCEMENT", "clean pullback", "--out", str(tmp_path)]).startswith("Marked 1 row")
    r = journal.read(path)[0]
    assert (r["my_take"], r["my_note"]) == ("take", "clean pullback")
    cli.main(["skip", "jkcement", "--out", str(tmp_path)])
    assert journal.read(path)[0]["my_take"] == "skip"
    assert "pa take SYMBOL" in cli.main(["help"])


# ---- daily output ------------------------------------------------------------------------

def zone_rows():
    return pd.DataFrame([
        zones.zone_row("JKCEMENT", last(close=104.0, swing=1, in_event="BOS_UP", in_bars=3)),
        zones.zone_row("TORNTPOWER", last(close=102.0, internal=1)),
        zones.zone_row("FALLING", last(close=101.0)),
    ])


def result(**info):
    c = frame([candidate(), candidate(symbol="ABB", total=15)])
    j = dict(open=2, waiting=1, filled=1, t1=1, t2=0, stopped=1, closed=12, summary="So far: 20 signals over 3 scan days, 0 closed")
    j.update(info)
    return daily.DailyResult(c, zone_rows(), j)


def test_daily_sections_in_order():
    text = daily.render(result(), DAILY, "all_nse")
    lines = text.splitlines()
    assert lines[0] == "NSE DAILY | data Fri 4 Dec 2026 | orders Mon 7 Dec | 478 scanned | 0 missing"
    assert lines[1] == "Not proven to make money: shortlist only, check the chart."
    heads = [x for x in lines if x.startswith("---- ")]
    assert [h.split(" (")[0].strip("- ") for h in heads] == [
        "1. PRICE ACTION + SMC SETUPS", "2. EARLY ACCUMULATION", "3. BAND + CLOUD PULLBACKS",
        "4. DISCOUNT ZONES, TURNING UP", "5. JOURNAL"]
    assert "1. PRICE ACTION + SMC SETUPS (2)" in text and "TURNING UP (2)" in text
    jk = next(x for x in lines if re.match(r"\s*\d+\s+JKCEMENT ", x) and "%" in x and "/30" not in x)   # zone row
    assert re.search(r"\s1\s+-$", jk.rstrip())                         # ALSO: in section 1 too; no levels
    journal_part = text.split("5. JOURNAL")[1].split("Detail:")[0].strip().splitlines()[1:]
    assert len(journal_part) == 2
    assert journal_part[0].startswith("Open paper trades: 2 (1 waiting); since the last run 1 filled, "
                                      "1 hit T1, 0 hit T2, 1 stopped.")
    assert journal_part[1].endswith("Too early to judge (12 closed of ~100 needed).")
    assert lines[-1] == "Detail: pa stock SYMBOL | record: pa take/skip SYMBOL"
    assert lines[3].startswith("TODAY'S FOCUS - shortlist to check on the chart, not advice.")
    assert max(len(x) for x in lines) <= tables.LINE_WIDTH


def test_journal_changes_since_last_run():
    base = {c: "" for c in journal.COLUMNS}
    a = dict(base, kind="signal", symbol="A", setup="h2_bull", signal_date="2026-12-01", status="pending")
    b = dict(base, kind="signal", symbol="B", setup="h2_bull", signal_date="2026-12-01", status="open",
             fill_date="2026-12-02")
    after = [dict(a, status="open", fill_date="2026-12-03"),
             dict(b, status="closed", r_t1="1.00", r_t2="-1.00", r_t3="-1", r_scaled="0.2")]
    out = daily.journal_changes([a, b], after)
    assert (out["open"], out["filled"], out["t1"], out["t2"], out["stopped"], out["closed"]) == (1, 1, 1, 0, 0, 1)


class FakeStore:
    def clock(self):
        return dt.datetime(2026, 12, 6, 12, tzinfo=dt.timezone.utc)


def test_daily_run_reuses_todays_results(tmp_path, monkeypatch):
    calls = []

    def collect(settings, **kw):
        calls.append(kw)
        c = frame([candidate()])
        c.attrs.update(data_as_of="2026-12-04")
        return zone_rows(), c

    monkeypatch.setattr(daily.zones, "collect", collect)
    monkeypatch.setattr(daily.journal, "record", lambda *a, **k: {})
    monkeypatch.setattr(daily, "load_universe", lambda name: ["JKCEMENT", "ABB"])
    from pa_scanner.progress import Reporter
    settings = config.Settings(disabled_setups=[])
    first = daily.run(settings, DAILY, FakeStore(), Reporter.silent(), tmp_path)
    second = daily.run(settings, DAILY, FakeStore(), Reporter.silent(), tmp_path)
    assert len(calls) == 1 and not first.reused and second.reused and second.saved_at
    assert list(second.candidates["symbol"]) == ["JKCEMENT"] and second.candidates.attrs["session"] == "2026-12-04"
    # display-only settings: reused, rendered with the new value
    shown = daily.run(settings, dict(DAILY, rows_setups=1, rows_zones=1), FakeStore(), Reporter.silent(), tmp_path)
    assert len(calls) == 1 and shown.reused
    assert "TURNING UP (1 of 2)" in daily.render(shown, dict(DAILY, rows_setups=1, rows_zones=1), "all_nse")
    # anything that changes the results: rescan
    daily.run(settings, dict(DAILY, capital=5.0), FakeStore(), Reporter.silent(), tmp_path)
    assert len(calls) == 2
    daily.run(config.Settings(disabled_setups=[], min_price=20.0), dict(DAILY, capital=5.0), FakeStore(),
              Reporter.silent(), tmp_path)
    assert len(calls) == 3
    monkeypatch.setattr(daily, "load_universe", lambda name: ["JKCEMENT", "ABB", "NEW"])
    daily.run(config.Settings(disabled_setups=[], min_price=20.0), dict(DAILY, capital=5.0), FakeStore(),
              Reporter.silent(), tmp_path)
    assert len(calls) == 4                                              # universe file changed
    monkeypatch.setattr(daily, "code_version", lambda: "other")
    daily.run(config.Settings(disabled_setups=[], min_price=20.0), dict(DAILY, capital=5.0), FakeStore(),
              Reporter.silent(), tmp_path)
    assert len(calls) == 5                                              # code changed
    daily.run(config.Settings(disabled_setups=[], min_price=20.0), dict(DAILY, capital=5.0), FakeStore(),
              Reporter.silent(), tmp_path, fresh=True)
    assert len(calls) == 6                                              # --fresh


def test_min_price_in_config_invalidates_the_cache(tmp_path, monkeypatch):
    """Through the command line: config.toml edits reach the cache key, top_buys does not."""
    calls = []
    session = latest_completed_session()

    def collect(settings, **kw):
        calls.append(settings.min_price)
        c = frame([candidate(signal_date=session.isoformat())])
        c.attrs.update(session=session.isoformat(), data_as_of=session.isoformat())
        return zone_rows(), c

    monkeypatch.setattr(daily.zones, "collect", collect)
    monkeypatch.setattr(daily.journal, "record", lambda *a, **k: {})
    monkeypatch.setattr(daily, "load_universe", lambda name: ["JKCEMENT"])
    monkeypatch.setattr(cli, "load_universe", lambda name: ["JKCEMENT"])          # strength and dips: one stock
    cfg = tmp_path / "config.toml"
    config.ensure_config(cfg)
    args = ["daily", "--config", str(cfg), "--out", str(tmp_path), "--provider", "offline", "--no-color"]
    cli.main(args)
    cli.main(args)
    assert calls == [50.0]
    cfg.write_text(cfg.read_text().replace("rows_zones = 15", "rows_zones = 1"))
    assert "TURNING UP (1 of 2)" in cli.main(args) and calls == [50.0]           # re-rendered only
    cfg.write_text(cfg.read_text().replace("min_price = 50", "min_price = 20"))
    cli.main(args)
    assert calls == [50.0, 20.0]
    cli.main(["--fresh", "--config", str(cfg), "--out", str(tmp_path), "--provider", "offline"])
    assert calls == [50.0, 20.0, 20.0]
