"""Watch lists (pa_scanner/lists.py): config [[lists]], name lookup, former-listing history,
price breaks, the show = "all" section, focus, the journal's list column, `pa list`."""

from __future__ import annotations

import datetime as dt
import re

import numpy as np
import pandas as pd
import pytest

from pa_scanner import config, curated, daily, focus, journal, lists, names, tables, zones
from pa_scanner.progress import Reporter
from pa_scanner.scanner import scan
from pa_scanner.terminal import DIM
from test_cards import frame
from test_curated import ListStore, bars, entry
from test_levels_focus import setup
from test_scanner import settings, store, walk  # noqa: F401  (store is a fixture)
from test_tables import DAILY, INFO
from test_zones import last

VIDEO = ("Symbol,Name,Series,Call,When,Note\n"
         "KMEW,Knowledge Marine & Engineering Works,,BUY,now,\n"
         "YASHHV,Yash Highvoltage,SME,BUY,now; full SME lot,SME: symbol and exchange to be confirmed by name lookup\n"
         "PRICOL,Pricol,,WAIT,after demerger,demerger: watch for price break\n"
         "GHOSTCO,Ghost Company,,BUY,now,\n")


def directory(nse=(), sme=(), bse=()):
    """A names.Directory from (symbol, series, name[, code]) rows."""
    def df(rows, cols=("symbol", "series", "name")):
        return pd.DataFrame([dict(zip(cols, r)) for r in rows], columns=list(cols))
    return names.Directory(df(nse), df(sme), df(bse, ("symbol", "series", "name", "code")))


def days(start: str, n: int, close: float = 100.0) -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=n, name="date")
    return pd.DataFrame({"close": np.linspace(close, close * 1.2, n)}, index=idx)


# ---- 1. config: [[lists]] and the old [curated] -----------------------------------------------------------

def test_two_lists_loaded_from_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[curated]\nfile = "universe/curated.csv"\nmax_rows = 7\n\n'
                    '[[lists]]\nname = "My curated stocks"\nfile = "universe/curated.csv"\nshow = "firing"\n\n'
                    '[[lists]]\nname = "Video picks"\nfile = "universe/video_picks.csv"\nshow = "all"\n'
                    'about = "host\'s calls, not checked"\n')
    got = lists.load(path)
    assert [(w.name, w.show, w.curated, w.points, w.label, w.key, w.why) for w in got] == [
        ("My curated stocks", "firing", True, 2, "0", "curated", "curated"),
        ("Video picks", "all", False, 1, "0b", "video_picks", "video pick")]
    assert got[0].max_rows == 7                                   # [curated] fills what the entry leaves out
    assert got[1].path == lists.PROJECT_ROOT / "universe/video_picks.csv"
    assert config.load_settings(path).universe                    # [[lists]] is not a Settings key
    assert lists.find(got, "video PICKS") is got[1] and lists.find(got, "curated") is got[0]
    with pytest.raises(ValueError, match="No watch list"):
        lists.find(got, "nope")


