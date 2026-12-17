"""Your curated list (pa_scanner/curated.py) and section 0 of `pa` (pa_scanner/tables.py)."""

from __future__ import annotations

import datetime as dt
import io
import re

import numpy as np
import pandas as pd
import pytest

from pa_scanner import config, curated, daily, journal, scanner, tables, zones
from pa_scanner.config import DAILY_DEFAULTS
from pa_scanner.progress import Reporter
from pa_scanner.scanner import merge_symbols, scan
from test_band_cloud import band_row
from test_cards import candidate, frame
from test_scanner import settings, store, walk  # noqa: F401  (store is a fixture)
from test_tables import INFO, early_row
from test_zones import last

DAILY = dict(DAILY_DEFAULTS)


# ---- list formats -------------------------------------------------------------------------------------

def names(entries):
    return [(e.name, e.exchange, e.series, e.note) for e in entries]


def test_one_symbol_per_line_with_or_without_header(tmp_path):
    plain = tmp_path / "list.txt"
    plain.write_text("RELIANCE\ntcs\n# a comment\n\nHAL.NS\nHAL\nLTIM\n")
    assert names(curated.read_list(plain)) == [("RELIANCE", "NSE", None, ""), ("TCS", "NSE", None, ""),
                                               ("HAL", "NSE", None, ""), ("LTM", "NSE", None, "")]
    assert curated.detect_format(plain.read_text()) == "lines"
    yahoo = tmp_path / "curated.csv"                       # the supplied file: a Symbol header, Yahoo tickers
    yahoo.write_text("Symbol\nACUTAAS.NS\nASMTEC.BO\nEFFWA-SM.NS\n544516.BO\nQPOWER-BE.NS\n")
    assert names(curated.read_list(yahoo)) == [("ACUTAAS", "NSE", None, ""), ("ASMTEC", "BSE", None, ""),
                                               ("EFFWA", "NSE", "SM", ""), ("544516", "BSE", None, ""),
                                               ("QPOWER", "NSE", "BE", "")]
    notes = tmp_path / "notes.txt"
    notes.write_text("RELIANCE,core holding\nTITAN\n")
    assert names(curated.read_list(notes))[0] == ("RELIANCE", "NSE", None, "core holding")


def test_csv_with_symbol_column_keeps_notes_and_series(tmp_path):
    path = tmp_path / "curated.csv"
    path.write_text("Symbol,Name,Series,Note,Theme\n"
                    "EFFWA,Effwa Infra,SM,sme pick,water\n"
                    "QPOWER,Quality Power,BE,,\n"
                    "RELIANCE.NS,Reliance,,core,\n"
                    "ASMTEC.BO,ASM Tech,,,\n")
    assert curated.detect_format(path.read_text()) == "csv"
    assert names(curated.read_list(path)) == [("EFFWA", "NSE", "SM", "sme pick"),       # Theme: not a note
                                              ("QPOWER", "NSE", "BE", ""), ("RELIANCE", "NSE", None, "core"),
                                              ("ASMTEC", "BSE", None, "")]
    assert [e.theme for e in curated.read_list(path)] == ["water", "", "", ""]


def test_tradingview_export_sections_become_the_note(tmp_path):
    path = tmp_path / "watchlist.txt"
    path.write_text("###Defence,NSE:HAL,NSE:BEL,###Autos and BSE\nNSE:BAJAJ_AUTO,BSE:ASMTEC,NSE:EFFWA-SM\n")
    assert curated.detect_format(path.read_text()) == "tradingview"
    assert names(curated.read_list(path)) == [
        ("HAL", "NSE", None, "Defence"), ("BEL", "NSE", None, "Defence"),
        ("BAJAJ-AUTO", "NSE", None, "Autos and BSE"), ("ASMTEC", "BSE", None, "Autos and BSE"),
        ("EFFWA", "NSE", "SM", "Autos and BSE")]


