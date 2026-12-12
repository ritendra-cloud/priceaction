"""Theme groups: the fine themes of your curated list (Theme column of curated.csv, e.g.
defence_electronics) mapped to about 15 readable groups (Defence & aerospace).

The table is universe/theme_groups.csv (config [curated] theme_groups), yours to edit:

    pattern,group,short
    *defence*,Defence & aerospace,Defence/aero
    wires_cables,Power equipment,Power equip

The first row whose pattern matches the theme wins (top to bottom). A pattern is the
theme itself or a glob: ``*`` stands for any text (defence_* = starts with "defence_",
*defence* = contains "defence"). ``short`` is the THEME column of section 0 (at most
SHORT_MAX characters; blank = the group cut to SHORT_MAX). Lines starting with # are
comments. A theme no row matches is its own group, shown as it is.
"""

from __future__ import annotations

import csv
import fnmatch
import io
from dataclasses import dataclass
from pathlib import Path

from pa_scanner import PROJECT_ROOT

GROUPS_FILE = "universe/theme_groups.csv"
SHORT_MAX = 14


@dataclass(frozen=True)
class Rule:
    pattern: str
    group: str
    short: str


def groups_path(cfg: dict | None = None) -> Path:
    """config [curated] theme_groups, relative to the project folder."""
    path = Path((cfg or {}).get("theme_groups") or GROUPS_FILE).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def parse_rules(text: str) -> list[Rule]:
    lines = [x for x in text.splitlines() if x.strip() and not x.lstrip().startswith("#")]
    out: list[Rule] = []
    for row in csv.DictReader(io.StringIO("\n".join(lines))):
        row = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        pattern, group = row.get("pattern", "").lower(), row.get("group", "")
        if pattern and group:
            out.append(Rule(pattern, group, (row.get("short") or group)[:SHORT_MAX]))
    return out


def load_rules(path: str | Path | None = None) -> list[Rule]:
    """The rules of the table ([] if it does not exist)."""
    path = Path(path) if path else groups_path()
    return parse_rules(path.read_text(encoding="utf-8-sig")) if path.exists() else []


def group_of(theme: str, rules: list[Rule]) -> tuple[str, str]:
    """(group, short) of a fine theme; unmapped: the theme itself; no theme: ("", "")."""
    t = str(theme or "").strip().lower()
    if not t:
        return "", ""
    for rule in rules:
        if fnmatch.fnmatchcase(t, rule.pattern):
            return rule.group, rule.short
    return t, t[:SHORT_MAX]