def test_old_curated_config_still_works(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[curated]\nfile = "mine.csv"\nmax_rows = 3\nshow_watch = false\n')
    only = lists.load(path)
    assert [(w.name, w.file, w.max_rows, w.show_watch, w.curated, w.show) for w in only] == [
        ("My curated stocks", "mine.csv", 3, False, True, "firing")]
    path.write_text('[curated]\nfile = "mine.csv"\n\n[[lists]]\nname = "Video picks"\nfile = "v.csv"\nshow = "all"\n')
    assert [w.name for w in lists.load(path)] == ["My curated stocks", "Video picks"]     # [curated] first
    path.write_text('[curated]\nfile = "mine.csv"\n\n[[lists]]\nname = "Video picks"\nfile = "v.csv"\n\n'
                    '[[lists]]\nname = "Mine"\nfile = "mine.csv"\n')
    order = lists.load(path)
    assert [(w.name, w.curated, w.label, w.points) for w in order] == [("Video picks", False, "0", 1),
                                                                    ("Mine", True, "0b", 2)]
    for bad in ('[[lists]]\nname = "X"\nfile = "x.csv"\nshow = "some"\n', '[[lists]]\nfile = "x.csv"\n',
                '[[lists]]\nname = "X"\nfile = "x.csv"\ncolour = "red"\n',
                '[[lists]]\nname = "X"\nfile = "a.csv"\n[[lists]]\nname = "x"\nfile = "b.csv"\n'):
        path.write_text(bad)
        with pytest.raises(ValueError):
            lists.load(path)


def test_example_config_parses():
    path = lists.PROJECT_ROOT / "config.example.toml"
    assert [w.name for w in lists.load(path)] == ["My curated stocks", "Video picks"]
    assert config.load_settings(path) and config.load_daily(path)["universe"] == "all_nse"


# ---- 2. resolution: name lookup, write-back, former listings, price breaks ------------------------------------

def test_symbols_resolved_by_name_and_written_back(tmp_path):
    path = tmp_path / "video.csv"
    path.write_text(VIDEO)
    store_ = ListStore({"KMEW.NS": bars(300), "PRICOLLTD.NS": bars(300), "YASHHV.BO": bars(200)})
    names_ = directory(nse=[("KMEW", "EQ", "Knowledge Marine & Engineering Works Limited"),
                            ("PRICOLLTD", "EQ", "Pricol Limited")],
                       bse=[("YASHHV", "M", "Yash Highvoltage Limited", "544310")])
    wl = lists.WatchList(name="Video picks", file=str(path), show="all")
    out, written = lists.resolve_list(wl, store_, directory=names_, listing={})
    got = {r.entry.name: (r.ticker, r.name_check, r.renamed_from) for r in out}
    assert got == {"KMEW": ("KMEW.NS", "confirmed", ""), "YASHHV": ("YASHHV.BO", "confirmed", "YASHHV"),
                   "PRICOLLTD": ("PRICOLLTD.NS", "confirmed", "PRICOL"), "GHOSTCO": (None, "name not found", "")}
    pricol = next(r for r in out if r.entry.name == "PRICOLLTD")
    assert pricol.found_by == "name" and pricol.entry.call == "WAIT" and pricol.entry.when == "after demerger"
    assert written == ["YASHHV -> YASHHV.BO", "PRICOL -> PRICOLLTD"]
    rows = path.read_text().splitlines()                       # only the Symbol cell changed
    assert rows[2] == ("YASHHV.BO,Yash Highvoltage,SME,BUY,now; full SME lot,"
                       "SME: symbol and exchange to be confirmed by name lookup")
    assert rows[3] == "PRICOLLTD,Pricol,,WAIT,after demerger,demerger: watch for price break"
    assert lists.summary(out) == ("4 listed, 3 resolved (symbol YASHHV -> YASHHV.BO (BSE SME), PRICOL -> "
                                  "PRICOLLTD (by name, NSE); 3 names confirmed), not found: GHOSTCO")
    again, written = lists.resolve_list(wl, store_, directory=names_, listing={})
    assert written == [] and [r.ticker for r in again][:3] == ["KMEW.NS", "YASHHV.BO", "PRICOLLTD.NS"]


def test_name_lookup_never_guesses():
    two = directory(nse=[("ABC", "EQ", "Alpha Beta Limited"), ("ABCX", "BE", "Alpha Beta Ltd")])
    assert two.find("Alpha Beta")[0] is None and "several NSE matches" in two.find("Alpha Beta")[1]
    order = directory(nse=[("NSEONE", "EQ", "Same Co Limited")], sme=[("SMEONE", "SM", "Other Limited")],
                      bse=[("SAMECO", "B", "SAME CO LTD", "500001"), ("OTH", "M", "Other Limited", "540001")])
    assert order.find("Same Co")[0].symbol == "NSEONE"                    # NSE before BSE
    assert order.find("Other")[0].source == "NSE SME"
    cut = directory(bse=[("KMEW", "B", "Knowledge Marine & Engineering", "543273")])   # BSE: 30 characters
    assert cut.find("Knowledge Marine & Engineering Works")[0].code == "543273"
    assert names.matches("SJS Enterprises", "S.J.S. Enterprises Limited")
    assert names.matches("Acutaas Chemicals (formerly Ami Organics)", "Acutaas Chemicals Limited")
    assert names.matches("G N A Axles Ltd", "GNA Axles Limited")
    assert not names.matches("Aeroflex Industries", "Aeroflex Enterprises Limited")
    assert names.formerly("Acutaas Chemicals (formerly Ami Organics)") == "Ami Organics"
    store_ = ListStore({"HAL.NS": bars(300)})
    mismatch = curated.resolve(curated.parse("Symbol,Name\nHAL,Wrong Name Ltd\n"), store_)
    lists.name_lookup(mismatch, store_, directory(nse=[("HAL", "EQ", "Hindustan Aeronautics Limited")]), False)
    assert mismatch[0].name_check == "mismatch: listed as Hindustan Aeronautics Limited"
    assert mismatch[0].ticker == "HAL.NS" and not mismatch[0].renamed_from          # shown, nothing changed


def test_amiorg_to_acutaas_splice(tmp_path):
    path = tmp_path / "v.csv"
    path.write_text("Symbol,Name,Note\nACUTAAS,Acutaas Chemicals,old symbol AMIORG; name unconfirmed\n")
    assert curated.read_list(path)[0].former == "AMIORG"
    new = days("2025-06-02", 100, close=120.0)
    old = days("2023-02-13", 600, close=100.0)                  # ends 2025-05-30, close 120 -> 120: continuous
    store_ = ListStore({"ACUTAAS.NS": new}, yahoo={"AMIORG.NS": old})
    wl = lists.WatchList(name="V", file=str(path), show="all")
    res = lists.resolve_list(wl, store_, listing={}, write=False)[0][0]
    assert (res.ticker, res.former, res.former_rows, res.bars) == ("ACUTAAS.NS", "AMIORG.NS", 600, 700)
    assert ["AMIORG.NS", "AMIORG.BO", "ACUTAAS-SM.NS", "ACUTAAS.BO"] in store_.asked
    assert "ACUTAAS +600 AMIORG.NS bars" in lists.summary([res])
    jump = ListStore({"ACUTAAS.NS": new * 1.5}, yahoo={"AMIORG.NS": old})          # 50% apart: refused
    refused = lists.resolve_list(wl, jump, listing={}, write=False)[0][0]
    assert refused.former_rows == 0 and "close jumps" in refused.splice
    gone = ListStore({}, yahoo={"AMIORG.NS": old})                                 # no ACUTAAS data at all
    assert lists.resolve_list(wl, gone, listing={}, write=False)[0][0].ticker == "AMIORG.NS"


def test_scan_uses_the_former_listing(store):  # noqa: F811
    daily_store, _frames = store
    eq = daily_store.root / "equities"
    full = walk(400, seed=9).rename(columns=str.capitalize)
    full.iloc[-45:].to_parquet(eq / "ACUTAAS.NS.parquet")       # 45 bars under the new symbol
    full.iloc[:-45].to_parquet(eq / "AMIORG.NS.parquet")        # the rest under the old one
    mine, _ = scan(settings(), update=False, symbols=["ACUTAAS"], store=daily_store,
                   backtest=False, always=["ACUTAAS"], splice={"ACUTAAS": "AMIORG.NS"})
    assert mine.attrs["eligible"] == ["ACUTAAS"] and mine.attrs["spliced"] == ["ACUTAAS"]


def test_kmew_history_gap_gets_the_earlier_history():
    nse = days("2024-12-06", 300, close=500.0)
    bse = pd.concat([days("2021-03-22", 900, close=100.0).iloc[:-1], nse])           # BSE SME years, then the same
    bse = bse[~bse.index.duplicated()]
    store_ = ListStore({"KMEW.NS": nse}, yahoo={"KMEW.BO": bse})
    wl_res = curated.resolve(curated.parse("KMEW\n"), store_)
    lists.former_history(wl_res, store_, listing={"KMEW.NS": dt.date(2024, 11, 14)})   # starts 15 sessions late
    res = wl_res[0]
    assert res.bse_rows == len(bse[bse.index < nse.index[0]]) and res.bars == res.bse_rows + 300
    assert ["KMEW-SM.NS", "KMEW.BO"] in store_.asked                # the SME series first, then BSE
    fine = ListStore({"KMEW.NS": nse}, yahoo={"KMEW.BO": bse})
    same = curated.resolve(curated.parse("KMEW\n"), fine)
    lists.former_history(same, fine, listing={"KMEW.NS": dt.date(2024, 12, 6)})       # no gap: nothing tried
    assert same[0].bse_rows == 0 and fine.asked == []


def test_price_break_flag_after_a_demerger():
    class BreakStore(ListStore):
        def load(self, ticker):
            out = super().load(ticker).copy()
            out.attrs["price_break"] = "2027-01-12"
            return out
    res = curated.resolve(curated.parse("Symbol,Note\nPRICOLLTD,demerger: watch for price break\n"),
                          BreakStore({"PRICOLLTD.NS": bars(80)}))
    lists.price_breaks(res, BreakStore({"PRICOLLTD.NS": bars(80)}))
    assert res[0].price_break == "2027-01-12"
    e = res[0].as_dict()
    assert lists.break_flag(e) == "demerger break 12 Jan"
    assert lists.break_flag(dict(e, note="")) == "price break 12 Jan" and lists.break_flag({}) == ""
    old = curated.resolve(curated.parse("X\n"), BreakStore({"X.NS": bars(300)}))
    lists.price_breaks(old, BreakStore({"X.NS": bars(300)}))
    assert old[0].price_break == ""                                 # 300 bars since: not recent


# ---- 3. the sections ----------------------------------------------------------------------------------------

def info(name, entries, curated_=False, show="firing", label="0", about=""):
    return {"name": name, "entries": entries, "show": show, "curated": curated_, "label": label,
            "key": "curated" if curated_ else name.lower().replace(" ", "_"), "points": 2 if curated_ else 1,
            "why": "curated" if curated_ else name.lower().rstrip("s"), "max_rows": 0, "show_watch": True,
            "about": about, "summary": "", "file": f"{name}.csv"}


def pick(name, call="BUY", **kw):
    return dict(entry(name, **kw), call=call, when="now")


def lists_result():
    cands = [setup("MINE", 100.0, 100.2, 98.0, total=8),            # in both lists
             setup("PICK", 100.0, 100.3, 98.0, total=12),           # a BUY pick: focus, +1, "video pick"
             setup("WAITER", 100.0, 100.1, 98.5, total=25),         # a WAIT pick: dim, never in focus
             setup("FAR", 100.0, 103.0, 99.0),                      # a valid entry 3% away
             setup("OTHER", 100.0, 100.4, 98.0, total=20)]          # in no list
    c = frame(cands)
    c.attrs["early"] = []
    curated_info = info("My curated stocks", [entry("MINE"), entry("CUR2")], curated_=True)
    video = info("Video picks", [pick("MINE"), pick("PICK"), pick("WAITER", "WAIT"), pick("FAR"), pick("QUIET"),
                                 pick("DOWN"), dict(pick("GONE", status="not found", bars_=0), name_check="name not found")],
                 show="all", label="0b", about="host's calls, not checked")
    c.attrs["curated"] = curated_info
    c.attrs["lists"] = [curated_info, video]
    c.attrs["eligible"] = ["MINE", "CUR2", "PICK", "WAITER", "FAR", "QUIET", "DOWN", "OTHER"]
    c.attrs["curated_events"] = {"QUIET": {"events": [], "close": 110.0, "cloud_top": np.nan, "state": {"ema": 105.0}},
                                 "DOWN": {"events": [], "close": 150.0, "cloud_top": np.nan, "state": {"ema": 140.0}}}
    zrows = pd.DataFrame([zones.zone_row("QUIET", last(close=110.0, swing=1, internal=1, in_event="BOS_UP",
                                                       in_bars=30)),
                          zones.zone_row("DOWN", last(close=150.0, swing=-1, internal=-1))])
    return daily.DailyResult(c, zrows, dict(INFO))


def section(text: str, title: str) -> list[str]:
    return text.split(title)[1].split("\n---- ")[0].splitlines()[1:]


def test_show_all_prints_every_row_with_call_and_state():
    text = tables.render(lists_result(), DAILY)
    heads = [x.split(" (")[0].strip("- ") for x in text.splitlines() if x.startswith("---- ")]
    assert heads[:3] == ["0. MY CURATED STOCKS", "0b. VIDEO PICKS", "1. PRICE ACTION + SMC SETUPS"]
    lines = section(text, "0b. VIDEO PICKS")
    assert lines[0] == "Video picks (host's calls, not checked): 7 stocks; shown above: MINE"
    assert lines[1].split() == ["#", "STOCK", "CALL", "CLOSE", "WHAT", "ENTRY", "TO", "ENT", "SL", "SL%", "T1", "T2",
                                "T3", "REASON", "FLAGS"]
    rows = lines[2:]
    assert [x.split()[1] for x in rows] == ["WAITER", "PICK", "FAR", "QUIET", "DOWN", "GONE"]   # entries by TO ENT
    assert rows[0].split()[2] == "WAIT" and rows[1].split()[2] == "BUY" and " SETUP " in rows[1]
    quiet = {x.split()[1]: x for x in rows[3:]}
    assert re.search(r"QUIET\s+BUY\s+110\.00\s+-\s+in discount, no turn yet", quiet["QUIET"])
    assert quiet["DOWN"].rstrip().endswith("downtrend") and quiet["GONE"].rstrip().endswith("name not found")
    s1 = "\n".join(section(text, "1. PRICE ACTION + SMC SETUPS"))
    assert "OTHER" in s1 and not any(s in s1 for s in ("MINE", "PICK", "WAITER", "FAR"))   # list stocks: 0 / 0b only
    assert "Video picks 4 of 7 with a signal" in daily.scan_text(lists_result(), DAILY)
    assert max(len(x) for x in text.splitlines()) <= tables.LINE_WIDTH


def test_stock_in_both_lists_shown_once_with_also():
    text = tables.render(lists_result(), DAILY)
    first, second = section(text, "0. MY CURATED STOCKS"), section(text, "0b. VIDEO PICKS")
    mine = [x for x in first + second if re.match(r"\s*\d+\s+MINE\s", x)]
    assert len(mine) == 1 and mine[0] in first and mine[0].rstrip().endswith("Video picks")


def test_wait_never_in_focus_and_dim():
    result = lists_result()
    secs = tables.sections(result, DAILY)
    views = tables.list_views(result, DAILY, secs)
    picked = focus.pick(secs, [r for v in views for r in v["rows"]], {"max_rows": 10})
    assert [r["symbol"] for r in picked] == ["MINE", "PICK", "OTHER"]
    assert picked[0]["points"] == 2 and picked[1]["points"] == 1 and picked[1]["why"].startswith("video pick, ")
    assert "WAITER" not in [r["symbol"] for r in picked]                    # the best score, but WAIT
    color = tables.render(result, DAILY, color=True)
    waiter = next(x for x in section(color, "0b. VIDEO PICKS") if "WAITER" in x)
    assert waiter.startswith(DIM)
    for e in result.candidates.attrs["lists"][1]["entries"]:
        e["call"] = "BUY"
    views = tables.list_views(result, DAILY, tables.sections(result, DAILY))
    assert "WAITER" in [r["symbol"] for r in focus.pick(secs, [r for v in views for r in v["rows"]], {"max_rows": 10})]


def test_list_csv_has_every_stock(tmp_path):
    folder = tables.write_csvs(lists_result(), DAILY, tmp_path)
    out = pd.read_csv(folder / "video_picks.csv", keep_default_na=False)
    assert sorted(out["stock"]) == sorted(["MINE", "PICK", "WAITER", "FAR", "QUIET", "DOWN", "GONE"])
    assert set(out.loc[out["stock"] == "MINE", "shown_in"]) == {"an earlier list"}
    assert out.loc[out["stock"] == "QUIET", "reason"].item() == "in discount, no turn yet"
    assert out.loc[out["stock"] == "WAITER", "call"].item() == "WAIT"
    assert (folder / "curated.csv").exists()


# ---- 4. journal ---------------------------------------------------------------------------------------------

def test_journal_list_column_and_group(tmp_path):
    path = tmp_path / "j.csv"
    base = {c: "" for c in journal.COLUMNS}
    journal._rewrite([dict(base, kind="random", symbol="Z", setup="random", signal_date="2026-12-04",
                           added_on="2026-12-04")], path)
    result = lists_result()
    c = result.candidates
    assert journal.record(c, store=None, path=path)["signals"] == 5
    rows = {r["symbol"]: r for r in journal.read(path)}
    assert (rows["PICK"]["list"], rows["PICK"]["curated"]) == ("Video picks", "false")
    assert (rows["MINE"]["list"], rows["MINE"]["curated"]) == ("Video picks", "true")
    assert rows["OTHER"]["list"] == "" and rows["Z"]["list"] == ""
    groups = dict(journal.module_rows(journal.frame(path)))
    assert sorted(groups["Video picks"]["symbol"]) == ["FAR", "MINE", "PICK", "WAITER"]
    assert list(groups["curated"]["symbol"]) == ["MINE"]
    assert any(x.startswith("Video picks ") for x in journal.module_table(journal.frame(path)))
    empty = dict(journal.module_rows(journal.frame(path), watch=["Video picks", "Other list"]))
    assert len(empty["Other list"]) == 0 and len(empty["Video picks"]) == 4     # a configured list, no rows yet
    assert "Other list" in journal.report(path, watch=["Other list"])


# ---- 5. pa list / pa stock -------------------------------------------------------------------------------------

def test_pa_list_commands(tmp_path, monkeypatch):
    from pa_scanner import cli
    mine, video = tmp_path / "mine.csv", tmp_path / "video.csv"
    mine.write_text("Symbol\nHAL\n")
    video.write_text("Symbol,Name,Call,When,Note\nKMEW,Knowledge Marine,BUY,now,\n")
    cfg = tmp_path / "pa.toml"
    cfg.write_text(f'[curated]\nfile = "{mine}"\n\n[[lists]]\nname = "Video picks"\nfile = "{video}"\nshow = "all"\n')
    opt = ["--config", str(cfg)]
    monkeypatch.setattr(cli, "_store", lambda s: ListStore({"HAL.NS": bars(300), "KMEW.NS": bars(300)}))
    assert cli.main(["list", "Video picks", "add", "sjs", "buy", *opt]) == "Added SJS to video.csv"
    assert video.read_text().splitlines()[-1] == "SJS,,BUY,,"
    text = cli.main(["list", *opt])
    assert re.search(r"0\s+My curated stocks\s+\S*mine\.csv\s+firing\s+1\s+1\s+-", text)
    assert re.search(r"0b\s+Video picks\s+\S*video\.csv\s+all\s+2\s+1\s+SJS", text)
    one = cli.main(["list", "video picks", *opt])
    assert one.startswith("VIDEO PICKS | ") and "CALL" in one and "Video picks: 2 listed, 1 resolved" in one
    assert cli.main(["list", "Video picks", "remove", "SJS", *opt]) == "Removed SJS from video.csv"
    assert cli.main(["curated", "add", "TCS", *opt]) == "Added TCS to mine.csv"          # pa curated unchanged
    with pytest.raises(SystemExit):
        cli.main(["list", "Nope", *opt])
    assert lists.stock_lines("KMEW", lists.load(cfg)) == ["  Lists       Video picks: BUY; when: now"]
    assert lists.stock_lines("TITAN", lists.load(cfg)) == []


def test_daily_run_resolves_every_list(tmp_path, monkeypatch):
    calls = []

    def collect(settings_, **kw):
        calls.append((kw["always"], kw["splice"]))
        c = frame([setup("HAL", 100.0, 100.2, 98.0)])
        c.attrs.update(data_as_of="2026-12-04")
        return pd.DataFrame(), c

    monkeypatch.setattr(daily.zones, "collect", collect)
    monkeypatch.setattr(daily.journal, "record", lambda *a, **k: {})
    monkeypatch.setattr(daily, "load_universe", lambda name: ["HAL"])
    mine, video = tmp_path / "mine.csv", tmp_path / "video.csv"
    mine.write_text("Symbol,Theme\nHAL.NS,defence_aerospace\n")
    video.write_text("Symbol,Call\nHAL,BUY\nKMEW,BUY\n")
    store_ = ListStore({"HAL.NS": bars(300), "KMEW.NS": bars(300)})
    watch = [lists.WatchList(name="My curated stocks", file=str(mine), curated=True),
             lists.WatchList(name="Video picks", file=str(video), show="all", position=1)]
    s = config.Settings(disabled_setups=[])
    out = daily.run(s, DAILY, store_, Reporter.silent(), tmp_path / "out", lists_cfg=watch)
    assert calls == [(["HAL", "KMEW"], [])]                       # every list's stocks, once each
    infos = out.candidates.attrs["lists"]
    assert [i["name"] for i in infos] == ["My curated stocks", "Video picks"]
    assert infos[1]["summary"] == "2 listed, 2 resolved, not found: none"
    assert infos[1]["entries"][0]["theme"] == "defence_aerospace"          # borrowed from the curated list
    assert out.candidates.attrs["curated"] is infos[0]
