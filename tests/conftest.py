"""Every test gets its own config.toml path and curated list path: the real ones in the
project are never touched (the list does not exist unless a test writes it)."""

from __future__ import annotations

import pytest

import pa_scanner.config as config
from pa_scanner.data import store as store_mod


@pytest.fixture(autouse=True)
def _private_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.toml")
    mine = str(tmp_path / "curated.csv")
    monkeypatch.setitem(config.CURATED_DEFAULTS, "file", mine)
    monkeypatch.setattr(config, "CURATED_TEMPLATE",          # a config.toml created in a test names it too
                        config.CURATED_TEMPLATE.replace('"universe/curated.csv"', f'"{mine}"'))


class _OfflineNSE:
    """No NSE bhavcopy in tests unless a test sets store._nse_provider: never the network."""
    not_published = False
    last_error = "offline (tests)"

    def load_session(self, session):
        return {}

    def get(self, identity, session):
        return None


@pytest.fixture(autouse=True)
def _offline_nse(monkeypatch):
    monkeypatch.setattr(store_mod.DailyStore, "_make_nse_provider", staticmethod(_OfflineNSE))


class _OfflineBSE:
    """No BSE bhavcopy in tests unless a test sets store._bse_provider."""
    not_published = False
    last_error = "offline (tests)"

    def load_session(self, session):
        return {}

    def get(self, ticker, session):
        return None


@pytest.fixture(autouse=True)
def _offline_bse(monkeypatch):
    monkeypatch.setattr(store_mod.DailyStore, "_make_bse_provider", staticmethod(_OfflineBSE))


@pytest.fixture(autouse=True)
def _no_company_names(monkeypatch):
    """No company-name lookups against the real NSE / BSE lists (or the network) unless a test
    passes its own pa_scanner.names.Directory."""
    import pandas as pd
    from pa_scanner import lists, names
    empty = pd.DataFrame(columns=["symbol", "series", "name", "code"])
    monkeypatch.setattr(lists, "make_directory", lambda download=False: names.Directory(empty, empty, empty))
    monkeypatch.setattr(lists, "listing_dates", lambda: {})
