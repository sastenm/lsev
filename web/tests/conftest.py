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


class FakeClock:
    """Stands in for time.monotonic. Time moves only when a test sets `now`."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def relay(clock):
    # Imported here, not at the top, so a broken status_relay.py fails only the
    # tests that use it, not test_validator.py and test_command_gate.py.
    from backend.status_relay import StatusRelay

    return StatusRelay(clock=clock)


@pytest.fixture
def fake_link(relay, clock):
    """A FakeLink writing to `relay` and stamping send times from `clock`."""
    from backend.fake_link import FakeLink

    return FakeLink(relay, clock=clock)


@pytest.fixture
def position_msg() -> dict:
    """A valid position as ros_link.py would hand it over (a fresh dict per test)."""
    return {"latitude": 44.5638, "longitude": -123.2794, "heading_deg": 90.0,
            "speed_mps": 1.5, "fix_quality": "RTK_FIXED"}
