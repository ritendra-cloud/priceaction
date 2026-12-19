"""Watch lists (pa_scanner/lists.py): config [[lists]], name lookup, former-listing history,
price breaks, the show = "all" section, focus, the journal's list column, `pa list`."""

from __future__ import annotations

import datetime as dt
import re

import numpy as np
import pandas as pd
import pytest

from pa_scanner import config, curated, daily, focus, journal, levels, lists, names, tables, watch_plan, zones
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
                       "SME: symbol and exchange to be confirmed by name lookup; symbol was YASHHV")
    assert rows[3] == "PRICOLLTD,Pricol,,WAIT,after demerger,demerger: watch for price break; symbol was PRICOL"
    fixed = ("YASHHV -> YASHHV.BO = Yash Highvoltage Limited (BSE SME), confirmed; PRICOL -> PRICOLLTD = "
             "Pricol Limited (NSE), {}confirmed; 3 names confirmed")
    assert lists.summary(out) == f"4 listed, 3 resolved ({fixed.format('found by name, ')}), not found: GHOSTCO"
    again, written = lists.resolve_list(wl, store_, directory=names_, listing={})
    assert written == [] and [r.ticker for r in again][:3] == ["KMEW.NS", "YASHHV.BO", "PRICOLLTD.NS"]
    assert lists.summary(again) == f"4 listed, 3 resolved ({fixed.format('')}), not found: GHOSTCO"   # remembered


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
    assert f"KMEW +{res.bse_rows:,} BSE bars before 6 Dec 2024, NSE bars from then on" in lists.summary(wl_res)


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


def plan_of(kind: str, close: float, entry: float, sl: float, invalid: str = "") -> dict:
    """A watch_plan.plan dict (T1-T3 at 1R-3R)."""
    r = entry - sl
    return {"kind": kind, "order": "limit" if kind == "PB" else "stop", "close": close, "entry": entry, "sl": sl,
            "sl_pct": r / entry * 100, "t1": round(entry + r, 2), "t2": round(entry + 2 * r, 2),
            "t3": round(entry + 3 * r, 2), "t3_basis": "3R", "flags": ["plan"], "how": [f"{kind} for the test"],
            "invalid": invalid}


def lists_result():
    cands = [setup("MINE", 100.0, 100.2, 98.0, total=8),            # in both lists
             setup("PICK", 100.0, 100.3, 98.0, total=12),           # a BUY pick: focus, +1, "video pick"
             setup("WAITER", 100.0, 100.1, 98.5, total=25),         # a WAIT pick: dim, never in focus
             setup("FAR", 100.0, 103.0, 99.0),                      # a valid entry 3% away
             setup("WIDE", 100.0, 100.5, 86.0),                     # SL 14%: fails the check (ACUTAAS)
             setup("OTHER", 100.0, 100.4, 98.0, total=20)]          # in no list
    c = frame(cands)
    c.attrs["early"] = []
    curated_info = info("My curated stocks", [entry("MINE"), entry("CUR2")], curated_=True)
    video = info("Video picks", [pick("MINE"), pick("PICK"), pick("WAITER", "WAIT"), pick("FAR"), pick("QUIET"),
                                 pick("DOWN"), pick("WIDE"), pick("BADPLAN"),
                                 dict(pick("GONE", status="not found", bars_=0), name_check="name not found")],
                 show="all", label="0b", about="host's calls, not checked")
    c.attrs["curated"] = curated_info
    c.attrs["lists"] = [curated_info, video]
    c.attrs["eligible"] = ["MINE", "CUR2", "PICK", "WAITER", "FAR", "QUIET", "DOWN", "WIDE", "BADPLAN", "OTHER"]
    c.attrs["curated_events"] = {
        "QUIET": {"events": [], "close": 110.0, "cloud_top": np.nan, "state": {"ema": 105.0},
                  "plan": plan_of("PB", 110.0, 107.5, 106.0)},           # 2.5 above a 1.5 R: fine for a limit
        "DOWN": {"events": [], "close": 150.0, "cloud_top": np.nan, "state": {"ema": 160.0},
                 "plan": plan_of("BRK", 150.0, 151.0, 141.0)},
        "BADPLAN": {"events": [], "close": 100.0, "cloud_top": np.nan, "state": {"ema": 98.0},
                    "plan": plan_of("PB", 100.0, 95.0, 80.0, invalid="SL too wide")}}
    zrows = pd.DataFrame([zones.zone_row("QUIET", last(close=110.0, swing=1, internal=1, in_event="BOS_UP",
                                                       in_bars=30)),
                          zones.zone_row("DOWN", last(close=150.0, swing=-1, internal=-1))])
    return daily.DailyResult(c, zrows, dict(INFO))


