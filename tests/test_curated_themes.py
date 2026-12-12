"""Curated themes: the one-time import (pa_scanner/curated_import.py), theme groups
(pa_scanner/themes.py), section 0's THEME column, style flags and themes line, the journal."""

from __future__ import annotations

import pandas as pd

from pa_scanner import curated, curated_import, journal, tables, themes
from test_cards import candidate, frame
from test_curated import DAILY, entry, section0, section0_result

SAMPLE = '''
from typing import Any

def _stock(name, exchange, yfinance, theme, risk_class):
    return {}

OTHER = {"HAL": _stock("x", "NSE", "HAL.NS", "not_this", "nor_this")}

CURATED_IMPORTANT_STOCKS: dict[str, dict[str, str]] = {
    "HAL": _stock("Hindustan Aeronautics Ltd", "NSE", "HAL.NS", "defence_aerospace", "psu_growth"),
    "STEELSTRIP": _stock("Steel Strip Wheels Ltd", "NSE", "STEELSTRIP.NS", "auto_components_wheels", "midcap_growth"),
    "AIRFLOA": _stock("Airfloa Rail Technology Ltd", "BSE", "544516.BO", "railway_components", "sme_high_risk"),
    "EFFWA-SM": _stock("Effwa Infra", "NSE", "EFFWA-SM.NS", "water_treatment", "sme_high_risk"),
    "KWALITY": _stock("Kwality Pharmaceuticals Ltd", "NSE", "KWALITY.NS", "pharmaceuticals_generic_drugs", "smallcap_growth"),
    "ODD": _stock(NAME, "NSE", "ODD.NS", THEME, "x"),
    "GONE": _stock("Gone Ltd", "NSE", "GONE.NS", "ems", "recent_listing"),
}
'''

PROMPT28 = ("Symbol,Name,Series\n"
            "HAL.NS,Hindustan Aeronautics Ltd,EQ\n"
            "SSWL.NS,Steel Strip Wheels Ltd,EQ\n"
            "AIRFLOA.BO,Airfloa Rail Technology Ltd,M\n"
            "EFFWA-SM.NS,Effwa Infra & Research Ltd,SM\n"
            "KPL.NS,Kwality Pharmaceuticals Ltd,EQ\n"
            "NEWCO.NS,New Co Ltd,EQ\n")


def test_original_list_is_parsed_with_ast_not_run():
    got = curated_import.read_original(SAMPLE)           # NAME / THEME are undefined: never executed
    assert got == {
        "HAL": {"theme": "defence_aerospace", "style": "psu_growth", "key": "HAL"},
        "SSWL": {"theme": "auto_components_wheels", "style": "midcap_growth", "key": "STEELSTRIP"},
        "AIRFLOA": {"theme": "railway_components", "style": "sme_high_risk", "key": "AIRFLOA"},
        "EFFWA": {"theme": "water_treatment", "style": "sme_high_risk", "key": "EFFWA-SM"},
        "KPL": {"theme": "pharmaceuticals_generic_drugs", "style": "smallcap_growth", "key": "KWALITY"},
        "GONE": {"theme": "ems", "style": "recent_listing", "key": "GONE"},
    }                                                     # ODD: not constants, skipped


def test_merge_adds_theme_and_style_and_keeps_the_prompt28_corrections():
    new, report = curated_import.merge(PROMPT28, curated_import.read_original(SAMPLE))
    lines = new.splitlines()
    assert lines[0] == "Symbol,Name,Series,Theme,Style"
    assert lines[2] == "SSWL.NS,Steel Strip Wheels Ltd,EQ,auto_components_wheels,midcap_growth"
    assert lines[3] == "AIRFLOA.BO,Airfloa Rail Technology Ltd,M,railway_components,sme_high_risk"
    assert lines[4] == "EFFWA-SM.NS,Effwa Infra & Research Ltd,SM,water_treatment,sme_high_risk"   # our name kept
    assert lines[6] == "NEWCO.NS,New Co Ltd,EQ,,"
    old = pd.read_csv(pd.io.common.StringIO(PROMPT28))
    assert pd.read_csv(pd.io.common.StringIO(new))[["Symbol", "Name", "Series"]].equals(old)
    assert report["renamed"] == ["STEELSTRIP -> SSWL", "KWALITY -> KPL"]
    assert report["suffix"] == ["EFFWA-SM -> EFFWA"]
    assert report["missing"] == ["NEWCO"] and report["unused"] == ["GONE"] and report["filled"] == 5
    text = curated_import.summary(report)
    assert "left without a theme: NEWCO" in text and "columns added: Theme, Style" in text
    again, report2 = curated_import.merge(new.replace("psu_growth", "my_style"),
                                          curated_import.read_original(SAMPLE))
    assert "my_style" in again and report2["kept"] == 5 and report2["columns_added"] == []   # kept


