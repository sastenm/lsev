"""Fixtures shared by every test (unit and integration)."""

import os
import tempfile
from collections.abc import Generator
from pathlib import Path

import pytest

from backend.config import ENV_DB_PATH, ENV_MAP_TILES_DIR, ENV_OPERATOR_TOKEN

# A filesystem in RAM on Linux (WSL, the Jetson). Missing on macOS and Windows.
# Much faster for the test suite because it doesn't have to wait on full sync file writes.
SHM_DIR = Path("/dev/shm")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Start every test with none of our variables set, whatever the developer's shell has.

    Tests that need a value set it with monkeypatch.setenv.
    """
    for name in (ENV_DB_PATH, ENV_MAP_TILES_DIR, ENV_OPERATOR_TOKEN):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def db_dir(tmp_path) -> Generator[Path]:
    """A fresh, empty folder for test databases: in /dev/shm if it exists, else tmp_path.
    """

    # No usable /dev/shm (macOS, Windows): use tmp_path.
    if not (SHM_DIR.is_dir() and os.access(SHM_DIR, os.W_OK)):
        yield tmp_path
        return
    # Otherwise a fresh folder in /dev/shm, deleted when the test ends.
    with tempfile.TemporaryDirectory(dir=SHM_DIR, prefix="lsev-test-") as path:
        yield Path(path)