def section(text: str, title: str) -> list[str]:
    return text.split(title)[1].split("\n---- ")[0].splitlines()[1:]


def video_rows(text: str) -> dict[str, str]:
    return {x.split()[1]: x for x in section(text, "0b. VIDEO PICKS")[2:]}


def test_show_all_keeps_every_stock_with_levels():
    text = tables.render(lists_result(), DAILY)
    heads = [x.split(" (")[0].strip("- ") for x in text.splitlines() if x.startswith("---- ")]
    assert heads[:3] == ["0. MY CURATED STOCKS", "0b. VIDEO PICKS", "1. PRICE ACTION + SMC SETUPS"]
    lines = section(text, "0b. VIDEO PICKS")
    assert lines[0] == "Video picks (host's calls, not checked): 9 stocks"          # no "shown above"
    assert lines[1].split() == ["#", "STOCK", "CALL", "CLOSE", "WHAT", "PLAN", "ENTRY", "TO", "ENT", "SL", "SL%",
                                "T1", "T2", "T3", "REASON", "FLAGS", "ALSO"]
    rows = lines[2:]
    assert len(rows) == 9                                                # exactly the list's stocks
    # within +/-2% first (closest first), then the rest by distance, then no data
    assert [x.split()[1] for x in rows] == ["WAITER", "MINE", "PICK", "WIDE", "DOWN", "QUIET", "FAR", "BADPLAN",
                                            "GONE"]
    got = video_rows(text)
    assert re.search(r"QUIET\s+BUY\s+110\.00\s+-\s+PB\s+107\.50p\s+-2\.3%\s+106\.00\s+1\.4", got["QUIET"])
    assert re.search(r"in discount, no turn yet\s+plan$", got["QUIET"])
    assert re.search(r"DOWN\s+BUY\s+150\.00\s+-\s+BRK\s+151\.00p\s+\+0\.7%", got["DOWN"])
    assert re.search(r"downtrend\s+plan$", got["DOWN"])
    assert re.search(r"WIDE\s+BUY\s+100\.00\s+SETUP\s+SET\s+100\.50\s+\+0\.5%\s+86\.00\s+14\.4", got["WIDE"])
    assert "SL wide 14%" in got["WIDE"]                                     # numbers kept, reason in FLAGS
    assert re.search(r"-\s+PB\s+95\.00p\s+-5\.0%\s+80\.00\s+15\.8.*SL wide 16%, plan", got["BADPLAN"])
    assert re.search(r"GONE\s+BUY\s+-\s+-\s+no data \(name not found\)$", got["GONE"])  # blank only without data
    assert got["WIDE"].rstrip().endswith("SL wide 14%") and "wide SL" not in got["WIDE"]   # FLAGS: 22 characters
    assert got["PICK"].split()[4:6] == ["SETUP", "SET"]
    s1 = "\n".join(section(text, "1. PRICE ACTION + SMC SETUPS"))
    assert "OTHER" in s1 and not any(s in s1 for s in ("MINE", "PICK", "WAITER", "FAR"))   # list stocks: 0 / 0b only
    assert "Video picks 4 of 9 with a signal, 3 with a plan" in daily.scan_text(lists_result(), DAILY)
    assert max(len(x) for x in text.splitlines()) <= tables.LINE_WIDTH


def test_show_all_keeps_a_stock_that_is_also_curated():
    text = tables.render(lists_result(), DAILY)
    first = [x for x in section(text, "0. MY CURATED STOCKS") if re.match(r"\s*\d+\s+MINE\s", x)]
    second = video_rows(text)["MINE"]
    assert len(first) == 1 and first[0].rstrip().endswith("0b")            # curated row: ALSO 0b
    assert second.rstrip().endswith("0 curated")                           # 0b row: where else