def test_tickers_tried_in_order():
    assert curated.tickers(curated.parse_symbol("RELIANCE")) == ["RELIANCE.NS", "RELIANCE.BO"]
    assert curated.tickers(curated.parse_symbol("EFFWA-SM.NS")) == ["EFFWA.NS", "EFFWA-SM.NS", "EFFWA.BO"]
    assert curated.tickers(curated.parse_symbol("QPOWER", series="BE")) == ["QPOWER.NS", "QPOWER-BE.NS",
                                                                           "QPOWER.BO"]
    assert curated.tickers(curated.parse_symbol("ASMTEC.BO")) == ["ASMTEC.NS", "ASMTEC.BO"]
    assert curated.tickers(curated.parse_symbol("544516.BO")) == ["544516.BO"]
    assert curated.parse_symbol("not a symbol!") is None and curated.parse_symbol("# note") is None


# ---- resolution ---------------------------------------------------------------------------------------

def bars(n: int) -> pd.DataFrame:
    return pd.DataFrame({"close": np.full(n, 100.0)}, index=pd.bdate_range("2025-01-01", periods=n, name="date"))


class ListStore:
    """load() from what is stored; update() 'downloads' from ``yahoo``."""

    def __init__(self, stored: dict, yahoo: dict | None = None):
        self.stored, self.yahoo, self.asked = dict(stored), dict(yahoo or {}), []
        self.root = None

    def load(self, ticker):
        if ticker not in self.stored:
            raise FileNotFoundError(ticker)
        return self.stored[ticker]

    def update(self, tickers, nse_fill=True, **kw):
        self.asked.append(list(tickers))
        for t in tickers:
            if t in self.yahoo:
                self.stored[t] = self.yahoo[t]
        return {}

    def clock(self):
        return dt.datetime(2026, 12, 6, 12, tzinfo=dt.timezone.utc)


def test_resolve_sme_bse_too_new_and_not_found():
    entries = curated.parse("Symbol\nHAL.NS\nEFFWA-SM.NS\nASMTEC.BO\nNEWCO\nGHOST\nVMARCIND\n")
    store = ListStore({"HAL.NS": bars(300), "NEWCO.NS": bars(30)},
                      yahoo={"EFFWA-SM.NS": bars(120), "ASMTEC.BO": bars(500), "VMARCIND-SM.NS": bars(90)})
    out = curated.resolve(entries, store, series={"VMARCIND": "SM"})
    got = {r.entry.name: (r.ticker, r.bars, r.status) for r in out}
    assert got == {"HAL": ("HAL.NS", 300, "ok"), "EFFWA": ("EFFWA-SM.NS", 120, "ok"),
                   "ASMTEC": ("ASMTEC.BO", 500, "ok"), "NEWCO": ("NEWCO.NS", 30, "too new"),
                   "GHOST": (None, 0, "not found"), "VMARCIND": ("VMARCIND-SM.NS", 90, "ok")}
    eff = next(r for r in out if r.entry.name == "EFFWA")
    assert eff.tried == ["EFFWA.NS", "EFFWA-SM.NS"] and eff.symbol == "EFFWA-SM"
    assert next(r for r in out if r.entry.name == "ASMTEC").symbol == "ASMTEC.BO"
    assert "HAL.NS" not in sum(store.asked, [])                   # enough stored bars: no download
    assert store.asked[0] == ["EFFWA.NS", "ASMTEC.NS", "NEWCO.NS", "GHOST.NS", "VMARCIND.NS"]
    assert curated.summary(out) == ("6 listed, 5 resolved (2 SME/BE, 1 via BSE), 1 too new, "
                                    "1 not found: GHOST")
    offline = ListStore({"HAL.NS": bars(300)})
    assert [r.status for r in curated.resolve(curated.parse("HAL\nGHOST\n"), offline, download=False)] == [
        "ok", "not found"]
    assert offline.asked == []


def test_unresolvable_symbols_are_named_in_the_summary():
    out = curated.resolve(curated.parse("NSDL\nKWALITY\nHAL\n"), ListStore({"HAL.NS": bars(300)}))
    assert curated.summary(out) == "3 listed, 1 resolved (0 SME/BE, 0 via BSE), 2 not found: NSDL, KWALITY"


