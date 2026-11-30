"""Shared fixtures for the unit tests."""

import logging

import pytest

RELAY_LOGGER = "backend.status_relay"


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
def status_msg() -> dict:
    """A valid status as ros_link.py would hand it over (a fresh dict per test)."""
    return {"state": "RUNNING", "route_id": 3, "waypoint_index": 1, "fault_text": ""}


@pytest.fixture
def position_msg() -> dict:
    """A valid position as ros_link.py would hand it over (a fresh dict per test)."""
    return {"latitude": 44.5638, "longitude": -123.2794, "heading_deg": 90.0,
            "speed_mps": 1.5, "fix_quality": "RTK_FIXED"}


@pytest.fixture
def relay_logs(caplog):
    """A function returning the status relay's log records so far (INFO and up)."""
    caplog.set_level(logging.INFO, logger=RELAY_LOGGER)

    # lambda function able to be called in tests. Records are read when the test calls it,
    # after the relay has logged, not when this fixture runs
    return lambda: [r for r in caplog.records if r.name == RELAY_LOGGER]


@pytest.fixture
def anyio_backend() -> str:
    # Pins async tests to asyncio.
    return "asyncio"


@pytest.fixture
def fake_link(relay, clock):
    """A FakeLink writing to `relay` and stamping send times from `clock`."""
    from backend.fake_link import FakeLink

    return FakeLink(relay, clock=clock)


@pytest.fixture
def assert_matches_vehicle_link():
    """A function that fails unless `cls` has every async VehicleLink method, async, with
    the interface's exact signature. isinstance with the Protocol checks only the names,
    so a sync method or wrong parameters would pass it. Reuse for the ROS link.
    """
    import inspect

    from backend.vehicle_link import VehicleLink

    def check(cls: type) -> None:
        names = {n for n, f in vars(VehicleLink).items() if inspect.iscoroutinefunction(f)}
        assert names == {"start", "stop", "load_route", "send_command"}, (
            f"VehicleLink's methods changed: {sorted(names)}"
        )
        for name in sorted(names):
            got = getattr(cls, name, None)
            want = getattr(VehicleLink, name)
            assert got is not None, f"{cls.__name__}.{name} is missing"
            assert inspect.iscoroutinefunction(got), f"{cls.__name__}.{name} is not async"
            assert inspect.signature(got) == inspect.signature(want), (
                f"{cls.__name__}.{name}{inspect.signature(got)} does not match "
                f"VehicleLink.{name}{inspect.signature(want)}"
            )

    return check