def test_wait_and_flagged_rows_never_in_focus_and_dim():
    result = lists_result()
    secs = tables.sections(result, DAILY)
    views = tables.list_views(result, DAILY, secs)
    picked = focus.pick(secs, [r for v in views for r in v["rows"]], {"max_rows": 10})
    assert [r["symbol"] for r in picked] == ["MINE", "PICK", "OTHER"]
    assert picked[0]["points"] == 2 and picked[1]["points"] == 1 and picked[1]["why"].startswith("video pick, ")
    assert "WAITER" not in [r["symbol"] for r in picked]                    # the best score, but WAIT
    video = next(v for v in views if v["info"]["name"] == "Video picks")["rows"]
    flagged = {r["symbol"]: r for r in video if r.get("check")}
    assert set(flagged) == {"WIDE", "BADPLAN"} and all(r["no_focus"] for r in flagged.values())
    assert all(r["no_focus"] for r in video if r.get("plan_kind"))         # a plan is not a setup
    color = tables.render(result, DAILY, color=True)
    waiter = next(x for x in section(color, "0b. VIDEO PICKS") if "WAITER" in x)
    assert waiter.startswith(DIM)
    for e in result.candidates.attrs["lists"][1]["entries"]:
        e["call"] = "BUY"
    views = tables.list_views(result, DAILY, tables.sections(result, DAILY))
    assert "WAITER" in [r["symbol"] for r in focus.pick(secs, [r for v in views for r in v["rows"]], {"max_rows": 10})]


def test_list_csv_has_every_stock_with_levels(tmp_path):
    folder = tables.write_csvs(lists_result(), DAILY, tmp_path)
    out = pd.read_csv(folder / "video_picks.csv", keep_default_na=False)
    assert list(out["stock"]) == ["WAITER", "MINE", "PICK", "WIDE", "DOWN", "QUIET", "FAR", "BADPLAN", "GONE"]
    quiet = out[out["stock"] == "QUIET"].iloc[0]
    assert (quiet["plan"], float(quiet["entry"]), quiet["reason"], quiet["how"]) == (
        "PB", 107.5, "in discount, no turn yet", "PB for the test")
    assert out.loc[out["stock"] == "WIDE", "check"].item() == "SL too wide"
    assert out.loc[out["stock"] == "WAITER", "call"].item() == "WAIT"
    assert out.loc[out["stock"] == "MINE", "also"].item() == "0 curated"
    assert (folder / "curated.csv").exists()


# ---- watch plans (pa_scanner/watch_plan.py) on hand-made bars --------------------------------------------------

def plan_bars(close=120.0, ema=110.0, atr=2.0, n=30, high=None, low=None) -> pd.DataFrame:
    idx = pd.bdate_range("2026-11-02", periods=n, name="date")
    c = np.full(n, close)
    return pd.DataFrame({"open": c, "high": c + 1 if high is None else high, "low": c - 1 if low is None else low,
                         "close": c, "ema": ema, "atr": atr}, index=idx)


def plan_features(n=30, events=None, **last) -> dict:
    """Feature arrays: nan except the last bar's ``last`` values; ``events``: {(column, bar): value}."""
    F = {}
    for k, v in last.items():
        F[k] = np.full(n, np.nan)
        F[k][-1] = v
    for (column, bar), value in (events or {}).items():
        if column not in F:
            F[column] = np.array([""] * n, dtype=object) if isinstance(value, str) else np.full(n, np.nan)
        F[column][bar] = value
    return F


SUPPORTS = dict(internal_bull_ob_top=115.0, internal_bull_ob_bottom=112.0, w_bull_ob_top=118.0, w_bull_ob_bottom=116.0,
                trailing_top=140.0, trailing_bottom=90.0, internal_low_level=113.0, swing_high_level=125.0)
BROKE = {("internal_event", 20): "BOS_UP", ("internal_high_level", 20): 117.0}


