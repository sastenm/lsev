"""Mission endpoints on the real app: POST /api/mission/load and POST /api/mission/command.

The vehicle is a FakeLink. Until a test calls report(), nothing has been received and the
state is STALE. Pause is allowed in every state, so a test that just needs a command to reach
the vehicle sends pause.

Both endpoints share the code that calls the vehicle, so each of its outcomes (rejected, no
link, no answer, exception) is tested through only one of them.
"""

import sqlite3
import time

import pytest

from backend.deps import LINK_UNAVAILABLE_DETAIL
from backend.fake_link import FakeScriptError
from backend.main import app
from backend.models import Command, CommandResult, GateAction
from backend.vehicle_link import SERVICE_TIMEOUT_S, LinkReply

LOAD = "/api/mission/load"
COMMAND = "/api/mission/command"
NO_ANSWER_DETAIL = "no answer, check the vehicle status"  # exact text the operator sees
STALE_START = "start is not allowed while vehicle status or position is stale"

ROUTE = {
    "name": "Test loop",
    "waypoints": [
        {"latitude": 44.5672345, "longitude": -123.2789012},
        {"latitude": 44.5675678, "longitude": -123.2781234},
    ],
}


# ---------------------------------------------------- fixtures and helpers --


@pytest.fixture
def post(client, auth):
    """post(path, **body): send `body` as JSON with the operator token."""
    return lambda path, **body: client.post(path, json=body, headers=auth)


@pytest.fixture
def rid(post) -> int:
    """The id of a saved route."""
    return post("/api/routes", **ROUTE).json()["id"]


@pytest.fixture
def link(client, relay, fake_link):
    """The fake link, on the running app. The app also gets the relay the fake pushes to, so
    time moves only when a test sets clock.now."""
    app.state.relay = relay
    app.state.link = fake_link
    return fake_link


@pytest.fixture
def report(link, position_msg):
    """report(state, route_id): the vehicle sends a fresh status and position."""
    def push(state: str, route_id: int | None = None) -> None:
        link.push_position(position_msg)
        link.push_status({"state": state, "route_id": route_id})

    return push


def _rows() -> list[tuple]:
    """command_log rows, newest first, without id and time."""
    return [(e.command, e.route_id, e.result, e.reason)
            for e in app.state.store.recent_commands()]


# -------------------------------------------------------------------- load --


def test_load_sends_the_stored_route_unchanged(post, rid, link, report):
    report("IDLE")
    link.accept()
    response = post(LOAD, route_id=rid)
    assert response.status_code == 200
    assert response.json() == {"result": "accepted", "reason": ""}
    [call] = link.calls
    assert call.method == "load_route"
    assert call.args == (app.state.store.get(rid),)
    assert _rows() == [(GateAction.LOAD, rid, CommandResult.ACCEPTED, "")]


def test_load_of_unsaved_route_gives_404(post, link, report):
    report("IDLE")
    response = post(LOAD, route_id=99)
    assert response.status_code == 404
    assert response.json() == {"detail": "route 99 not found"}
    assert link.calls == ()
    assert _rows() == [(GateAction.LOAD, 99, CommandResult.REFUSED, "route 99 not found")]


def test_load_refused_by_gate_gives_409(post, rid, link, report):
    report("RUNNING", rid)
    response = post(LOAD, route_id=rid)
    reason = "load is not allowed while the vehicle is RUNNING"
    assert response.status_code == 409
    assert response.json() == {"detail": reason}
    assert link.calls == ()
    assert _rows() == [(GateAction.LOAD, rid, CommandResult.REFUSED, reason)]


def test_rejected_by_path_following_gives_409(post, rid, link, report):
    report("IDLE")
    link.reject("route too long")
    response = post(LOAD, route_id=rid)
    assert response.status_code == 409
    assert response.json() == {"detail": "route too long"}
    assert _rows() == [(GateAction.LOAD, rid, CommandResult.REJECTED, "route too long")]


# ---------------------------------------------------------- start and resume --