def test_series_from_the_latest_bhavcopy(tmp_path):
    folder = tmp_path / "nse_eod"
    folder.mkdir()
    pd.DataFrame({"symbol": ["OLD"], "series": ["SM"]}).to_parquet(folder / "2026-12-01.parquet")
    pd.DataFrame({"symbol": ["AIMTRON", "OMNI", "HFCL", "HFCL", "TCS"],
                  "series": ["SM", "BE", "EQ", "BE", "EQ"]}).to_parquet(folder / "2026-12-04.parquet")
    assert curated.bhavcopy_series(["AIMTRON", "OMNI", "HFCL", "TCS", "OLD"], folder) == {"AIMTRON": "SM",
                                                                                         "OMNI": "BE"}
    assert curated.bhavcopy_series(["X"], tmp_path / "none") == {}


# ---- add / remove ---------------------------------------------------------------------------------------

def test_add_and_remove_in_each_format(tmp_path):
    lines = tmp_path / "curated.csv"
    lines.write_text("Symbol\nHAL.NS\nASMTEC.BO\n")
    assert curated.add(lines, "titan", "near high") == "Added TITAN to curated.csv"
    assert lines.read_text() == "Symbol,Note\nHAL.NS,\nASMTEC.BO,\nTITAN.NS,near high\n"
    assert curated.add(lines, "TITAN.NS") == "TITAN is already in curated.csv"
    assert curated.remove(lines, "asmtec") == "Removed ASMTEC from curated.csv"
    assert [e.name for e in curated.read_list(lines)] == ["HAL", "TITAN"]
    assert curated.remove(lines, "GHOST") == "GHOST is not in curated.csv"

    plain = tmp_path / "list.txt"
    plain.write_text("HAL\nBEL\n")
    curated.add(plain, "EFFWA-SM")
    curated.remove(plain, "BEL")
    assert plain.read_text() == "HAL\nEFFWA-SM\n"

    tv = tmp_path / "tv.txt"
    tv.write_text("###Defence,NSE:HAL,NSE:BEL\n")
    assert curated.add(tv, "BAJAJ-AUTO", "x").endswith("(TradingView lists have no notes or themes)")
    curated.remove(tv, "BEL")
    assert names(curated.read_list(tv)) == [("HAL", "NSE", None, "Defence"), ("BAJAJ-AUTO", "NSE", None, "Defence")]

    new = tmp_path / "new.csv"
    curated.add(new, "RELIANCE", "core")
    assert new.read_text() == "Symbol,Note\nRELIANCE,core\n"
    curated.add(new, "HAL", theme="defence_aerospace", style="psu_growth")      # columns added as needed
    assert new.read_text() == ("Symbol,Note,Theme,Style\nRELIANCE,core,,\nHAL,,defence_aerospace,psu_growth\n")


def test_pa_curated_command(tmp_path, monkeypatch):
    from pa_scanner import cli
    path = tmp_path / "mine.csv"
    cfg = tmp_path / "pa.toml"
    cfg.write_text(f'[curated]\nfile = "{path}"\n')
    opt = ["--config", str(cfg)]
    assert cli.main(["curated", "add", "HAL", "defence_aerospace", "psu_growth", *opt]) == "Added HAL to mine.csv"
    cli.main(["curated", "add", "GHOSTCO", "--note", "a tip", *opt])
    monkeypatch.setattr(cli, "_store", lambda s: ListStore({"HAL.NS": bars(300)}))
    text = cli.main(["curated", *opt])
    assert "\nDefence & aerospace (1)\n" in text and "\n(no theme) (1)\n" in text      # grouped by theme
    assert "psu_growth" in text and "HAL.NS" in text and "a tip" in text
    assert "\nNot found, not on Yahoo (NSE or BSE): GHOSTCO.\n" in text
    assert "Curated: 2 listed, 1 resolved (0 SME/BE, 0 via BSE), 1 not found: GHOSTCO" in text
    assert cli.main(["curated", "remove", "GHOSTCO", *opt]) == "Removed GHOSTCO from mine.csv"
    assert path.read_text() == "Symbol,Theme,Style,Note\nHAL,defence_aerospace,psu_growth,\n"


# ---- scan: always scanned, filters bypassed -----------------------------------------------------------

