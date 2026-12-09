"""Every test gets its own config.toml path: the real one in the project is never touched."""

from __future__ import annotations

import pytest

import pa_scanner.config as config
from pa_scanner.data import store as store_mod


@pytest.fixture(autouse=True)
def _private_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.toml")


class _OfflineNSE:
    """No bhavcopy in tests unless a test sets store._nse_provider: never the network."""
    not_published = False
    last_error = "offline (tests)"

    def load_session(self, session):
        return {}

    def get(self, identity, session):
        return None


@pytest.fixture(autouse=True)
def _offline_nse(monkeypatch):
    monkeypatch.setattr(store_mod.DailyStore, "_make_nse_provider", staticmethod(_OfflineNSE))