def test_import_command_writes_only_with_write(tmp_path):
    original, lst = tmp_path / "orig.py", tmp_path / "curated.csv"
    original.write_text(SAMPLE)
    lst.write_text(PROMPT28)
    text = curated_import.main([str(original), "--list", str(lst)])
    assert text.endswith("(summary only: --write to save)") and lst.read_text() == PROMPT28
    curated_import.main([str(original), "--list", str(lst), "--write"])
    assert [e.theme for e in curated.read_list(lst)][:2] == ["defence_aerospace", "auto_components_wheels"]
    assert [e.style for e in curated.read_list(lst)][2] == "sme_high_risk"


def test_theme_groups_table():
    rules = themes.load_rules()                           # universe/theme_groups.csv
    group = lambda t: themes.group_of(t, rules)[0]        # noqa: E731
    assert group("defence_electronics") == group("aerospace_castings") == "Defence & aerospace"
    assert group("battery_energy_defence") == group("shipbuilding_defence") == "Defence & aerospace"
    for t in ("transformers_power_capex", "power_cables_conductors", "high_voltage_equipment", "wires_cables",
              "smart_meters_power"):
        assert group(t) == "Power equipment", t
    assert group("specialty_chemicals_pharma") == group("agrochemicals") == group("fluorochemicals") == "Chemicals"
    assert group("chemicals_pharmaceuticals") == group("hospital_healthcare") == "Healthcare & pharma"
    assert group("auto_ancillary") == group("electric_two_wheelers") == "Auto"
    assert group("solar_modules_cells") == group("wind_energy") == group("renewable_epc") == "Renewables"
    assert group("ems_semiconductor") == group("data_center_cooling") == "Electronics & data centres"
    assert group("metal_recycling") == "Recycling & water"
    assert themes.group_of("brand_new_theme", rules) == ("brand_new_theme", "brand_new_them")   # as it is
    assert themes.group_of("", rules) == ("", "")
    assert all(len(r.short) <= themes.SHORT_MAX for r in rules)
    mine = themes.parse_rules("pattern,group,short\n# comment\nfoo_*,Foo things,\n")
    assert themes.group_of("foo_bar", mine) == ("Foo things", "Foo things")


def themed_result():
    result = section0_result()
    groups = {"AAA": ("Defence & aerospace", "Defence", "defence_aerospace", "sme_high_risk"),
              "BBB": ("Defence & aerospace", "Defence", "defence_space", ""),
              "CCC": ("Power equipment", "Power equip", "wires_cables", "recent_listing"),
              "GGG": ("Defence & aerospace", "Defence", "defence_forgings", ""),
              "HHH": ("Power equipment", "Power equip", "power_x", ""),
              "III": ("Power equipment", "Power equip", "power_y", ""),
              "JJJ": ("Chemicals", "Chemicals", "agrochemicals", "")}
    for e in result.candidates.attrs["curated"]["entries"]:
        g = groups.get(e["name"], ("", "", "", ""))
        e.update(theme_group=g[0], theme_short=g[1], theme=g[2], style=g[3])
    return result


def test_themes_line_theme_column_and_style_flags():
    lines = section0(tables.render(themed_result(), DAILY))
    assert lines[3] == "Themes active today: Defence & aerospace 2 of 3, Power equipment 1 of 3"
    head = next(x for x in lines if x.lstrip().startswith("#"))
    assert head.split()[:6] == ["#", "STOCK", "THEME", "CLOSE", "NOTE", "WHAT"]
    row = {x.split()[1]: x for x in lines if x.split() and x.split()[0].isdigit()}
    assert "Defence" in row["AAA"] and "Power equip" in row["CCC"]
    rows = {r["symbol"]: r for r in tables.curated_rows(themed_result(), DAILY)}
    assert rows["AAA"]["flags"][0] == "SME" and rows["CCC"]["flags"].count("new listing") == 1
    entries = [dict(name=f"S{k}", theme_group=f"Group number {k}") for k in range(9)]
    many = tables.themes_line(entries, [{"symbol": f"S{k}"} for k in range(9)])
    assert len(many) == 2 and all(len(x) <= tables.LINE_WIDTH for x in many)        # top 6, wrapped
    assert sum(x.count(" of 1") for x in many) == 6 and many[1].startswith(" " * 21)
    assert tables.themes_line([dict(name="A", theme_group="")], []) == []


def test_curated_csv_and_journal_carry_the_theme_group(tmp_path):
    folder = tables.write_csvs(themed_result(), DAILY, tmp_path)
    out = pd.read_csv(folder / "curated.csv").set_index("stock")
    assert out.loc["AAA", "theme_group"] == "Defence & aerospace" and out.loc["JJJ", "theme"] == "agrochemicals"
    path = tmp_path / "j.csv"
    c = frame([candidate(symbol="AAA"), candidate(symbol="ZZZ")])
    c.attrs["curated"] = {"entries": [dict(entry("AAA"), theme_group="Defence & aerospace")]}
    journal.record(c, store=None, path=path)
    rows = {r["symbol"]: r for r in journal.read(path)}
    assert rows["AAA"]["theme_group"] == "Defence & aerospace" and rows["ZZZ"]["theme_group"] == ""
