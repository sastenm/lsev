"""Unit tests for staleness in the status relay.

Time comes only from the fake clock in conftest.py.
"""

import dataclasses
import inspect
import math
import time

import pytest
from pydantic import ValidationError

from backend.models import GateState, MissionState, VehiclePosition
from backend.status_relay import RelaySnapshot, StatusRelay

OTHER = {"status": "position", "position": "status"}


def _send(relay, which, status_msg, position_msg):
    if which == "status":
        relay.update_status(status_msg)
    else:
        relay.update_position(position_msg)


def _send_both(relay, status_msg, position_msg):
    relay.update_status(status_msg)
    relay.update_position(position_msg)


# ------------------------------------------------------------------ the API --


def test_snapshot_fields():
    # The gate and telemetry both read these.
    assert {f.name for f in dataclasses.fields(RelaySnapshot)} == {
        "status", "position", "status_age_s", "position_age_s",
        "status_stale", "position_stale", "gate_state",
    }


def test_default_clock_is_monotonic():
    # Never wall-clock time: the offline Jetson's clock can jump.
    assert inspect.signature(StatusRelay).parameters["clock"].default is time.monotonic


@pytest.mark.parametrize("attr, field, value", [
    ("status", "state", MissionState.READY),
    ("position", "latitude", 0.0),
], ids=["status", "position"])
def test_snapshot_status_and_position_are_read_only(
        relay, status_msg, position_msg, attr, field, value):
    # The relay and every snapshot share these objects, so changing one would
    # change what all later readers see. Needs frozen=True in models.py.
    _send_both(relay, status_msg, position_msg)
    with pytest.raises(ValidationError):
        setattr(getattr(relay.snapshot(), attr), field, value)
    sent = {"status": status_msg, "position": position_msg}[attr]
    assert getattr(relay.snapshot(), attr).model_dump(mode="json") == sent


# ---------------------------------------------------------------- staleness --


def test_nothing_received_is_stale(relay):
    snap = relay.snapshot()
    assert snap.status is None
    assert snap.position is None
    assert snap.status_age_s is None
    assert snap.position_age_s is None
    assert snap.status_stale is True
    assert snap.position_stale is True
    assert snap.gate_state is GateState.STALE


@pytest.mark.parametrize("received", ["status", "position"])
def test_one_input_never_received_is_stale(relay, status_msg, position_msg, received):
    _send(relay, received, status_msg, position_msg)
    snap = relay.snapshot()
    missing = OTHER[received]
    assert getattr(snap, f"{received}_stale") is False
    assert getattr(snap, f"{missing}_stale") is True
    assert getattr(snap, f"{missing}_age_s") is None
    assert snap.gate_state is GateState.STALE


@pytest.mark.parametrize("age, stale", [
    (1.9, False), (1.999, False), (2.0, True), (4.0, True),
])
def test_stale_at_two_seconds(relay, clock, status_msg, position_msg, age, stale):
    _send_both(relay, status_msg, position_msg)  # t = 0.0
    clock.now = age
    snap = relay.snapshot()
    assert snap.status_age_s == age
    assert snap.position_age_s == age
    assert snap.status_stale is stale
    assert snap.position_stale is stale
    assert snap.gate_state is (GateState.STALE if stale else GateState(status_msg["state"]))


@pytest.mark.parametrize("refreshed", ["status", "position"])
def test_inputs_go_stale_independently(relay, clock, status_msg, position_msg, refreshed):
    _send_both(relay, status_msg, position_msg)  # t = 0.0
    clock.now = 1.5
    _send(relay, refreshed, status_msg, position_msg)
    clock.now = 2.5
    snap = relay.snapshot()
    other = OTHER[refreshed]
    assert getattr(snap, f"{refreshed}_age_s") == 1.0
    assert getattr(snap, f"{refreshed}_stale") is False
    assert getattr(snap, f"{other}_age_s") == 2.5
    assert getattr(snap, f"{other}_stale") is True
    assert snap.gate_state is GateState.STALE


@pytest.mark.parametrize("state", list(MissionState), ids=lambda s: s.value)
def test_fresh_gate_state_is_reported_state(relay, status_msg, position_msg, state):
    _send_both(relay, {**status_msg, "state": state.value}, position_msg)
    snap = relay.snapshot()
    assert type(snap.gate_state) is GateState  # converted, not a MissionState
    assert snap.gate_state.value == state.value


def test_bad_status_with_old_position_is_stale(relay, clock, status_msg, position_msg):
    relay.update_position(position_msg)  # t = 0.0
    clock.now = 2.0
    relay.update_status({**status_msg, "state": "STALE"})  # stored as a fresh FAULT
    snap = relay.snapshot()
    assert snap.status.state is MissionState.FAULT
    assert snap.gate_state is GateState.STALE


def test_bad_status_with_bad_position_is_stale(relay, status_msg, position_msg):
    relay.update_position(position_msg)
    relay.update_position({**position_msg, "latitude": math.nan})
    relay.update_status({**status_msg, "state": "STALE"})
    snap = relay.snapshot()
    assert snap.status.state is MissionState.FAULT
    assert snap.gate_state is GateState.STALE


# --------------------------------------------------------------- positions --


@pytest.mark.parametrize("changes", [
    {},
    {"fix_quality": "NO_FIX"},
], ids=["typical", "no_fix"])
def test_valid_position_copied_unchanged(relay, position_msg, changes):
    msg = {**position_msg, **changes}
    relay.update_position(msg)
    snap = relay.snapshot()
    assert snap.position.model_dump(mode="json") == msg
    assert snap.position_stale is False


BAD_POSITION_CHANGES = {
    "nan_latitude": {"latitude": math.nan},
    "string_latitude": {"latitude": "44.5"},
    "untranslated_fix_constant": {"fix_quality": 3},
    "extra_header_key": {"header": {"stamp": 0}},
}


@pytest.mark.parametrize("changes", list(BAD_POSITION_CHANGES.values()),
                         ids=list(BAD_POSITION_CHANGES))
def test_bad_position_is_stale_at_once_and_keeps_last_good(
        relay, clock, status_msg, position_msg, changes):
    _send_both(relay, status_msg, position_msg)  # good, t = 0.0
    clock.now = 0.5
    relay.update_position({**position_msg, **changes})
    clock.now = 0.75
    snap = relay.snapshot()
    assert snap.position_stale is True  # well under 2.0 s
    assert snap.gate_state is GateState.STALE
    assert snap.position == VehiclePosition.model_validate(position_msg)  # last good, for display
    assert snap.position_age_s == 0.75  # age of the last good position
    assert snap.status_stale is False


def test_bad_position_before_any_good_one(relay, status_msg, position_msg):
    relay.update_status(status_msg)
    relay.update_position({**position_msg, "latitude": math.nan})
    snap = relay.snapshot()
    assert snap.position is None
    assert snap.position_age_s is None
    assert snap.position_stale is True
    assert snap.gate_state is GateState.STALE


def test_good_position_after_bad_clears_it(relay, clock, status_msg, position_msg):
    _send_both(relay, status_msg, position_msg)  # t = 0.0
    clock.now = 0.5
    relay.update_position({**position_msg, "latitude": math.nan})
    clock.now = 1.0
    newer = {**position_msg, "latitude": 44.5640}
    relay.update_position(newer)
    clock.now = 1.25
    snap = relay.snapshot()
    assert snap.position == VehiclePosition.model_validate(newer)
    assert snap.position_age_s == 0.25
    assert snap.position_stale is False
    assert snap.gate_state is GateState(status_msg["state"])
