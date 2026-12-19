"""Scanner settings, optionally loaded from config.toml in the project root.

The [daily] section (created with DAILY_TEMPLATE by ``ensure_config`` when the
file or the section is missing; existing text is never changed) holds the
defaults of every command: a flag on the command line still wins.

The [footprints] section (FOOTPRINTS_TEMPLATE, appended the same way when
missing) holds every threshold of the early-accumulation module
(pa_scanner/engine/footprints.py); ``load_footprints`` reads it over
FOOTPRINT_DEFAULTS.

The [curated] section (CURATED_TEMPLATE, appended the same way) names your
curated list (pa_scanner/curated.py) and the row limit of section 0 of `pa`;
``load_curated`` reads it over CURATED_DEFAULTS.

[[lists]] (optional, never added automatically; LISTS_EXAMPLE, config.example.toml):
watch lists, each its own section of `pa` (pa_scanner/lists.py). ``load_lists`` reads
them over LIST_DEFAULTS, with [curated] as the first list unless an entry names its file.

[levels] (the sanity check of every row with levels, pa_scanner/levels.py), [early]
(section 2 view), [focus] (the TODAY'S FOCUS block, pa_scanner/focus.py) and [journal]
(pa_scanner/journal.py) are appended the same way; ``load_section`` reads each over its
defaults (SECTION_DEFAULTS).

Other keys, all optional (missing keys keep the default):

    universe = "nifty500"
    history_start = "2017-01-01"
    target_r = 2.0
    max_hold = 20
    min_price = 50
    disabled_setups = ["wedge_bottom"]   # omit to use output/validation.json;
                                         # [] = disable nothing (overrides validation)
    band_ema_set = "20-60"               # band + cloud pullback setup: "20-60" or "40-120"
    band_trendline_required = false      # true: only with a trendline break
"""

from __future__ import annotations

import csv
import json
import logging
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from pa_scanner import PROJECT_ROOT

LOGGER = logging.getLogger(__name__)
CONFIG_FILE = PROJECT_ROOT / "config.toml"
VALIDATION_FILE = PROJECT_ROOT / "output" / "validation.json"

# Setups that failed the walk-forward check (python -m pa_scanner.validate,
# Nifty 500, in-sample 2017-2021, out-of-sample 2022-2026, target 2R).
# See output/validation.md. None passed, so every setup is disabled. This list
# is only the last resort: output/validation.json (written by validate) wins.
VALIDATION_DISABLED = [
    "h2_bull", "l2_bear", "h1_strong", "l1_strong", "wedge_bottom", "wedge_top",
    "db_bull_flag", "dt_bear_flag", "failed_bo_long", "failed_bo_short", "ma_gap_bull", "ma_gap_bear",
]


DAILY_DEFAULTS: dict = {
    "universe": "all_nse", "capital": 1000000.0, "risk_pct": 1.0, "max_position_pct": 20.0,
    "rows_setups": 0, "rows_early": 0, "rows_band": 15, "rows_zones": 15,       # 0 = every row
    "top_buys": 10, "top_zones": 15, "show_shorts": False, "show_falling": False,
    "min_price": 50.0, "min_turnover_cr": 5.0, "min_bars": 250,
}
DAILY_TEMPLATE = """\
# Settings for `pa` (the daily run) and the default of every command.
# A flag on the command line still overrides these. Edit freely: this file is
# never overwritten.
[daily]
universe = "all_nse"        # nifty50, nifty500, top1000, all_nse, curated, ...
capital = 1000000           # rupees, for the quantity in `pa stock`
risk_pct = 1.0              # risk per trade, % of capital
max_position_pct = 20       # one position at most this % of capital
rows_setups = 0             # pa table rows (0 = all): 1 price action + SMC setups
rows_early = 0              #                          2 early accumulation
rows_band = 15              #                          3 band + cloud pullbacks
rows_zones = 15             #                          4 discount zones, turning up
top_buys = 10               # pa scan: cards shown (old view)
top_zones = 15              # pa zones: rows shown (old view)
show_shorts = false         # also sell setups (F&O stocks only)
show_falling = false        # also list discount stocks that are still falling
min_price = 50              # skip stocks below this price, rupees
min_turnover_cr = 5         # skip stocks below this average daily turnover, crore
min_bars = 250              # skip stocks with less history, trading days
"""


