"""Daily run: config defaults, flag overrides, pa take, section order, cache reuse."""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

import pa_scanner.cli as cli
import pa_scanner.config as config
from pa_scanner import daily, journal, zones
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
        zones.zone_row("JKCEMENT", last(close=104.0, swing=1)),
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
    heads = [x for x in lines if x.startswith("====") or x.startswith("---- ")]
    assert heads[0].startswith("====  NSE DAILY  |  Fri 4 Dec 2026  |  orders for Mon 7 Dec  ====")
    assert [h.split(" (")[0].strip("- ") for h in heads[1:]] == [
        "1. BUY SETUPS", "2. STOCKS IN DISCOUNT, TURNING UP", "3. YOUR PAPER JOURNAL", "WHAT TO DO NEXT"]
    assert "1. BUY SETUPS (2)" in text and "TURNING UP (2 of 2)" in text
    jk = next(x for x in lines if x.lstrip().startswith("2  JKCEMENT"))
    assert jk.endswith("(also a buy setup above)")
    assert not next(x for x in lines if "TORNTPOWER" in x).endswith("(also a buy setup above)")
    assert "Also 1 in discount still falling" in text
    journal_part = text.split("3. YOUR PAPER JOURNAL")[1].split("---- WHAT")[0].strip().splitlines()[1:]
    assert len(journal_part) <= 3
    assert journal_part[0].startswith("Open paper trades: 2 (1 waiting for entry); since the last run 1 filled, "
                                      "1 hit T1, 0 hit T2, 1 stopped.")
    assert journal_part[-1] == "Too early to judge (12 closed of ~100 needed)."
    assert lines[-3].startswith("pa take JKCEMENT") and lines[-1].startswith("pa help")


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
    from pa_scanner.progress import Reporter
    settings = config.Settings(disabled_setups=[])
    first = daily.run(settings, DAILY, FakeStore(), Reporter.silent(), tmp_path)
    second = daily.run(settings, DAILY, FakeStore(), Reporter.silent(), tmp_path)
    assert len(calls) == 1 and not first.reused and second.reused
    assert list(second.candidates["symbol"]) == ["JKCEMENT"] and second.candidates.attrs["session"] == "2026-12-04"
    daily.run(settings, dict(DAILY, capital=5.0), FakeStore(), Reporter.silent(), tmp_path)
    assert len(calls) == 2                                              # other settings: scan again
