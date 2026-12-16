"""One-time import of theme and style from the AI Chart Scanner list into curated.csv.

    python -m pa_scanner.curated_import [ORIGINAL.py] [--list universe/curated.csv] [--write]

ORIGINAL.py (default: AI Chart Scanner's curated_universe.py) is PARSED with ast, never
imported or run. From CURATED_IMPORTANT_STOCKS = {KEY: _stock(name, exchange, yahoo,
theme, style), ...} only the 4th and 5th arguments are taken; names, exchanges and
tickers stay as curated.csv has them. A key matches a stock of the list by its name,
after RENAMES (the tickers corrected since) and without an SME / BE suffix
(EFFWA-SM -> EFFWA). Theme and Style columns are added (filled where blank; a value
already in the file is kept). Without --write only the summary is printed.
"""

from __future__ import annotations

import argparse
import ast
import csv
import io
from pathlib import Path

from pa_scanner import curated

ORIGINAL = Path("/Users/ritendra/Documents/AIChartScannerNew/AIChartScanner/curated_universe.py")
DICT_NAME = "CURATED_IMPORTANT_STOCKS"
RENAMES = {"STEELSTRIP": "SSWL", "AIRFLOA": "AIRFLOA", "KWALITY": "KPL", "UNITEDFO": "UFBL", "STDENG": "SETL"}
SUFFIXES = ("-SM", "-ST", "-BE", "-BZ")


def _key(name: str) -> str:
    key = str(name).strip().upper()
    for suffix in (".NS", ".BO"):
        key = key.removesuffix(suffix)
    for suffix in SUFFIXES:
        key = key.removesuffix(suffix)
    return RENAMES.get(key, key)


def read_original(text: str) -> dict[str, dict]:
    """{curated name: {"theme", "style", "key"}} from the source text of the original list."""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        target = (node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1
                  else node.target if isinstance(node, ast.AnnAssign) else None)
        if getattr(target, "id", None) != DICT_NAME or not isinstance(node.value, ast.Dict):
            continue
        out: dict[str, dict] = {}
        for k, v in zip(node.value.keys, node.value.values):
            if not (isinstance(k, ast.Constant) and isinstance(v, ast.Call) and len(v.args) >= 5):
                continue
            theme, style = v.args[3], v.args[4]
            if isinstance(theme, ast.Constant) and isinstance(style, ast.Constant):
                out[_key(k.value)] = {"theme": str(theme.value), "style": str(style.value), "key": k.value}
        return out
    raise ValueError(f"No {DICT_NAME} = {{...}} in the file")


def merge(text: str, original: dict[str, dict]) -> tuple[str, dict]:
    """(new curated.csv text, report). Only the Theme and Style columns change."""
    rows = list(csv.reader(io.StringIO(text)))
    header = rows[0]
    lower = [h.strip().lower() for h in header]
    sym = next(i for i, h in enumerate(lower) if h in curated.SYMBOL_COLUMNS)
    added = []
    for column in ("Theme", "Style"):
        if column.lower() not in lower:
            header.append(column)
            lower.append(column.lower())
            added.append(column)
    at_theme, at_style = lower.index("theme"), lower.index("style")
    body = [r + [""] * (len(header) - len(r)) for r in rows[1:] if any(c.strip() for c in r)]
    report = {"stocks": len(body), "columns_added": added, "filled": 0, "kept": 0, "renamed": [],
              "suffix": [], "missing": [], "unused": []}
    used = set()
    for r in body:
        entry = curated.parse_symbol(r[sym])
        name = entry.name if entry else r[sym].strip().upper()
        hit = original.get(name)
        if hit is None:
            report["missing"].append(name)
            continue
        used.add(name)
        bare = hit["key"].upper()
        if bare in RENAMES and RENAMES[bare] != bare:
            report["renamed"].append(f"{bare} -> {name}")
        elif bare != name:
            report["suffix"].append(f"{bare} -> {name}")
        if r[at_theme].strip() or r[at_style].strip():
            report["kept"] += 1
        else:
            report["filled"] += 1
        r[at_theme] = r[at_theme].strip() or hit["theme"]
        r[at_style] = r[at_style].strip() or hit["style"]
    report["unused"] = sorted(v["key"] for k, v in original.items() if k not in used)
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([header, *body])
    return out.getvalue(), report


def summary(report: dict, themes: int | None = None) -> str:
    lines = [f"{report['stocks']} stocks; columns added: {', '.join(report['columns_added']) or 'none'}",
             f"theme + style filled for {report['filled']}"
             + (f", {report['kept']} kept (already set)" if report["kept"] else "")]
    if report["renamed"]:
        lines.append(f"matched after a rename: {', '.join(report['renamed'])}")
    if report["suffix"]:
        lines.append(f"matched without the SME / BE suffix: {', '.join(report['suffix'])}")
    lines.append(f"left without a theme: {', '.join(report['missing']) or 'none'}")
    if report["unused"]:
        lines.append(f"keys of the original not in your list: {', '.join(report['unused'])}")
    if themes is not None:
        lines.append(f"{themes} distinct themes")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> str:
    parser = argparse.ArgumentParser(prog="python -m pa_scanner.curated_import", description=__doc__.split("\n")[0])
    parser.add_argument("original", nargs="?", default=str(ORIGINAL))
    parser.add_argument("--list", default=None, help="curated list (default: config [curated] file)")
    parser.add_argument("--write", action="store_true", help="write the list (default: summary only)")
    args = parser.parse_args(argv)
    path = Path(args.list) if args.list else curated.list_path()
    original = read_original(Path(args.original).read_text(encoding="utf-8"))
    new, report = merge(path.read_text(encoding="utf-8-sig"), original)
    themes = len({e.theme for e in curated.parse(new) if e.theme})
    text = summary(report, themes)
    if args.write:
        path.write_text(new, encoding="utf-8")
        text += f"\nWritten: {path}"
    else:
        text += "\n(summary only: --write to save)"
    print(text)
    return text


if __name__ == "__main__":
    main()