def test_pb_plan_picks_the_highest_support_below_the_close():
    p = watch_plan.plan(plan_bars(), plan_features(events=BROKE, **SUPPORTS))
    assert (p["kind"], p["order"], p["entry"], p["sl"], p["t1"], p["t2"]) == ("PB", "limit", 118.05, 115.95, 120.15,
                                                                             122.25)
    assert (p["t3"], p["t3_basis"], p["invalid"], p["flags"]) == (125.0, "swing high 125.00", "", ["plan"])
    assert p["how"][1] == "entry 118.05 = bull OB top 118.00 (wugamlo) + tick"
    assert p["how"][2] == "SL 115.95 = OB bottom 116.00 - tick"
    assert "broken high 117.00 (internal BOS up 30 Nov)" in p["how"][3]          # the other supports
    lines = watch_plan.report_lines(p)                                            # pa stock
    assert lines[0].startswith("Watch plan (not a setup") and "entry 118.05p, SL 115.95 (1.8%)" in lines[1]
    assert lines[3] == "        entry 118.05 = bull OB top 118.00 (wugamlo) + tick"
    # without the wugamlo block: the broken high (117 > the internal OB's 115), SL under the pivot low below it;
    # T3 the range high 140 is beyond 5R: capped
    no_w = {k: v for k, v in SUPPORTS.items() if not k.startswith("w_")}
    p = watch_plan.plan(plan_bars(), plan_features(events=BROKE, **no_w))
    assert (p["entry"], p["sl"], p["t2"]) == (117.05, 112.95, 125.25)
    assert p["how"][1:3] == ["entry 117.05 = broken high 117.00 (internal BOS up 30 Nov) + tick",
                             "SL 112.95 = pivot low 113.00 - tick"]
    assert (p["t3"], p["flags"]) == (137.55, ["plan", "T3 capped"]) and p["t3_basis"].endswith("capped at 5R")
    # only the 20 EMA: SL = 20 EMA - 1 ATR(14) - tick; 8% above the entry passes for a limit, not for a stop
    p = watch_plan.plan(plan_bars(), plan_features())
    assert (p["entry"], p["sl"], p["t3_basis"], p["invalid"]) == (110.05, 107.95, "3R", "")
    assert levels.check_levels("BUY", 120.0, 110.05, 107.95, p["t1"], p["t2"], p["t3"]) == (False, levels.RAN_PAST)
    p = watch_plan.plan(plan_bars(close=710.95, ema=702.302, atr=29.71), plan_features())     # off the tick
    assert p["how"][1:3] == ["entry 702.40 = 20 EMA 702.30 (702.35 on the tick) + tick",
                             "SL 672.50 = 20 EMA - 1 ATR(14) 672.59 (672.55 on the tick) - tick"]


def test_brk_plan_below_the_20_ema():
    high = np.full(30, 101.0)
    low = np.full(30, 99.0)
    low[-10] = 95.0                                   # the 10-bar low
    p = watch_plan.plan(plan_bars(close=100.0, ema=105.0, high=high, low=low), plan_features())
    assert (p["kind"], p["order"], p["entry"], p["sl"]) == ("BRK", "stop", 105.05, 94.95)
    assert p["how"][1:3] == ["entry 105.05 = 20 EMA 105.00 + tick", "SL 94.95 = 10-bar low 95.00 - tick"]
    high[-3] = 108.0                                  # a 5-bar high above the EMA
    low[-11] = 50.0                                   # 11 bars ago: not in the 10-bar low
    p = watch_plan.plan(plan_bars(close=100.0, ema=105.0, high=high, low=low), plan_features())
    assert (p["entry"], p["sl"], p["how"][1]) == (108.05, 94.95, "entry 108.05 = 5-bar high 108.00 + tick")


def test_a_failed_plan_keeps_its_numbers():
    p = watch_plan.plan(plan_bars(atr=20.0), plan_features())                # SL = 110 - 20: 18% away
    assert (p["entry"], p["sl"], p["invalid"]) == (110.05, 89.95, levels.TOO_WIDE)
    assert levels.fail_flag(p["invalid"], p["entry"], p["sl"], p["close"]) == "SL wide 18%"
    assert levels.fail_flag(levels.TOO_FAR, 112.0, 100.0, 100.0) == "entry far +12%"
    assert levels.check_levels("BUY", 100.0, 88.0, 87.0, 89.0, 90.0, 91.0, order="limit") == (False, levels.TOO_FAR)
    assert "NOT VALID: SL wide 18%" in watch_plan.report_lines(p)[1]


