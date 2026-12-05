"""Al Brooks price action engine: bar features, context, bar counts and setups.

Every value on bar i uses only bars 0..i (causal), so signals computed on a
history prefix never change when more bars are added.
"""

from pa_scanner.engine.backtest import simulate, summarize
from pa_scanner.engine.bars import add_bar_features, add_context, bar_counts, find_swings, prepare
from pa_scanner.engine.setups import SETUPS, Signal, find_signals

__all__ = [
    "SETUPS", "Signal", "add_bar_features", "add_context", "bar_counts",
    "find_signals", "find_swings", "prepare", "simulate", "summarize",
]