def test_curated_stocks_bypass_price_turnover_and_min_bars(store):  # noqa: F811
    daily_store, _frames = store
    eq = daily_store.root / "equities"
    walk(400, seed=5, volume=10.0).rename(columns=str.capitalize).to_parquet(eq / "THIN.NS.parquet")
    walk(400, seed=6).iloc[-40:].rename(columns=str.capitalize).to_parquet(eq / "TINY.NS.parquet")
    walk(400, seed=7).iloc[-90:].rename(columns=str.capitalize).to_parquet(eq / "NEWLIST.NS.parquet")
    names_ = ["S0", "PENNY", "NEWLIST", "THIN", "TINY", "OLD"]
    plain, _ = scan(settings(), update=False, symbols=names_, store=daily_store, backtest=False)
    assert plain.attrs["skipped"] == {"low_price": 1, "too_few_bars": 2, "low_turnover": 1, "stale": 1}
    mine, _ = scan(settings(), update=False, symbols=names_, store=daily_store, backtest=False,
                   always=["PENNY", "NEWLIST", "THIN", "TINY", "OLD"])
    assert set(mine.attrs["eligible"]) == {"S0", "PENNY", "NEWLIST", "THIN"}
    assert set(mine.attrs["relaxed_only"]) == {"PENNY", "NEWLIST", "THIN"}      # not in the random pool
    assert mine.attrs["skipped"] == {"too_few_bars": 1, "stale": 1}      # under 60 bars; no session bar
    assert merge_symbols(["HAL", "SPELS", "EFFWA"], ["SPELS.BO", "EFFWA-SM", "NEW"]) == (
        ["HAL", "SPELS.BO", "EFFWA-SM", "NEW"], 3)


def test_universe_line_counts_every_curated_stock(store, monkeypatch):  # noqa: F811
    """The line adds up: universe + the curated stocks not in it = the total; the curated
    stocks already in the universe (S1, S2, and SHORT.BO for SHORT) are counted too."""
    daily_store, _frames = store
    monkeypatch.setattr(scanner, "load_universe", lambda name: ["S0", "S1", "S2", "SHORT"])

    def line(**kw):
        stream = io.StringIO()
        scan(settings(universe="all_nse"), update=False, store=daily_store, backtest=False,
             reporter=Reporter(stream=stream, compact=True), **kw)
        return re.sub(r" \(\d+(\.\d)?s\)$", "", stream.getvalue().splitlines()[0])

    assert line(always=["S1", "S2", "SHORT.BO", "PENNY", "OLD"]) == (
        "✓ Universe loaded: 6 stocks in all_nse (5 curated: 3 already in all_nse, 2 added)")
    assert line(always=["S1"]) == "✓ Universe loaded: 4 stocks in all_nse (1 curated: 1 already in all_nse, 0 added)"
    assert line() == "✓ Universe loaded: 4 stocks in all_nse"
    assert line(symbols=["S0", "S1"], always=["S1", "PENNY"]) == (
        "✓ Universe loaded: 3 stocks (2 curated: 1 already in the list, 1 added)")


# ---- today's events -------------------------------------------------------------------------------------------

def test_events_on_the_last_bar():
    idx = pd.bdate_range("2026-12-01", periods=3)
    p = pd.DataFrame({"open": [99, 104, 95], "high": [101, 106, 109], "low": [97, 98, 94],
                      "close": [100, 105, 108]}, index=idx, dtype=float)
    F = {"swing_event": np.array(["", "", ""]), "internal_event": np.array(["", "", "CHOCH_UP"]),
         "eql": np.array([np.nan, 95.0, 95.0]), "liquidity_sweep_low": np.array([False, False, True]),
         "swing_bull_ob_top": np.array([np.nan, 97.0, 97.0]), "swing_bull_ob_bottom": np.array([np.nan, 93.0, 93.0])}
    band = pd.DataFrame({"up_count": [3, 4, 5], "cloud_top": [110.0, 110.0, 100.0]}, index=idx)
    band.attrs["lengths"] = [20, 30, 40, 50, 60]
    out = curated.events(p, F, band)
    assert out["events"] == ["CHoCH up today", "band green", "cloud breakout", "EQL swept", "tapped bull OB"]
    F["internal_event"] = np.array(["", "CHOCH_UP", ""])                # yesterday's: not new
    band["up_count"] = [5, 5, 5]
    assert curated.events(p, F, band)["events"] == ["cloud breakout", "EQL swept", "tapped bull OB"]


