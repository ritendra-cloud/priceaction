"""Scanner settings, optionally loaded from config.toml in the project root.

Example config.toml (every key is optional; missing keys keep the default):

    universe = "nifty500"
    history_start = "2017-01-01"
    target_r = 2.0
    max_hold = 20
    min_price = 50
    disabled_setups = ["wedge_bottom"]
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from pa_scanner import PROJECT_ROOT

CONFIG_FILE = PROJECT_ROOT / "config.toml"

# Setups that failed the walk-forward check (python -m pa_scanner.validate,
# Nifty 500, in-sample 2017-2021, out-of-sample 2022-2026, target 2R).
# See output/validation.md. None passed, so every setup is disabled; set
# disabled_setups = [] in config.toml to scan them anyway.
VALIDATION_DISABLED = [
    "h2_bull", "l2_bear", "h1_strong", "l1_strong", "wedge_bottom", "wedge_top",
    "db_bull_flag", "dt_bear_flag", "failed_bo_long", "failed_bo_short", "ma_gap_bull", "ma_gap_bear",
]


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
    disabled_setups: list[str] = field(default_factory=lambda: list(VALIDATION_DISABLED))

    @classmethod
    def from_toml(cls, path: str | Path = CONFIG_FILE) -> "Settings":
        """Defaults overridden by ``path`` if it exists. Unknown keys are an error."""
        path = Path(path)
        if not path.exists():
            return cls()
        with path.open("rb") as handle:
            data = tomllib.load(handle)
        known = {f.name: f for f in fields(cls)}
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