# Early accumulation footprints (engine/footprints.py). Fixed before any result was seen.
FOOTPRINT_DEFAULTS: dict = {
    "base_min_bars": 15, "base_max_bars": 60, "base_atr_mult": 6.0,
    "base_prior_lookback": 60, "base_prior_move": 0.15, "base_max_efficiency": 0.35,
    "contraction_ratio": 0.75, "vcp_pullbacks": 3,
    "dryup_ratio": 0.7,
    "pivot_bars": 3, "higher_lows": 3, "higher_lows_window": 60,
    "updown_bars": 20, "updown_ratio": 1.4, "updown_max_move": 0.05,
    "obv_bars": 50,
    "cmf_bars": 20, "cmf_min": 0.10,
    "absorption_bars": 15, "absorption_volume": 2.5, "absorption_near_low_atr": 1.0, "absorption_hold_bars": 3,
    "spring_reclaim_bars": 2, "spring_recent": 10,
    "pocket_bars": 10,
    "rs_bars": 50,
    "turn_bars": 10, "band_from": 1, "band_to": 3,
    "choch_bars": 10,
    "ob_near_atr": 0.5,
    "tight_bars": 5, "tight_atr": 1.5, "tight_high_bars": 20, "tight_near_high": 0.03,
    "a_min_footprints": 3,
    "b_trend_bars": 60, "b_trend_above": 30, "b_high_lookback": 40, "b_min_pullback": 0.10,
    "breakout_volume": 1.5, "pattern_memory": 5, "max_stop_pct": 8.0, "watch_days": 10, "score_cap": 10,
}
FOOTPRINTS_TEMPLATE = """\
# Early accumulation footprints (pa_scanner/engine/footprints.py): thresholds.
# Changing them changes what is flagged; the validation in
# output/footprint_research.md was run with these defaults.
[footprints]
base_min_bars = 15          # base: the last 15-60 bars ...
base_max_bars = 60
base_atr_mult = 6.0         # ... have a high-low range <= 6 x ATR(14) at the base start
base_prior_lookback = 60    # the base follows a move: within the 60 bars before it ...
base_prior_move = 0.15      # ... price rose or fell at least 15% into it
base_max_efficiency = 0.35  # not a straight trend: |net move| / path length inside the base
contraction_ratio = 0.75    # range_contraction: ATR(10) / ATR(50) below this ...
vcp_pullbacks = 3           # ... and the last 3 pullbacks in the base each shallower
dryup_ratio = 0.7           # volume_dryup: 10-day average volume < 0.7 x 50-day, in a base
pivot_bars = 3              # swing highs / lows: pivot length 3
higher_lows = 3             # higher_lows: the last 3 swing lows rising ...
higher_lows_window = 60     # ... all within the last 60 bars
updown_bars = 20            # updown_volume: over 20 bars, up-close volume / down-close volume ...
updown_ratio = 1.4          # ... >= 1.4 ...
updown_max_move = 0.05      # ... while the 20-bar price change is within +-5%
obv_bars = 50               # obv_divergence: OBV at a 50-day high, close below its 50-day high
cmf_bars = 20               # cmf_positive: Chaikin Money Flow(20) ...
cmf_min = 0.10              # ... above 0.10
absorption_bars = 15        # absorption: in the last 15 bars a bar with ...
absorption_volume = 2.5     # ... volume >= 2.5 x the 50-day average ...
absorption_near_low_atr = 1.0   # ... within 1 ATR of the 20-day low, closing in its upper half
absorption_hold_bars = 3    # ... or whose low no close breaks in the next 3 bars
spring_reclaim_bars = 2     # spring: a low below the base low / swing low / EQL, a close back above within 2 bars
spring_recent = 10          # ... counts for 10 bars after the reclaim
pocket_bars = 10            # pocket_pivot: volume above the highest down-close volume of 10 bars
rs_bars = 50                # rs_leading: close / ^NSEI at a 50-day high, price not
turn_bars = 10              # band_turn: EMA band up_count from <= 1 ...
band_from = 1
band_to = 3                 # ... to >= 3 within 10 bars, close above the band
choch_bars = 10             # choch_up: latest internal event CHoCH up, at most 10 bars ago
ob_near_atr = 0.5           # in_discount_ob: inside or within 0.5 ATR of a fresh bullish OB
tight_bars = 5              # tight_near_high: last 5 bars' range <= 1.5 x ATR ...
tight_atr = 1.5
tight_high_bars = 20        # ... and close within 3% of the 20-day high
tight_near_high = 0.03
a_min_footprints = 3        # pattern A: base + at least 3 of its 8 footprints
b_trend_bars = 60           # pattern B: close above the band on >= 30 of the 60 bars before the high
b_trend_above = 30
b_high_lookback = 40        # pattern B: the pullback starts at the highest high of the last 40 bars ...
b_min_pullback = 0.10       # ... and is at least 10% deep
breakout_volume = 1.5       # BROKE OUT: close above the pivot on >= 1.5 x 50-day volume
pattern_memory = 5          # a pattern stays active 5 bars (trigger / breakout may come later)
max_stop_pct = 8.0          # no card if the stop is more than 8% below the entry
watch_days = 10             # a WATCH alert is tracked for 10 sessions in the journal
score_cap = 10              # ACCUM score: footprints true, at most 10
"""


