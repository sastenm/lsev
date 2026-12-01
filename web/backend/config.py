"""Backend settings, read from environment variables at startup.

For local runs, put the variables in web/.env and start with `uv run --env-file .env ...`
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

ENV_DB_PATH = "LSEV_DB_PATH"
ENV_MAP_TILES_DIR = "LSEV_MAP_TILES_DIR"
ENV_OPERATOR_TOKEN = "LSEV_OPERATOR_TOKEN"

# Defaults are anchored at web/, so they don't depend on the directory uvicorn starts in.
WEB_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = WEB_DIR / "lsev.db"
DEFAULT_MAP_TILES_DIR = WEB_DIR / "tiles"

# The token value web/.env.example ships with. It is public (in git), so a server still using
# it is unprotected: refuse to start. Keep in step with .env.example (test_config.py checks).
PLACEHOLDER_TOKEN = "TODO-set-a-password-token"


class ConfigError(RuntimeError):
    """A setting is missing or invalid. The message names the variable, never its value."""


@dataclass(frozen=True)
class Settings:
    db_path: Path
    map_tiles_dir: Path
    # repr=False keeps the token out of reprs, logs and tracebacks.
    operator_token: str = field(repr=False)


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Read settings from `environ` (default: os.environ).

    Raises ConfigError when the operator token is missing, empty, only whitespace, or still
    the .env.example placeholder: the backend does not run without a real token.
    Relative paths are resolved against web/, like the defaults.
    """
    env = os.environ if environ is None else environ

    token = env.get(ENV_OPERATOR_TOKEN, "").strip()     # strip whitespace, easy to accidentally leave in .env
    if not token:
        raise ConfigError(f"{ENV_OPERATOR_TOKEN} is not set or empty; refusing to start")
    if token == PLACEHOLDER_TOKEN:
        raise ConfigError(f"{ENV_OPERATOR_TOKEN} is still the .env.example placeholder; refusing to start")
    return Settings(
        db_path=_path(env, ENV_DB_PATH, DEFAULT_DB_PATH),
        map_tiles_dir=_path(env, ENV_MAP_TILES_DIR, DEFAULT_MAP_TILES_DIR),
        operator_token=token,
    )


def _path(env: Mapping[str, str], name: str, default: Path) -> Path:
    """The path in `name`, or `default` when unset. A relative path is taken relative to web/,
    so it doesn't depend on the directory the server starts in (shell or systemd)."""
    value = env.get(name, "").strip()
    if not value:
        return default
    path = Path(value)
    return path if path.is_absolute() else WEB_DIR / path
