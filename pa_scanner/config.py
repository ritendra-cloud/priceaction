"""Scanner settings, optionally loaded from config.toml in the project root.

Example config.toml (every key is optional; missing keys keep the default):

    universe = "nifty500"
    history_start = "2017-01-01"
    target_r = 2.0
    max_hold = 20
    min_price = 50
    disabled_setups = ["wedge_bottom"]   # omit to use output/validation.json;
                                         # [] = disable nothing (overrides validation)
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
    def from_toml(cls, path: str | Path = CONFIG_FILE) -> "Settings":
        """Defaults overridden by ``path`` if it exists. Unknown keys are an error."""
        path = Path(path)
        if not path.exists():
            return cls()
        with path.open("rb") as handle:
            data = tomllib.load(handle)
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


def load_settings(path: str | Path = CONFIG_FILE) -> Settings:
    return Settings.from_toml(path)