CURATED_DEFAULTS: dict = {"file": "universe/curated.csv", "max_rows": 0,
                          "theme_groups": "universe/theme_groups.csv", "show_watch": True}
CURATED_TEMPLATE = """\
# Your curated stocks (pa_scanner/curated.py): section 0 of `pa`, always scanned.
[curated]
file = "universe/curated.csv"   # one symbol per line, a CSV with a Symbol column, or a TradingView export
max_rows = 0                    # section 0 rows (0 = every curated stock with something today)
theme_groups = "universe/theme_groups.csv"   # fine theme -> group table (pa_scanner/themes.py)
show_watch = true               # section 0 also shows your stocks' early WATCH rows
"""

# Watch lists (pa_scanner/lists.py): [[lists]] entries, each its own section of `pa`.
LIST_DEFAULTS: dict = {"name": "", "file": "", "show": "firing", "max_rows": 0, "show_watch": True, "about": "",
                       "tag": "", "points": -1}          # points -1: 2 for the curated list, 1 for the others
LIST_SHOW = ("firing", "all")
CURATED_LIST_NAME = "My curated stocks"
LISTS_EXAMPLE = """\
# Watch lists (pa_scanner/lists.py): each list is its own section of `pa`, right after
# TODAY'S FOCUS, in this order. [curated] above is read as the first list unless a
# [[lists]] entry names its file (then that entry's place wins).
[[lists]]
name = "My curated stocks"
file = "universe/curated.csv"
show = "firing"             # only stocks with a signal today
[[lists]]
name = "Video picks"
file = "universe/video_picks.csv"
show = "all"                # every stock, every day, even with no signal
about = "host's calls, not checked"   # shown in the section header
# Optional per list: max_rows (0 = all), show_watch (true), tag (WHY in TODAY'S FOCUS,
# default "curated" / the name in the singular), points (focus rank: curated 2, others 1).
"""

# The sanity check of every row with levels (pa_scanner/levels.py), the section 2 view,
# the TODAY'S FOCUS block (pa_scanner/focus.py) and the journal: defaults and templates.
LEVELS_DEFAULTS: dict = {"max_sl_pct": 12.0, "wide_sl_pct": 8.0, "max_t3_r": 5.0, "max_to_entry_pct": 10.0}
LEVELS_TEMPLATE = """\
# Level sanity check (pa_scanner/levels.py): a row failing it is hidden from every table
# (`pa stock SYMBOL` still shows it, with the reason) and is not logged in the journal.
[levels]
max_sl_pct = 12.0           # SL more than 12% from the entry: hidden ("SL too wide")
wide_sl_pct = 8.0           # 8-12%: shown, flagged "wide SL"
max_t3_r = 5.0              # T3 further than 5R: capped at 5R, flagged "T3 capped"
max_to_entry_pct = 10.0     # entry more than 10% from the close: hidden ("entry too far")
"""
EARLY_DEFAULTS: dict = {"show_watch": False}
EARLY_TEMPLATE = """\
# Section 2 of `pa`, early accumulation (pa_scanner/early.py).
[early]
show_watch = false          # WATCH rows failed validation: hidden, counted in one line
"""
FOCUS_DEFAULTS: dict = {"max_rows": 5, "max_to_entry_pct": 1.5, "max_sl_pct": 5.0, "only": False}
FOCUS_TEMPLATE = """\
# TODAY'S FOCUS, the block at the top of `pa` (pa_scanner/focus.py): buy rows actionable
# at the next session.
[focus]
max_rows = 5                # at most this many rows
max_to_entry_pct = 1.5      # entry 0% to 1.5% above the close
max_sl_pct = 5.0            # SL at most 5% below the entry (and no wide-SL flag)
only = false                # true: print only the focus block, the summary and the journal line
"""
JOURNAL_DEFAULTS: dict = {"expiry_bars": 5}
JOURNAL_TEMPLATE = """\
# Paper journal (pa_scanner/journal.py).
[journal]
expiry_bars = 5             # a buy stop not filled after this many bars is expired (0R, not a loss);
                            # a row's own shorter expiry (1 bar for most setups) still applies
"""
SECTION_DEFAULTS: dict = {"levels": LEVELS_DEFAULTS, "early": EARLY_DEFAULTS, "focus": FOCUS_DEFAULTS,
                          "journal": JOURNAL_DEFAULTS}
