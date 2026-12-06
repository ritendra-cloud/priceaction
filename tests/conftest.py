"""Every test gets its own config.toml path: the real one in the project is never touched."""

from __future__ import annotations

import pytest

import pa_scanner.config as config


@pytest.fixture(autouse=True)
def _private_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.toml")