# ---- 4. journal ---------------------------------------------------------------------------------------------

def test_journal_list_column_and_group(tmp_path):
    path = tmp_path / "j.csv"
    base = {c: "" for c in journal.COLUMNS}
    journal._rewrite([dict(base, kind="random", symbol="Z", setup="random", signal_date="2026-12-04",
                           added_on="2026-12-04")], path)
    result = lists_result()
    c = result.candidates
    plans = journal.plan_rows(tables.plan_rows(result, DAILY), c)
    assert [(r["symbol"], r["setup"], r["list"]) for r in plans] == [("DOWN", "plan_brk", "Video picks"),
                                                                       ("QUIET", "plan_pb", "Video picks")]
    added = journal.record(c, store=None, path=path, plans=plans)
    assert (added["signals"], added["plans"]) == (5, 2)                 # WIDE and BADPLAN: not logged
    rows = {r["symbol"]: r for r in journal.read(path)}
    assert (rows["PICK"]["list"], rows["PICK"]["curated"]) == ("Video picks", "false")
    assert (rows["MINE"]["list"], rows["MINE"]["curated"]) == ("Video picks", "true")
    assert rows["OTHER"]["list"] == "" and rows["Z"]["list"] == ""
    assert (rows["QUIET"]["kind"], rows["QUIET"]["list"], rows["QUIET"]["stop"]) == ("plan", "Video picks", "106.00")
    groups = dict(journal.module_rows(journal.frame(path)))
    assert sorted(groups["Video picks"]["symbol"]) == ["FAR", "MINE", "PICK", "WAITER"]   # plans apart
    assert sorted(groups["Video picks plans"]["symbol"]) == ["DOWN", "QUIET"]
    assert list(groups["curated"]["symbol"]) == ["MINE"]
    assert not set(groups["all but random"]["symbol"]) & {"DOWN", "QUIET"}
    assert "Video picks plans" in journal.report(path, plans=["Video picks"])
    assert any(x.startswith("Video picks ") for x in journal.module_table(journal.frame(path)))
    empty = dict(journal.module_rows(journal.frame(path), watch=["Video picks", "Other list"]))
    assert len(empty["Other list"]) == 0 and len(empty["Video picks"]) == 4     # a configured list, no rows yet
    assert "Other list" in journal.report(path, watch=["Other list"])


def test_journal_pb_plan_fills_only_when_the_low_reaches_it():
    idx = pd.bdate_range("2026-12-01", periods=8, name="date")
    row = {"symbol": "QUIET", "side": "BUY", "setup": "plan_pb", "kind": "plan", "signal_date": "2026-12-01",
           "entry": "100.00", "stop": "98.00", "t1": "102.00", "t2": "104.00", "t3": "106.00", "expiry": ""}

    def bars_(lows, opens=None):
        n = len(idx)
        lows = list(lows) + [101.0] * (n - len(lows))
        opens = list(opens or []) + [101.5] * (n - len(opens or []))
        return pd.DataFrame({"open": opens, "high": [103.0] * n, "low": lows, "close": [102.5] * n}, index=idx)
    out = journal.resolve(row, bars_([101.0, 100.5, 99.8]), expiry_bars=5)      # bar 2: the low reaches 100
    assert (out["fill_date"], out["fill"]) == ("2026-12-03", "100.00")
    gap = journal.resolve(row, bars_([101.0, 98.5], opens=[101.5, 99.0]), expiry_bars=5)
    assert gap["fill"] == "99.00"                                     # opens below the limit: filled at the open
    never = journal.resolve(row, bars_([101.0] * 8), expiry_bars=5)
    assert never["status"] == "expired"                               # the high passed 100 every day: no fill
    brk = journal.resolve(dict(row, setup="plan_brk", entry="102.50", stop="99.00", t1="106.00", t2="109.50",
                               t3="113.00"), bars_([101.0] * 8), expiry_bars=5)
    assert brk["fill_date"] == "2026-12-02"                           # a buy stop: the high reaches it
    assert journal.level_problem(dict(row, close="104.00")) == ""     # 2R above a limit entry: fine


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
