"""Fake vehicle link, for tests only. 

Each call to load_route / send_command is recorded, then takes the next scripted
behavior from one queue shared by both methods:

    fake.accept()
    fake.reject("not loaded")
    fake.never_answer()                                # waits until the caller cancels
    fake.answer_after(0.05, LinkReply(accepted=True))  # replies after a delay

Recording the call and taking its behavior both happen before the first await, so a
call cancelled by the caller's timeout is still recorded exactly once and uses up its
behavior. The fake spawns no tasks, so nothing is left running. A call with nothing
scripted raises FakeScriptError instead of accepting by default.

push_status / push_position hand dicts to the relay unchanged: the fake never
translates or repairs values. In tests, the test thread is the one writer per input.
"""

import asyncio
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from backend.models import Command, Route
from backend.status_relay import StatusRelay
from backend.vehicle_link import LinkReply


@dataclass(frozen=True, slots=True)
class LinkCall:
    """One call the fake received."""

    method: str            # "load_route" or "send_command"
    args: tuple[Any, ...]  # positional arguments, as received
    sent_at: float         # from the injected clock, when the call arrived


class FakeScriptError(AssertionError):
    """A call arrived with nothing scripted for it."""


@dataclass(frozen=True, slots=True)
class _Reply:
    reply: LinkReply


@dataclass(frozen=True, slots=True)
class _NeverAnswer:
    pass


@dataclass(frozen=True, slots=True)
class _Late:
    delay_s: float
    reply: LinkReply


class FakeLink:
    """A VehicleLink whose answers a test scripts in advance."""

    def __init__(self, relay: StatusRelay, clock: Callable[[], float] = time.time) -> None:
        self._relay = relay
        self._clock = clock
        self._script: deque[_Reply | _NeverAnswer | _Late] = deque()
        self._calls: list[LinkCall] = []

    # ---------------------------------------------------------------- script --

    def accept(self) -> None:
        self._script.append(_Reply(LinkReply(accepted=True)))

    def reject(self, reason: str) -> None:
        self._script.append(_Reply(LinkReply(accepted=False, reason=reason)))

    def never_answer(self) -> None:
        self._script.append(_NeverAnswer())

    def answer_after(self, delay_s: float, reply: LinkReply) -> None:
        self._script.append(_Late(delay_s, reply))

    @property
    def calls(self) -> tuple[LinkCall, ...]:
        """Every call received, in arrival order, including cancelled ones."""
        return tuple(self._calls)

    @property
    def pending(self) -> int:
        """Scripted behaviors not used yet."""
        return len(self._script)

    # ----------------------------------------------------------- VehicleLink --

    async def start(self) -> None:
        """Nothing to start."""

    async def stop(self) -> None:
        """Nothing to stop."""

    async def load_route(self, route: Route) -> LinkReply:
        return await self._call("load_route", (route,))

    async def send_command(self, command: Command, route_id: int | None) -> LinkReply:
        return await self._call("send_command", (command, route_id))

    # ----------------------------------------------------------------- relay --

    def push_status(self, raw: Mapping[str, Any]) -> None:
        self._relay.update_status(raw)

    def push_position(self, raw: Mapping[str, Any]) -> None:
        self._relay.update_position(raw)

    # -------------------------------------------------------------- internal --

    async def _call(self, method: str, args: tuple[Any, ...]) -> LinkReply:
        # Nothing before the first await can be interrupted by cancellation.
        self._calls.append(LinkCall(method, args, self._clock()))
        if not self._script:
            raise FakeScriptError(f"{method}{args!r} arrived with nothing scripted")
        behavior = self._script.popleft()

        match behavior:
            case _Reply(reply):
                return reply
            case _NeverAnswer():
                # A future nobody sets: waits until the caller cancels. Nothing to clean up.
                await asyncio.get_running_loop().create_future()
                raise AssertionError("unreachable: nothing sets this future")
            case _Late(delay_s, reply):
                await asyncio.sleep(delay_s)
                return reply
            case _:
                raise TypeError(f"unknown scripted behavior {behavior!r}")