# ---- section 0 ------------------------------------------------------------------------------------------------

def entry(name, symbol=None, status="ok", bars_=1000, via_bse=False, note=""):
    symbol = name if symbol is None and status != "not found" else symbol
    return dict(name=name, symbol=symbol or "", ticker=(symbol or "") and f"{symbol}.NS", note=note, series="",
                given=name, bars=bars_, last="2026-12-04", status=status, via_bse=via_bse, exchange="NSE")


def section0_result(max_rows=0):
    cands = [candidate(symbol="AAA"), candidate(symbol="NOTMINE", total=10), band_row(symbol="CCC")]
    early = [early_row("BBB", "TRIGGER", 7), early_row("DDD", "WATCH", 5, expiry=10),
             early_row("AAA", "WATCH", 6, expiry=10)]
    c = frame(cands)
    c.attrs["early"] = early
    zrows = pd.DataFrame([zones.zone_row(s, last(close=104.0, swing=1, in_event="BOS_UP", in_bars=3))
                          for s in ("EEE", "AAA")])
    entries = [entry("AAA", note="core"), entry("BBB"), entry("CCC", bars_=120), entry("DDD"),
               entry("EEE", via_bse=True), entry("FFF"), entry("GGG"), entry("HHH"),
               entry("III", status="too new", bars_=12), entry("JJJ", status="not found", bars_=0)]
    c.attrs["curated"] = {"entries": entries, "summary": "", "max_rows": max_rows, "file": "curated.csv"}
    c.attrs["eligible"] = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "NOTMINE"]
    c.attrs["skipped_rows"] = [dict(symbol="HHH", reason="stale", value=7.0, detail="no bar")]
    c.attrs["curated_events"] = {
        "FFF": {"events": ["CHoCH up today", "cloud breakout"], "close": 100.0, "cloud_top": 99.0},
        "GGG": {"events": [], "close": 100.0, "cloud_top": 102.0},
        "AAA": {"events": ["band green"], "close": 100.0, "cloud_top": np.nan}}
    return daily.DailyResult(c, zrows, dict(INFO))


def section0(text: str) -> list[str]:
    return text.split("0. MY CURATED STOCKS")[1].split("\n---- 1.")[0].splitlines()[1:]


def test_what_order_reason_and_blank_prices():
    result = section0_result()
    rows = tables.curated_rows(result, DAILY)
    assert [(r["symbol"], r["what"]) for r in rows] == [
        ("AAA", "SETUP"), ("BBB", "TRIGGER"), ("CCC", "PULLBACK"), ("DDD", "WATCH"), ("EEE", "ZONE"),
        ("FFF", "EVENT")]
    aaa = rows[0]
    assert aaa["reason"][:4] == ["MA gap", "+watch W6", "+discount 4%", "+band green"]
    assert aaa["note"] == "core" and aaa["signals"] == ["SETUP", "WATCH", "ZONE", "EVENT"]
    assert "new listing" in rows[2]["flags"] and "BSE" in rows[4]["flags"]
    text = tables.render(result, DAILY)
    lines = section0(text)
    head = next(i for i, x in enumerate(lines) if x.lstrip().startswith("#"))
    assert lines[head].split() == ["#", "STOCK", "CLOSE", "NOTE", "WHAT", "ENTRY", "TO", "ENT", "SL", "SL%", "T1",
                                   "T2", "T3", "SCORE", "REASON", "FLAGS", "ALSO"]
    table = lines[head + 1:head + 7]
    assert [x.split()[1] for x in table] == ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]
    assert " core " in table[0] and " 5,425 " in table[0] and "22/30" in table[0]
    assert "104.05a" in table[3] and " W5 " in table[3]
    for row in table[4:]:                                         # ZONE / EVENT without levels: no prices
        assert row.split()[4] == "-"                              # SCORE right after WHAT: prices blank
    assert "+CHoCH up today" not in table[5] and "CHoCH up today" in table[5]
    assert rows[5]["reason"] == ["CHoCH up today", "cloud breakout"]           # the full list (CSV)
    assert max(len(x) for x in text.splitlines()) <= tables.LINE_WIDTH


