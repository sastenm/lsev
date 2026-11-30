"""Interface between the backend and Path Following.

The mission endpoints talk to Path Following only through VehicleLink. The
real ROS 2 link (ros_link.py) and the test fake (fake_link.py) both implement it.
"""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from backend.models import Command, Route

SERVICE_TIMEOUT_S = 1.0
"""How long the caller waits for Path Following's answer. The caller enforces it with
one asyncio.timeout per call. A timeout means "outcome unknown", not "failed"."""


@dataclass(frozen=True, slots=True)
class LinkReply:
    """Path Following's answer to one call."""

    accepted: bool
    reason: str = ""  # Path Following's text, passed through unchanged; "" if none


@runtime_checkable
class VehicleLink(Protocol):
    """How the backend sends routes and commands to Path Following.

    Every implementation follows these rules:
    - One attempt per call, never retried.
    - Methods take no timeout. The caller wraps each call in
      asyncio.timeout(SERVICE_TIMEOUT_S), so every method must be safe to cancel at
      any await: no retry and nothing left pending (the ROS link drops its pending
      request, and a reply that arrives later is discarded).
    - The link stamps each call with its send time right before sending, from its
      own clock. 

    route_id on send_command:
    - START / RESUME: the route the operator saw loaded. Path Following rejects a
      mismatch.
    - PAUSE / CANCEL: the caller passes None. A route id must never be a reason to
      refuse a stop.
    """

    async def start(self) -> None:
        """Prepare the link; called from the app's lifespan before the first call."""
        ...   # Not implemented yet

    async def stop(self) -> None:
        """Shut the link down; called from the app's lifespan at shutdown."""
        ...   # Not implemented yet

    async def load_route(self, route: Route) -> LinkReply:
        """Send a route to Path Following."""
        ...   # Not implemented yet

    async def send_command(self, command: Command, route_id: int | None) -> LinkReply:
        """Send start, pause, resume or cancel."""
        ...   # Not implemented yet
