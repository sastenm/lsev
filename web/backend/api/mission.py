"""Mission endpoints under /api/mission: load a saved route, and start / pause / resume / cancel.

These are the only endpoints that make the vehicle move or stop. When in doubt they refuse
load, start and resume, never pause or cancel. Both need the operator token (router level).

Each request, in this order:
1. requested_at, then one relay snapshot; the command gate decides on its gate_state.
2. Gate refused: 409 with the gate's reason. The link is never called.
3. Route checks: load needs a saved route (404); start and resume need their route to be
   still saved (409). Pause and cancel skip this.
4. No vehicle link: 503.
5. One call to Path Following inside one asyncio.timeout, never retried. No answer in
   time: 504 (outcome unknown). Path Following said no: 409 with its reason. Yes: 200.

Every request that reaches an endpoint gets exactly one command_log row, written outside the
timeout block (a thread can't be cancelled). A failed log write is logged and never changes
the answer. The store blocks, so it is called through asyncio.to_thread.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status

from backend.auth import require_operator_token
from backend.deps import LINK_UNAVAILABLE_DETAIL, OptionalLinkDep, RelayDep, StoreDep
from backend.gate import check
from backend.models import (
    CommandRequest,
    CommandResult,
    GateAction,
    LoadRequest,
    MissionReply,
    MOTION_COMMANDS,
)
from backend.store import RouteStore
from backend.vehicle_link import SERVICE_TIMEOUT_S, LinkReply, VehicleLink

logger = logging.getLogger(__name__)

NO_ANSWER_DETAIL = "no answer, check the vehicle status"
NO_REASON_DETAIL = "rejected by Path Following, no reason given"

mission_router = APIRouter(
    prefix="/api/mission", tags=["mission"], dependencies=[Depends(require_operator_token)]
)


@dataclass(frozen=True, slots=True)
class _LogRow:
    """The command_log fields every outcome of one request shares."""

    store: RouteStore
    requested_at: datetime
    action: GateAction
    route_id: int | None  # what was (or would have been) forwarded

    async def write(self, result: CommandResult, reason: str = "") -> None:
        """Add the row. A failure is logged and swallowed: a 500 after an accepted start
        would hide a command the vehicle received."""
        try:
            await asyncio.to_thread(
                self.store.log_command,
                self.requested_at, self.action, self.route_id, result, reason,
            )
        except Exception:
            logger.exception("command_log write failed for %s (%s)",
                             self.action.value, result.value)


async def _forward(
    row: _LogRow,
    link: VehicleLink | None,
    call: Callable[[VehicleLink], Awaitable[LinkReply]],
) -> MissionReply:
    """One call to Path Following, its outcome logged and turned into a reply."""
    if link is None:
        await row.write(CommandResult.UNAVAILABLE, LINK_UNAVAILABLE_DETAIL)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, LINK_UNAVAILABLE_DETAIL)

    try:
        async with asyncio.timeout(SERVICE_TIMEOUT_S):
            reply = await call(link)
    except TimeoutError:
        # Outcome unknown, not failed: Path Following may have acted on it. Never retried.
        await row.write(CommandResult.NO_ANSWER, NO_ANSWER_DETAIL)
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, NO_ANSWER_DETAIL) from None
    except Exception as exc:
        # Outcome unknown too, but this is a bug, not "no answer": log it, then re-raise (500).
        logger.exception("vehicle link raised on %s", row.action.value)
        await row.write(CommandResult.ERROR, f"vehicle link raised {type(exc).__name__}")
        raise

    if not reply.accepted:
        reason = reply.reason or NO_REASON_DETAIL
        await row.write(CommandResult.REJECTED, reason)
        raise HTTPException(status.HTTP_409_CONFLICT, reason)

    await row.write(CommandResult.ACCEPTED, reply.reason)
    return MissionReply(result=CommandResult.ACCEPTED, reason=reply.reason)


@mission_router.post("/load")
async def load_mission(
    body: LoadRequest, store: StoreDep, relay: RelayDep, link: OptionalLinkDep
) -> MissionReply:
    """Send a saved route to Path Following, exactly as stored."""
    requested_at = datetime.now(UTC)
    snapshot = relay.snapshot()
    row = _LogRow(store, requested_at, GateAction.LOAD, body.route_id)

    decision = check(snapshot.gate_state, GateAction.LOAD)
    if not decision.allowed:
        await row.write(CommandResult.REFUSED, decision.reason)
        raise HTTPException(status.HTTP_409_CONFLICT, decision.reason)

    route = await asyncio.to_thread(store.get, body.route_id)
    if route is None:
        reason = f"route {body.route_id} not found"
        await row.write(CommandResult.REFUSED, reason)
        raise HTTPException(status.HTTP_404_NOT_FOUND, reason)

    return await _forward(row, link, lambda vehicle: vehicle.load_route(route))


@mission_router.post("/command")
async def send_mission_command(
    body: CommandRequest, store: StoreDep, relay: RelayDep, link: OptionalLinkDep
) -> MissionReply:
    """Send start, pause, resume or cancel to Path Following."""
    requested_at = datetime.now(UTC)
    snapshot = relay.snapshot()
    command = body.command
    action = GateAction(command.value)
    # Start and resume carry the route the operator saw loaded, from the request, never the
    # one the status reports. Pause and cancel carry None: a route id must never block a stop.
    route_id = body.route_id if command in MOTION_COMMANDS else None
    row = _LogRow(store, requested_at, action, route_id)

    decision = check(snapshot.gate_state, action)
    if not decision.allowed:
        await row.write(CommandResult.REFUSED, decision.reason)
        raise HTTPException(status.HTTP_409_CONFLICT, decision.reason)

    # Only start and resume have a route id here. A loaded route can still be deleted when
    # the latest status doesn't name it (none yet, unreadable, or sent before the load). Path
    # Following would accept its id, but the map could no longer draw the path being driven.
    if route_id is not None and await asyncio.to_thread(store.get, route_id) is None:
        reason = f"route {route_id} is not saved; load a saved route"
        await row.write(CommandResult.REFUSED, reason)
        raise HTTPException(status.HTTP_409_CONFLICT, reason)

    return await _forward(row, link, lambda vehicle: vehicle.send_command(command, route_id))