def test_header_lines_quiet_count_and_near():
    text = tables.render(section0_result(), DAILY)
    lines = section0(text)
    assert lines[0] == "No bar for Fri 4 Dec (not scanned): HHH."
    assert lines[1] == "Too new (under 60 bars): III 12 bars."
    assert lines[2] == "Not found on Yahoo (NSE or BSE): JJJ."
    assert "---- 0. MY CURATED STOCKS (6) ----" in text
    assert "Quiet today: 1 of 10 curated (pa curated to see the list)" in text    # GGG
    near = [x for x in lines if x.startswith("Near: ")]
    assert near[0] == "Near: GGG 2.0% below the cloud top 102.00"
    assert near[1].startswith("Near: AAA 4.") and near[2].startswith("Near: DDD 4.")   # its WATCH too
    assert near[2].endswith("below its watch level 104.05") and len(near) == 3
    limited = tables.render(section0_result(max_rows=2), DAILY)
    assert "0. MY CURATED STOCKS (2 of 6)" in limited and "4 more: output/2026-12-04/curated.csv" in limited
    heads = [x.split(" (")[0].strip("- ") for x in text.splitlines() if x.startswith("---- ")]
    assert heads[:2] == ["0. MY CURATED STOCKS", "1. PRICE ACTION + SMC SETUPS"]


def test_curated_stocks_only_in_section_0_with_also():
    text = tables.render(section0_result(), DAILY)
    s1 = text.split("1. PRICE ACTION + SMC SETUPS")[1].split("\n---- ")[0]
    assert " NOTMINE " in s1 and "AAA" not in s1                      # AAA: section 0 only
    s4 = text.split("4. DISCOUNT ZONES")[1].split("\n---- ")[0]
    assert "EEE" not in s4 and "AAA" not in s4
    assert "* = in your curated list" not in text                    # no star shown anywhere
    aaa = next(x for x in section0(text) if x.split()[:2] == ["1", "AAA"])
    assert aaa.rstrip().endswith(" 4")                               # ALSO: its zone (WATCH hidden in 2)
    no_notes = section0_result()
    for e in no_notes.candidates.attrs["curated"]["entries"]:
        e["note"] = ""
    head = next(x for x in section0(tables.render(no_notes, DAILY)) if x.lstrip().startswith("#"))
    assert head.split()[:5] == ["#", "STOCK", "CLOSE", "WHAT", "ENTRY"]        # no NOTE column without notes
    plain = tables.render(daily.DailyResult(frame([candidate()]), pd.DataFrame(), dict(INFO)), DAILY)
    assert "0. MY CURATED STOCKS" not in plain and "*" not in plain


def test_curated_csv_lists_every_stock(tmp_path):
    folder = tables.write_csvs(section0_result(), DAILY, tmp_path)
    out = pd.read_csv(folder / "curated.csv")
    assert list(out["stock"]) == ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH", "III", "JJJ"]
    assert list(out["status"]) == ["firing"] * 6 + ["quiet", "not scanned", "too new", "not found"]
    assert out.loc[0, "what"] == "SETUP" and out.loc[0, "signals"] == "SETUP WATCH ZONE EVENT"


# ---- journal and the daily run --------------------------------------------------------------------------------

def test_journal_rows_of_curated_stocks_are_marked(tmp_path):
    path = tmp_path / "j.csv"
    base = {c: "" for c in journal.COLUMNS}
    journal._rewrite([dict(base, kind="random", symbol="Z", setup="random", signal_date="2026-12-04",
                           added_on="2026-12-04")], path)
    c = frame([candidate(symbol="AAA"), candidate(symbol="ZZZ")])
    c.attrs["curated"] = {"entries": [entry("AAA")]}
    assert journal.record(c, store=None, path=path)["signals"] == 2
    rows = {r["symbol"]: r for r in journal.read(path)}
    assert (rows["AAA"]["curated"], rows["ZZZ"]["curated"], rows["Z"]["curated"]) == ("true", "false", "")
    assert journal.record(c, store=None, path=path)["signals"] == 0                # same dedupe
    assert len(journal.read(path)) == 3


