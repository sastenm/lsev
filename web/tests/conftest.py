"""Fixtures shared by every test (unit and integration)."""

import pytest

from backend.config import ENV_DB_PATH, ENV_MAP_TILES_DIR, ENV_OPERATOR_TOKEN


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Start every test with none of our variables set, whatever the developer's shell has.

    Tests that need a value set it with monkeypatch.setenv.
    """
    for name in (ENV_DB_PATH, ENV_MAP_TILES_DIR, ENV_OPERATOR_TOKEN):
        monkeypatch.delenv(name, raising=False)
