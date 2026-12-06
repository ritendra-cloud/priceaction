"""Scanner settings, optionally loaded from config.toml in the project root.

The [daily] section (created with DAILY_TEMPLATE by ``ensure_config`` when the
file or the section is missing; existing text is never changed) holds the
defaults of every command: a flag on the command line still wins.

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
    "top_buys": 10, "top_zones": 15, "show_shorts": False, "show_falling": False,
    "min_price": 50.0, "min_turnover_cr": 5.0, "min_bars": 250,
}
DAILY_TEMPLATE = """\
# Settings for `pa` (the daily run) and the default of every command.
# A flag on the command line still overrides these. Edit freely: this file is
# never overwritten.
[daily]
universe = "all_nse"        # nifty50, nifty500, top1000, all_nse, curated, ...
capital = 1000000           # rupees, for the quantity on each card
risk_pct = 1.0              # risk per trade, % of capital
max_position_pct = 20       # one position at most this % of capital
top_buys = 10               # buy cards shown
top_zones = 15              # discount rows shown
show_shorts = false         # also sell setups (F&O stocks only)
show_falling = false        # also list discount stocks that are still falling
min_price = 50              # skip stocks below this price, rupees
min_turnover_cr = 5         # skip stocks below this average daily turnover, crore
min_bars = 250              # skip stocks with less history, trading days
"""


def _config_path(path: str | Path | None) -> Path:
    return Path(path) if path is not None else CONFIG_FILE


def ensure_config(path: str | Path | None = None) -> str:
    """Create config.toml with the [daily] defaults if it is missing ("created"), add the
    [daily] section at the end if the file has none ("added"), else leave it ("ok")."""
    path = _config_path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DAILY_TEMPLATE, encoding="utf-8")
        return "created"
    text = path.read_text(encoding="utf-8")
    if "daily" in tomllib.loads(text):
        return "ok"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(("\n" if text and not text.endswith("\n") else "") + ("\n" if text.strip() else "")
                     + DAILY_TEMPLATE)
    return "added"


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
        data.pop("daily", None)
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