def test_daily_run_scans_the_resolved_list(tmp_path, monkeypatch):
    calls = []

    def collect(settings_, **kw):
        calls.append(kw["always"])
        c = frame([candidate(symbol="HAL")])
        c.attrs.update(data_as_of="2026-12-04")
        return pd.DataFrame(), c

    monkeypatch.setattr(daily.zones, "collect", collect)
    monkeypatch.setattr(daily.journal, "record", lambda *a, **k: {})
    monkeypatch.setattr(daily, "load_universe", lambda name: ["HAL", "ABB"])
    from pa_scanner.progress import Reporter
    lst = tmp_path / "curated.csv"
    lst.write_text("Symbol\nHAL.NS\nASMTEC.BO\nGHOST\n")
    store_ = ListStore({"HAL.NS": bars(300), "ASMTEC.BO": bars(400)})
    cfg = {"file": str(lst), "max_rows": 0}
    s = config.Settings(disabled_setups=[])
    out = daily.run(s, DAILY, store_, Reporter.silent(), tmp_path / "out", curated_cfg=cfg)
    assert calls == [["HAL", "ASMTEC.BO"]]
    info = out.candidates.attrs["curated"]
    assert info["summary"] == "3 listed, 2 resolved (0 SME/BE, 1 via BSE), 1 not found: GHOST"
    assert daily.run(s, DAILY, store_, Reporter.silent(), tmp_path / "out", curated_cfg=cfg).reused
    lst.write_text("Symbol\nHAL.NS\n")
    daily.run(s, DAILY, store_, Reporter.silent(), tmp_path / "out", curated_cfg=cfg)
    assert calls[-1] == ["HAL"] and len(calls) == 2                    # list changed: rescan


def test_curated_config_section(tmp_path):
    path = tmp_path / "config.toml"
    assert config.ensure_config(path) == "created"
    assert config.load_curated(path) == config.CURATED_DEFAULTS                  # the template matches
    path.write_text("[daily]\ntop_buys = 4\n")
    config.ensure_config(path)
    assert "[curated]" in path.read_text() and config.load_settings(path)      # not a Settings key
    path.write_text('[curated]\nmax_rows = "all"\n')
    with pytest.raises(ValueError):
        config.load_curated(path)


# ---- names, reasons, BSE history ------------------------------------------------------------------------------

def test_name_column_and_series_eq_or_bse_group(tmp_path):
    path = tmp_path / "curated.csv"
    path.write_text("Symbol,Name,Series\n"
                    "SSWL.NS,Steel Strip Wheels Ltd,EQ\n"
                    "AIRFLOA.BO,Airfloa Rail Technology Ltd,M\n"
                    "EFFWA-SM.NS,Effwa Infra,SM\n"
                    "SHELLY.NS,Shelly Engineering Plastics Ltd,SM\n")
    got = [(e.name, e.exchange, e.series, e.note, e.company) for e in curated.read_list(path)]
    assert got == [("SSWL", "NSE", None, "", "Steel Strip Wheels Ltd"),          # EQ: no hint
                   ("AIRFLOA", "BSE", None, "", "Airfloa Rail Technology Ltd"),  # a BSE group: ignored
                   ("EFFWA", "NSE", "SM", "", "Effwa Infra"),
                   ("SHELLY", "NSE", "SM", "", "Shelly Engineering Plastics Ltd")]


