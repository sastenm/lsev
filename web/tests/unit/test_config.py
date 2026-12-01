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


def test_relative_paths_resolve_against_web_dir(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # the directory uvicorn starts in must not matter
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, TOKEN)
    monkeypatch.setenv(ENV_DB_PATH, "data/routes.db")
    monkeypatch.setenv(ENV_MAP_TILES_DIR, "my-tiles")
    settings = load_settings()
    assert settings.db_path == WEB_DIR / "data" / "routes.db"
    assert settings.map_tiles_dir == WEB_DIR / "my-tiles"


def test_env_example_placeholder_token_refuses(monkeypatch):
    # Read from the real file, so the constant in config.py can't drift from what
    # .env.example ships. The app itself never reads .env.example.
    lines = (WEB_DIR / ".env.example").read_text().splitlines()
    placeholder = next(line.split("=", 1)[1].strip() for line in lines
                       if line.startswith(f"{ENV_OPERATOR_TOKEN}="))
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, placeholder)
    with pytest.raises(
        ConfigError,
        match=f"^{ENV_OPERATOR_TOKEN} is still the .env.example placeholder; refusing to start$",
    ):
        load_settings()


# Helps prevent token from being leaked in logs or responses
def test_token_not_in_repr(monkeypatch):
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, TOKEN)
    assert TOKEN not in repr(load_settings())
