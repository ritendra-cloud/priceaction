"""Symbol identity and normalisation.

Copied from symbol_utils.py, universe.py and canonical_eod.py of AI Chart Scanner.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import pandas as pd

# Exchange symbol changes that remain in older cached universe files.
SYMBOL_ALIASES: Final[dict[str, str]] = {
    "LTIM.NS": "LTM.NS",
}


def canonical_symbol(symbol: object) -> str:
    """Upper-case symbol without the .NS / .BO suffix."""
    value = str(symbol or "").strip().upper()
    for suffix in (".NS", ".BO"):
        if value.endswith(suffix):
            value = value[: -len(suffix)]
    return value


def normalize_market_symbol(symbol: str) -> str:
    """Normalize a market symbol and apply known exchange ticker changes."""
    normalized = str(symbol).strip().upper()
    if normalized and not normalized.startswith("^") and not normalized.endswith((".NS", ".BO")):
        normalized += ".NS"
    return SYMBOL_ALIASES.get(normalized, normalized)


@dataclass(frozen=True)
class SymbolIdentity:
    """Central identity; provider aliases never become canonical identity."""

    canonical_symbol: str
    exchange: str
    nse_symbol: str | None
    yahoo_symbol: str
    broker_instrument_token: str | None = None
    series_hint: str | None = None


def resolve_symbol_identity(symbol: object, broker_token: object = None) -> SymbolIdentity:
    """Resolve NSE/BSE aliases without depending on Yahoo's ticker syntax."""
    raw = str(symbol or "").strip().upper()
    exchange = "BSE" if raw.endswith(".BO") else "INDEX" if raw.startswith("^") else "NSE"
    canonical = canonical_symbol(raw)
    yahoo = raw if raw.endswith((".NS", ".BO")) or raw.startswith("^") else f"{canonical}.NS"
    nse_symbol = canonical if exchange == "NSE" else None
    series_hint = None
    if nse_symbol:
        # SME / trade-to-trade series were encoded in a Yahoo alias
        # (EFFWA-SM.NS) while NSE identifies the security as EFFWA, series SM.
        for suffix in ("-SM", "-BE", "-BZ", "-ST"):
            if nse_symbol.endswith(suffix):
                nse_symbol = nse_symbol[: -len(suffix)]
                series_hint = suffix[1:]
                break
    token = None
    if broker_token is not None and not pd.isna(broker_token):
        token = str(broker_token).strip() or None
    return SymbolIdentity(canonical, exchange, nse_symbol, yahoo, token, series_hint)
