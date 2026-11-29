"""load_settings(): values, defaults, and the fail-closed token rule."""

import pytest

from backend.config import (
    DEFAULT_DB_PATH,
    DEFAULT_MAP_TILES_DIR,
    ENV_DB_PATH,
    ENV_MAP_TILES_DIR,
    ENV_OPERATOR_TOKEN,
    WEB_DIR,
    ConfigError,
    Settings,
    load_settings,
)

TOKEN = "this-is-a-test-token-123"


def test_reads_values_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_DB_PATH, str(tmp_path / "routes.db"))
    monkeypatch.setenv(ENV_MAP_TILES_DIR, str(tmp_path / "tiles"))
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, TOKEN)
    assert load_settings() == Settings(
        db_path=tmp_path / "routes.db",
        map_tiles_dir=tmp_path / "tiles",
        operator_token=TOKEN,
    )


def test_token_surrounding_whitespace_is_stripped(monkeypatch):
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, f"  {TOKEN}\n")
    assert load_settings().operator_token == TOKEN


@pytest.mark.parametrize("value", [None, "", "   "], ids=["unset", "empty", "whitespace"])
def test_missing_or_empty_token_refuses(monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(ENV_OPERATOR_TOKEN, value)
    with pytest.raises(ConfigError, match=f"^{ENV_OPERATOR_TOKEN} is not set or empty; refusing to start$"):
        load_settings()


# Helps prevent token from being leaked in logs or responses
def test_token_not_in_repr(monkeypatch):
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, TOKEN)
    assert TOKEN not in repr(load_settings())