SECTION_TEMPLATES: dict = {"levels": LEVELS_TEMPLATE, "early": EARLY_TEMPLATE, "focus": FOCUS_TEMPLATE,
                           "journal": JOURNAL_TEMPLATE}


def _config_path(path: str | Path | None) -> Path:
    return Path(path) if path is not None else CONFIG_FILE


def ensure_config(path: str | Path | None = None) -> str:
    """Create config.toml with the [daily], [footprints], [curated], [levels], [early], [focus]
    and [journal] defaults if it is
    missing ("created"), add any of these sections at the end if the file has none
    ("added"), else leave it ("ok")."""
    path = _config_path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join([DAILY_TEMPLATE, FOOTPRINTS_TEMPLATE, CURATED_TEMPLATE,
                                    *SECTION_TEMPLATES.values()]), encoding="utf-8")
        return "created"
    status = "ok"
    for section, template in (("daily", DAILY_TEMPLATE), ("footprints", FOOTPRINTS_TEMPLATE),
                              ("curated", CURATED_TEMPLATE), *SECTION_TEMPLATES.items()):
        text = path.read_text(encoding="utf-8")
        if section in tomllib.loads(text):
            continue
        with path.open("a", encoding="utf-8") as handle:
            handle.write(("\n" if text and not text.endswith("\n") else "") + ("\n" if text.strip() else "")
                         + template)
        status = "added"
    return status


def load_footprints(path: str | Path | None = None) -> dict:
    """The [footprints] section over FOOTPRINT_DEFAULTS (defaults if the file or section is missing)."""
    path = _config_path(path)
    out = dict(FOOTPRINT_DEFAULTS)
    if not path.exists():
        return out
    with path.open("rb") as handle:
        section = tomllib.load(handle).get("footprints") or {}
    unknown = sorted(set(section) - set(FOOTPRINT_DEFAULTS))
    if unknown:
        raise ValueError(f"Unknown settings in [footprints] of {path}: {unknown}")
    for name, value in section.items():
        default = FOOTPRINT_DEFAULTS[name]
        if isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if type(value) is not type(default):
            raise ValueError(f"[footprints] {name} must be {type(default).__name__}, got {value!r} in {path}")
        out[name] = value
    return out


def load_curated(path: str | Path | None = None) -> dict:
    """The [curated] section over CURATED_DEFAULTS (defaults if the file or section is missing)."""
    path = _config_path(path)
    out = dict(CURATED_DEFAULTS)
    if not path.exists():
        return out
    with path.open("rb") as handle:
        section = tomllib.load(handle).get("curated") or {}
    unknown = sorted(set(section) - set(CURATED_DEFAULTS))
    if unknown:
        raise ValueError(f"Unknown settings in [curated] of {path}: {unknown}")
    for name, value in section.items():
        if type(value) is not type(CURATED_DEFAULTS[name]):
            raise ValueError(f"[curated] {name} must be {type(CURATED_DEFAULTS[name]).__name__}, "
                             f"got {value!r} in {path}")
        out[name] = value
    return out


def _same_file(a: str, b: str) -> bool:
    def full(x: str) -> Path:
        p = Path(x).expanduser()
        return (p if p.is_absolute() else PROJECT_ROOT / p).resolve()
    return full(a) == full(b)


