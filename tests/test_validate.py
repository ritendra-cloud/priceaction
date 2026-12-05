"""The USABLE rule of pa_scanner.validate."""

import pandas as pd

from pa_scanner.config import Settings, VALIDATION_DISABLED
from pa_scanner.engine.setups import SETUPS
from pa_scanner.validate import decide


def stats_row(setup, period, trades, avg_r, pf, target=2.0):
    return {"target_r": target, "period": period, "setup": setup, "trades": trades,
            "avg_r": avg_r, "profit_factor": pf}


def test_decide_applies_all_four_rules():
    rows = [
        stats_row("h2_bull", "in_sample", 500, 0.02, 1.05), stats_row("h2_bull", "out_of_sample", 60, 0.08, 1.2),
        stats_row("l2_bear", "in_sample", 500, 0.02, 1.05), stats_row("l2_bear", "out_of_sample", 40, 0.20, 1.5),
        stats_row("wedge_top", "in_sample", 500, 0.02, 1.05), stats_row("wedge_top", "out_of_sample", 90, 0.05, 1.3),
        stats_row("wedge_bottom", "in_sample", 500, 0.02, 1.05), stats_row("wedge_bottom", "out_of_sample", 90, 0.09, 1.1),
        stats_row("db_bull_flag", "in_sample", 500, -0.01, 0.98), stats_row("db_bull_flag", "out_of_sample", 90, 0.09, 1.3),
        stats_row("ma_gap_bull", "in_sample", 500, 0.5, 2.0, target=1.0),     # other target: ignored
        stats_row("ma_gap_bull", "out_of_sample", 500, 0.5, 2.0, target=1.0),
    ]
    d = decide(pd.DataFrame(rows), target_r=2.0).set_index("setup")
    assert d.loc["h2_bull", "verdict"] == "USABLE"
    assert "OOS trades 40" in d.loc["l2_bear", "why"]                 # too few trades
    assert "OOS avg_r +0.050" in d.loc["wedge_top", "why"]            # 0.05 is not > 0.05
    assert "OOS PF 1.10" in d.loc["wedge_bottom", "why"]              # 1.1 is not > 1.1
    assert "IS avg_r -0.010" in d.loc["db_bull_flag", "why"]          # negative in-sample
    assert d.loc["ma_gap_bull", "verdict"] == "DISABLED"              # no trades at 2R
    assert set(d.index) == set(SETUPS)


def test_default_disabled_setups_match_validation():
    assert Settings().disabled_setups == VALIDATION_DISABLED
    assert set(VALIDATION_DISABLED) <= set(SETUPS)
