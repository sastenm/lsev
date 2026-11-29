"""Unit tests for status parsing in the status relay.

fault_text checks stop at the "backend:" prefix and the field name, so a change
in Pydantic's wording doesn't break them.
"""

import logging

import pytest

from backend.models import GateState, MissionState


def _assert_backend_fault(status, field):
    assert status.state is MissionState.FAULT
    assert status.route_id is None
    assert status.waypoint_index is None
    assert status.fault_text.startswith("backend:")
    assert field in status.fault_text


def _assert_one_warning(records):
    assert [r.levelno for r in records] == [logging.WARNING]


# ------------------------------------------------------------ good statuses --


def test_valid_status_copied_unchanged(relay, status_msg, relay_logs):
    relay.update_status(status_msg)
    status = relay.snapshot().status
    assert status.model_dump(mode="json") == status_msg
    assert status.state is MissionState(status_msg["state"])
    assert relay_logs() == []


@pytest.mark.parametrize("msg", [
    {"state": "IDLE"},
    {"state": "IDLE", "route_id": None, "waypoint_index": None},
    {"state": "READY", "route_id": 1, "waypoint_index": 0},
    {"state": "FAULT", "route_id": 3, "waypoint_index": 7, "fault_text": "GNSS antenna lost"},
], ids=["no_route_fields", "route_fields_none", "lowest_id_and_index", "path_following_fault"])
def test_status_stored_as_reported(relay, relay_logs, msg):
    # Path Following's own FAULT is kept as is: not rewritten, not logged.
    relay.update_status(msg)
    expected = {"route_id": None, "waypoint_index": None, "fault_text": "", **msg}
    assert relay.snapshot().status.model_dump(mode="json") == expected
    assert relay_logs() == []


# ------------------------------------------------------------- bad statuses --


@pytest.mark.parametrize("bad_state", ["STALE", "running", 3, None],
                         ids=["STALE", "lowercase", "untranslated_int", "none"])
def test_unknown_state_becomes_fault(relay, status_msg, relay_logs, bad_state):
    relay.update_status({**status_msg, "state": bad_state})
    _assert_backend_fault(relay.snapshot().status, "state")
    records = relay_logs()
    _assert_one_warning(records)
    assert repr(bad_state) in records[0].getMessage()


BAD_FIELD_CHANGES = {
    "negative_waypoint_index": ("waypoint_index", {"waypoint_index": -1}),
    "route_id_zero": ("route_id", {"route_id": 0}),  # 0 means "no route": ros_link sends None
    "string_route_id": ("route_id", {"route_id": "3"}),
    "int_fault_text": ("fault_text", {"fault_text": 5}),
    "extra_header_key": ("header", {"header": {"stamp": 0}}),
}


@pytest.mark.parametrize("field, changes", list(BAD_FIELD_CHANGES.values()),
                         ids=list(BAD_FIELD_CHANGES))
def test_invalid_field_becomes_fault(relay, status_msg, relay_logs, field, changes):
    relay.update_status({**status_msg, **changes})
    _assert_backend_fault(relay.snapshot().status, field)
    _assert_one_warning(relay_logs())


def test_missing_state_becomes_fault(relay, status_msg, relay_logs):
    msg = dict(status_msg)
    del msg["state"]
    relay.update_status(msg)
    _assert_backend_fault(relay.snapshot().status, "state")
    _assert_one_warning(relay_logs())


def test_status_that_is_not_a_dict_becomes_fault(relay, relay_logs):
    relay.update_status(None)
    status = relay.snapshot().status
    assert status.state is MissionState.FAULT
    assert status.fault_text.startswith("backend:")
    _assert_one_warning(relay_logs())


def test_bad_status_arrives_fresh(relay, clock, status_msg, position_msg):
    relay.update_status(status_msg)
    relay.update_position(position_msg)  # t = 0.0
    clock.now = 1.5
    relay.update_status({**status_msg, "state": "STALE"})
    clock.now = 1.75
    snap = relay.snapshot()
    assert snap.status_age_s == 0.25
    assert snap.status_stale is False
    assert snap.gate_state is GateState.FAULT  # FAULT, not STALE: the operator sees FAULT


def test_good_status_after_bad_recovers(relay, status_msg, position_msg):
    relay.update_position(position_msg)
    relay.update_status({**status_msg, "state": "STALE"})
    assert relay.snapshot().gate_state is GateState.FAULT
    relay.update_status(status_msg)
    snap = relay.snapshot()
    assert snap.status.model_dump(mode="json") == status_msg
    assert snap.gate_state is GateState(status_msg["state"])