def load_lists(path: str | Path | None = None, curated: dict | None = None) -> list[dict]:
    """The watch lists in display order: the [[lists]] entries (LIST_DEFAULTS for missing
    keys), with [curated] (``curated``, else load_curated) read as the first list unless an
    entry names its file. Each dict also has "curated": True for that list (pa curated, the
    journal's curated column, +2 in TODAY'S FOCUS) and its "theme_groups". Errors: an entry
    without name or file, an unknown key, a wrong type, a show other than firing / all, two
    lists with the same name."""
    path = _config_path(path)
    cur = dict(curated) if curated is not None else load_curated(path)
    raw: list = []
    if path.exists():
        with path.open("rb") as handle:
            raw = tomllib.load(handle).get("lists") or []
    if not isinstance(raw, list):
        raise ValueError(f"lists must be [[lists]] tables in {path}")
    out: list[dict] = []
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"[[lists]] entry {n} must be a table in {path}")
        unknown = sorted(set(item) - set(LIST_DEFAULTS))
        if unknown:
            raise ValueError(f"Unknown settings in [[lists]] entry {n} of {path}: {unknown}")
        entry = dict(LIST_DEFAULTS)
        mine = _same_file(str(item.get("file", "")), cur["file"]) if item.get("file") else False
        if mine:                                         # the curated list: [curated] fills the gaps
            entry.update(max_rows=cur.get("max_rows", 0), show_watch=cur.get("show_watch", True))
        for key, value in item.items():
            if type(value) is not type(LIST_DEFAULTS[key]):
                raise ValueError(f"[[lists]] {key} must be {type(LIST_DEFAULTS[key]).__name__}, got {value!r} "
                                 f"in {path}")
            entry[key] = value
        if not entry["name"].strip() or not entry["file"].strip():
            raise ValueError(f"[[lists]] entry {n} needs a name and a file in {path}")
        if entry["show"] not in LIST_SHOW:
            raise ValueError(f"[[lists]] show must be one of {', '.join(LIST_SHOW)}, got {entry['show']!r} in {path}")
        entry["curated"] = mine and not any(x["curated"] for x in out)
        out.append(entry)
    if not any(x["curated"] for x in out):
        out.insert(0, dict(LIST_DEFAULTS, name=CURATED_LIST_NAME, file=cur["file"], max_rows=cur.get("max_rows", 0),
                           show_watch=cur.get("show_watch", True), curated=True))
    names = [x["name"].strip().lower() for x in out]
    dup = sorted({x for x in names if names.count(x) > 1})
    if dup:
        raise ValueError(f"Two watch lists with the same name in {path}: {dup}")
    for x in out:
        x["name"] = x["name"].strip()
        x["theme_groups"] = cur.get("theme_groups", CURATED_DEFAULTS["theme_groups"])
        if x["points"] < 0:
            x["points"] = 2 if x["curated"] else 1
    return out


def load_section(name: str, path: str | Path | None = None) -> dict:
    """The [``name``] section (levels, early, focus, journal) over its SECTION_DEFAULTS
    (defaults if the file or section is missing); an int is accepted for a float."""
    defaults = SECTION_DEFAULTS[name]
    path = _config_path(path)
    out = dict(defaults)
    if not path.exists():
        return out
    with path.open("rb") as handle:
        section = tomllib.load(handle).get(name) or {}
    unknown = sorted(set(section) - set(defaults))
    if unknown:
        raise ValueError(f"Unknown settings in [{name}] of {path}: {unknown}")
    for key, value in section.items():
        default = defaults[key]
        if isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if type(value) is not type(default):
            raise ValueError(f"[{name}] {key} must be {type(default).__name__}, got {value!r} in {path}")
        out[key] = value
    return out


def load_view(path: str | Path | None = None) -> dict:
    """Every display setting `pa` needs beyond [daily]: {"levels", "early", "focus",
    "curated_show_watch"}."""
    return {"levels": load_section("levels", path), "early": load_section("early", path),
            "focus": load_section("focus", path), "curated_show_watch": load_curated(path)["show_watch"]}