def test_not_found_reason_for_new_sme_listings():
    out = curated.resolve(curated.parse("Symbol,Series\nSHELLY,SM\nGHOST,\nHAL,\n"),
                          ListStore({"HAL.NS": bars(300)}))
    assert [r.reason for r in out] == [curated.NO_SOURCE, curated.NOT_ON_YAHOO, ""]
    assert curated.NO_SOURCE == "no data source (new SME listing)"
    assert out[0].as_dict()["reason"] == curated.NO_SOURCE
    result = section0_result()
    entries = result.candidates.attrs["curated"]["entries"]
    entries.append(dict(entry("SHELLY", status="not found", bars_=0), reason=curated.NO_SOURCE))
    lines = section0(tables.render(result, DAILY))
    assert "Not found on Yahoo (NSE or BSE): JJJ." in lines
    assert "Not found, no data source (new SME listing): SHELLY." in lines


def overlap(n_bse: int, n_nse: int, ratio: float = 1.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    idx = pd.bdate_range("2025-01-01", periods=n_bse, name="date")
    bse = pd.DataFrame({"close": np.linspace(50.0, 90.0, n_bse)}, index=idx)
    return bse.iloc[n_bse - n_nse:] * ratio, bse


def test_short_nse_history_gets_bse_bars_in_front():
    spels_nse, spels_bse = overlap(800, 48)                  # 48 NSE bars: under MIN_BARS on its own
    kpl_nse, kpl_bse = overlap(900, 79)
    odd_nse, odd_bse = overlap(500, 70, ratio=1.3)           # BSE closes 30% apart: refused
    store_ = ListStore({"SPELS.NS": spels_nse, "SPELS.BO": spels_bse, "KPL.NS": kpl_nse, "ODD.NS": odd_nse,
                        "HAL.NS": bars(300)}, yahoo={"KPL.BO": kpl_bse, "ODD.BO": odd_bse})
    out = {r.entry.name: r for r in curated.resolve(curated.parse("SPELS.NS\nKPL.NS\nODD\nHAL\n"), store_)}
    spels, kpl, odd = out["SPELS"], out["KPL"], out["ODD"]
    assert (spels.ticker, spels.bars, spels.bse_rows, spels.symbol) == ("SPELS.NS", 800, 752, "SPELS")
    assert (kpl.ticker, kpl.bars, kpl.bse_rows) == ("KPL.NS", 900, 821)
    assert (odd.ticker, odd.bars, odd.bse_rows) == ("ODD.NS", 70, 0) and "median" in odd.splice
    assert out["HAL"].bse_rows == 0 and out["HAL"].splice == ""             # 300 NSE bars: no splice
    assert ["KPL.BO", "ODD.BO"] in store_.asked                             # BSE history downloaded once
    assert curated.summary(list(out.values())) == ("4 listed, 4 resolved (0 SME/BE, 0 via BSE, "
                                                   "2 with BSE history)")
    assert "+752 BSE bars" in curated.show(list(out.values()), curated.Path("curated.csv"), dt.date(2026, 12, 4))


def test_scan_uses_the_spliced_history_for_curated_stocks(store):  # noqa: F811
    daily_store, _frames = store
    eq = daily_store.root / "equities"
    full = walk(400, seed=8).rename(columns=str.capitalize)
    full.iloc[-45:].to_parquet(eq / "SPELS.NS.parquet")     # 45 NSE bars
    full.to_parquet(eq / "SPELS.BO.parquet")                 # BSE: the whole history
    plain, _ = scan(settings(), update=False, symbols=["SPELS"], store=daily_store, backtest=False,
                    always=["SPELS"])
    assert plain.attrs["skipped"] == {"too_few_bars": 1} and plain.attrs["spliced"] == []
    mine, _ = scan(settings(), update=False, symbols=["SPELS"], store=daily_store, backtest=False,
                   always=["SPELS"], splice=["SPELS"])
    assert mine.attrs["eligible"] == ["SPELS"] and mine.attrs["spliced"] == ["SPELS"]
    assert mine.attrs["skipped"] == {}


def test_spliced_stock_is_flagged_bse_history():
    result = section0_result()
    result.candidates.attrs["curated"]["entries"][0].update(bse_rows=700, bars=820)
    rows = {r["symbol"]: r for r in tables.curated_rows(result, DAILY)}
    assert "BSE history" in rows["AAA"]["flags"] and "new listing" not in rows["AAA"]["flags"]
    assert "BSE history" not in rows["BBB"]["flags"]