@pytest.mark.parametrize(("command", "state"), [("start", "READY"), ("resume", "PAUSED")])
def test_motion_forwards_the_requested_route_id(post, rid, link, report, command, state):
    # The vehicle reports a different route: the request's id is sent, and Path Following
    # compares the two.
    report(state, rid + 1)
    link.accept()
    assert post(COMMAND, command=command, route_id=rid).status_code == 200
    [call] = link.calls
    assert call.method == "send_command"
    assert call.args == (Command(command), rid)
    assert _rows() == [(GateAction(command), rid, CommandResult.ACCEPTED, "")]


def test_start_refused_when_only_position_is_stale(post, rid, link, report, clock):
    report("READY", rid)
    clock.now = 2.0
    link.push_status({"state": "READY", "route_id": rid})  # fresh status, 2 s old position
    response = post(COMMAND, command="start", route_id=rid)
    assert response.status_code == 409
    assert response.json() == {"detail": STALE_START}
    assert link.calls == ()
    assert _rows() == [(GateAction.START, rid, CommandResult.REFUSED, STALE_START)]


def test_start_for_unsaved_route_gives_409(post, link, report):
    # E.g. deleted while loaded, before a status named it: Path Following would accept the
    # same id, but the map could no longer draw the path.
    report("READY", 99)
    response = post(COMMAND, command="start", route_id=99)
    reason = "route 99 is not saved; load a saved route"
    assert response.status_code == 409
    assert response.json() == {"detail": reason}
    assert link.calls == ()
    assert _rows() == [(GateAction.START, 99, CommandResult.REFUSED, reason)]


# ---------------------------------------------------------- pause and cancel --


@pytest.mark.parametrize("command", ["pause", "cancel"])
def test_stop_always_goes_out(post, link, command):
    # Neither a stale state (nothing received) nor a bad route id may block a stop.
    link.accept()
    assert post(COMMAND, command=command, route_id="not an id").status_code == 200
    assert link.calls[0].args == (Command(command), None)
    assert _rows() == [(GateAction(command), None, CommandResult.ACCEPTED, "")]


# ------------------------------------------- no link, no answer, exceptions --


def test_no_link_gives_503(post):
    response = post(COMMAND, command="pause")
    assert response.status_code == 503
    assert response.json() == {"detail": LINK_UNAVAILABLE_DETAIL}
    assert _rows() == [(GateAction.PAUSE, None, CommandResult.UNAVAILABLE,
                        LINK_UNAVAILABLE_DETAIL)]


def test_late_answer_gives_504_and_is_not_retried(post, link):
    link.answer_after(SERVICE_TIMEOUT_S + 0.5, LinkReply(accepted=True))
    link.accept()  # would be used by a retry
    response = post(COMMAND, command="pause")
    assert response.status_code == 504
    assert response.json() == {"detail": NO_ANSWER_DETAIL}
    assert len(link.calls) == 1
    assert _rows() == [(GateAction.PAUSE, None, CommandResult.NO_ANSWER, NO_ANSWER_DETAIL)]


def test_link_exception_is_logged_as_error_and_raised(post, link, caplog):
    # Not a timeout: the outcome is unknown, but it must not look like "no answer".
    with pytest.raises(FakeScriptError):  # nothing scripted
        post(COMMAND, command="pause")
    assert _rows() == [(GateAction.PAUSE, None, CommandResult.ERROR,
                        "vehicle link raised FakeScriptError")]
    assert "vehicle link raised on pause" in caplog.text


# ---------------------------------------------------------- command log --


def test_failed_log_write_does_not_change_the_answer(post, link, monkeypatch, caplog):
    # A 500 after an accepted command would hide a command the vehicle received.
    def broken(*args):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(app.state.store, "log_command", broken)
    link.accept()
    assert post(COMMAND, command="pause").status_code == 200
    assert "command_log write failed" in caplog.text


def test_slow_log_write_is_outside_the_timeout(post, link, monkeypatch):
    # Inside the timeout block, a slow write would turn an accepted command into a 504.
    def slow(*args):
        time.sleep(SERVICE_TIMEOUT_S + 0.1)

    monkeypatch.setattr(app.state.store, "log_command", slow)
    link.accept()
    assert post(COMMAND, command="pause").status_code == 200