def load_daily(path: str | Path | None = None) -> dict | None:
    """The [daily] section over DAILY_DEFAULTS, or None if the file or section is missing."""
    path = _config_path(path)
    if not path.exists():
        return None
    with path.open("rb") as handle:
        section = tomllib.load(handle).get("daily")
    if section is None:
        return None
    unknown = sorted(set(section) - set(DAILY_DEFAULTS))
    if unknown:
        raise ValueError(f"Unknown settings in [daily] of {path}: {unknown}")
    out = dict(DAILY_DEFAULTS)
    for name, value in section.items():
        default = DAILY_DEFAULTS[name]
        if isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if type(value) is not type(default):
            raise ValueError(f"[daily] {name} must be {type(default).__name__}, got {value!r} in {path}")
        out[name] = value
    return out


def save_validation(disabled: list[str], path: str | Path = VALIDATION_FILE, **extra) -> Path:
    """Write the validation decision as {"disabled": [...], ...} (json)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"disabled": list(disabled), **extra}, indent=2) + "\n", encoding="utf-8")
    return path


def validation_disabled(path: str | Path = VALIDATION_FILE) -> list[str]:
    """Setups disabled by the walk-forward validation.

    Read from ``path``; if it is missing, build it from validation_decision.csv
    next to it (verdict != USABLE), else from VALIDATION_DISABLED, and write it.
    """
    path = Path(path)
    if path.exists():
        return [str(s) for s in json.loads(path.read_text(encoding="utf-8"))["disabled"]]
    decision = path.with_name("validation_decision.csv")
    if decision.exists():
        with decision.open(newline="", encoding="utf-8") as handle:
            disabled = [r["setup"] for r in csv.DictReader(handle) if r["verdict"] != "USABLE"]
        source = str(decision.name)
    else:
        disabled, source = list(VALIDATION_DISABLED), "pa_scanner.config.VALIDATION_DISABLED"
    try:
        save_validation(disabled, path, source=source, target_r=2.0)
    except OSError as exc:
        LOGGER.warning("Could not write %s: %s", path, exc)
    return disabled


@dataclass
class Settings:
    universe: str = "nifty500"            # see data.universe.UNIVERSES
    store_root: str = "data/research_history"
    history_start: str = "2017-01-01"
    tick: float = 0.05                    # NSE tick size in rupees
    target_r: float = 2.0                 # profit target in multiples of risk
    max_hold: int = 20                    # exit after this many bars
    cost_pct: float = 0.1                 # round-trip cost, percent of price
    min_bars: int = 250                   # history needed before a symbol is scanned
    min_price: float = 50                 # rupees
    min_avg_turnover_cr: float = 5        # average daily turnover, crore rupees
    band_ema_set: str = "20-60"           # band + cloud setup: EMA lengths "20-60" or "40-120"
    band_trendline_required: bool = False # band + cloud setup: only with a down trendline break
    # None = take the list from output/validation.json; [] = disable nothing
    disabled_setups: list[str] | None = None
    # "validation" or "config": where disabled_setups came from (filled in automatically)
    disabled_source: str | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.disabled_setups is None:
            self.disabled_setups = validation_disabled()
            self.disabled_source = "validation"
        elif self.disabled_source is None:
            self.disabled_source = "config"

    @classmethod
    def from_toml(cls, path: str | Path | None = None) -> "Settings":
        """Defaults overridden by ``path`` if it exists. Unknown keys are an error.
        The [daily] section is read by load_daily, not here."""
        path = _config_path(path)
        if not path.exists():
            return cls()
        with path.open("rb") as handle:
            data = tomllib.load(handle)
        for section in ("daily", "footprints", "curated", "lists", *SECTION_DEFAULTS):
            data.pop(section, None)
        known = {f.name: f for f in fields(cls) if f.name != "disabled_source"}
        unknown = sorted(set(data) - set(known))
        if unknown:
            raise ValueError(f"Unknown settings in {path}: {unknown}")
        values = {}
        for name, value in data.items():
            default = getattr(cls(), name)
            if isinstance(default, float) and isinstance(value, int):
                value = float(value)
            if isinstance(default, list):
                if not isinstance(value, list):
                    raise ValueError(f"{name} must be a list in {path}")
                value = [str(v) for v in value]
            elif not isinstance(value, type(default)):
                raise ValueError(f"{name} must be {type(default).__name__}, got {value!r} in {path}")
            values[name] = value
        return cls(**values)


def load_settings(path: str | Path | None = None) -> Settings:
    return Settings.from_toml(path)
