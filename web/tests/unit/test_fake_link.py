"""FakeLink: scripted replies, call records that survive cancellation, relay pass-through.

The caller's timeout here is SHORT (the real one is 1.0 s) and a late answer comes after
LATE, well past SHORT, so the suite stays fast. Calls that must answer go through
`answered`, so a broken fake fails the test instead of hanging the suite.
"""

import asyncio
from datetime import UTC, datetime

import pytest

from backend.fake_link import FakeLink, FakeScriptError, LinkCall
from backend.models import (
    Command,
    MissionState,
    Route,
    VehiclePosition,
    VehicleStatus,
    Waypoint,
)
from backend.vehicle_link import LinkReply

pytestmark = pytest.mark.anyio

SHORT = 0.02  # caller's timeout in these tests
LATE = 0.1    # delay of an answer that comes after the caller gave up
GUARD = 1.0   # upper bound for calls that must answer


async def answered(call):
    """Await a call that must answer. A TimeoutError here means the fake never replied."""
    async with asyncio.timeout(GUARD):
        return await call


@pytest.fixture
def route() -> Route:
    now = datetime.now(UTC)
    return Route(
        id=3,
        name="loop",
        waypoints=[Waypoint(latitude=44.5638, longitude=-123.2794),
                   Waypoint(latitude=44.5640, longitude=-123.2790)],
        created_at=now,
        updated_at=now,
    )


# ------------------------------------------------------------ scripted replies --


async def test_accept_returns_accepted_reply(fake_link, route):
    fake_link.accept()
    assert await answered(fake_link.load_route(route)) == LinkReply(accepted=True, reason="")


async def test_reject_passes_reason_through_unchanged(fake_link):
    fake_link.reject("  route too long  ")
    reply = await answered(fake_link.send_command(Command.START, 3))
    assert reply == LinkReply(accepted=False, reason="  route too long  ")


# ----------------------------------------------------- never answer / late answer --


async def test_never_answer_times_out_and_is_recorded_once(fake_link, clock):
    clock.now = 7.0
    fake_link.never_answer()
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(SHORT):
            await fake_link.send_command(Command.START, 3)
    assert fake_link.calls == (LinkCall("send_command", (Command.START, 3), 7.0),)
    assert fake_link.pending == 0


async def test_late_answer_after_timeout_is_lost_and_recorded_once(fake_link, clock, route):
    clock.now = 4.0
    fake_link.answer_after(LATE, LinkReply(accepted=True))
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(SHORT):
            await fake_link.load_route(route)
    await asyncio.sleep(2 * LATE)  # past the moment the answer would have come
    assert fake_link.calls == (LinkCall("load_route", (route,), 4.0),)
    assert fake_link.pending == 0


async def test_late_answer_within_timeout_is_returned(fake_link):
    fake_link.answer_after(SHORT, LinkReply(accepted=False, reason="busy"))
    reply = await answered(fake_link.send_command(Command.RESUME, 3))
    assert reply == LinkReply(accepted=False, reason="busy")


# ------------------------------------------------------------------ call records --


async def test_calls_recorded_in_order_with_send_time(fake_link, clock, route):
    for _ in range(3):
        fake_link.accept()
    clock.now = 10.0
    await answered(fake_link.load_route(route))
    clock.now = 12.5
    await answered(fake_link.send_command(Command.START, 3))
    await answered(fake_link.send_command(Command.PAUSE, None))
    assert fake_link.calls == (
        LinkCall("load_route", (route,), 10.0),
        LinkCall("send_command", (Command.START, 3), 12.5),
        LinkCall("send_command", (Command.PAUSE, None), 12.5),
    )


async def test_empty_script_raises_and_still_records(fake_link):
    with pytest.raises(FakeScriptError):
        await answered(fake_link.send_command(Command.CANCEL, None))
    assert len(fake_link.calls) == 1


# ----------------------------------------------------------- relay pass-through --


def test_push_status_and_position_reach_the_relay(fake_link, relay, status_msg, position_msg):
    fake_link.push_status(status_msg)
    fake_link.push_position(position_msg)
    snap = relay.snapshot()
    assert snap.status == VehicleStatus.model_validate(status_msg)
    assert snap.position == VehiclePosition.model_validate(position_msg)


def test_bad_messages_are_passed_on_unrepaired(fake_link, relay, status_msg, position_msg):
    fake_link.push_status({**status_msg, "state": "running"})  # lowercase: the relay rejects it
    fake_link.push_position(position_msg)  # a good one first, or position is stale anyway
    fake_link.push_position({**position_msg, "heading_deg": 400.0})
    snap = relay.snapshot()
    assert snap.status.state == MissionState.FAULT
    assert snap.position_stale


# --------------------------------------------------------------------- interface --


def test_fake_link_matches_vehicle_link(assert_matches_vehicle_link):
    assert_matches_vehicle_link(FakeLink)
