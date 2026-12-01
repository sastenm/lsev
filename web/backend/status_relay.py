"""Status relay: newest status and position, and staleness.

Keeps the newest VehicleStatus and VehiclePosition from Path Following, each
with its own arrival time, and works out the GateState the command gate decides
on. This is the only place a MissionState becomes a GateState.

Notes:
- Arrival times and "now" come from one injected monotonic clock, never wall
  time: the Jetson runs offline and its clock can jump.
- An input is stale when nothing has arrived yet or its age is >= 2.0 s.
  Status and position are tracked separately; either one stale means STALE.
- A status that fails to parse is stored as a fresh FAULT with a "backend:"
  fault_text, so the operator sees FAULT and start/resume are blocked.
- A position that fails to parse keeps the last good position for display but
  marks position stale at once; the next good position clears it.

Threads: each input has exactly one writer thread (the ROS thread in
ros_link.py); everyone else only reads, through snapshot(), which may be called
from the event loop or a threadpool thread (plain def endpoints). Each input is held
in one frozen entry object and replaced with a single attribute assignment, so
readers see either the old entry or the new one.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from backend.models import GateState, MissionState, VehiclePosition, VehicleStatus

log = logging.getLogger(__name__)

STALE_AFTER_S = 2.0
"""An input this many seconds old or more is stale."""

MAX_SHOWN_VALUE = 64
"""A bad state value is cut to this many characters in fault_text (logged in full)."""


@dataclass(frozen=True, slots=True)
class _StatusEntry:
    """The newest status as stored. Replaced whole, never changed."""

    status: VehicleStatus | None  # None until the first message
    arrived_at: float | None
    bad: bool  # the newest message failed to parse (status is the backend's FAULT)


@dataclass(frozen=True, slots=True)
class _PositionEntry:
    """The newest position as stored. Replaced whole, never changed."""

    position: VehiclePosition | None  # last good position; None until the first good one
    arrived_at: float | None  # arrival of that last good position
    bad: bool  # the newest message failed to parse


@dataclass(frozen=True, slots=True)
class RelaySnapshot:
    """Everything the gate and telemetry read, from one clock reading."""

    status: VehicleStatus | None
    position: VehiclePosition | None
    status_age_s: float | None  # None when nothing has been received
    position_age_s: float | None  # age of the last good position
    status_stale: bool
    position_stale: bool  # also True while the newest position is bad
    gate_state: GateState


def _age(arrived_at: float | None, now: float) -> float | None:
    # Clamped at 0 for display only: a negative age is below 2.0 s either way.
    return None if arrived_at is None else max(0.0, now - arrived_at)


def _fault_text(error: ValidationError) -> str:
    errors = error.errors()
    # An unknown state gets its own wording, even if other fields are bad too.
    for err in errors:
        if err["loc"] == ("state",) and err["type"] == "enum":
            shown = repr(err["input"])[:MAX_SHOWN_VALUE]
            return f"backend: unknown state {shown} from Path Following"
    first = errors[0]
    where = ".".join(str(part) for part in first["loc"])
    detail = f"{where}: {first['msg']}" if where else first["msg"]
    return f"backend: invalid status from Path Following ({detail})"


class StatusRelay:
    """Newest status and position from Path Following, and their staleness."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._status = _StatusEntry(status=None, arrived_at=None, bad=False)
        self._position = _PositionEntry(position=None, arrived_at=None, bad=False)

    def update_status(self, raw: Mapping[str, Any]) -> None:
        """Store a status message (a dict keyed by VehicleStatus field names).

        Anything that fails to parse, including a non-dict, is stored as FAULT.
        Called only from the ROS thread.
        """
        now = self._clock()
        prev = self._status
        try:
            status = VehicleStatus.model_validate(raw)
            bad = False
        except ValidationError as e:
            status = VehicleStatus(state=MissionState.FAULT, fault_text=_fault_text(e))
            bad = True

        if bad and not prev.bad:
            log.warning("status from Path Following is bad, treating as FAULT: %s; message: %r",
                        status.fault_text, raw)
        elif prev.bad and not bad:
            log.info("status from Path Following is valid again: %s", status.state.value)

        self._status = _StatusEntry(status=status, arrived_at=now, bad=bad)

    def update_position(self, raw: Mapping[str, Any]) -> None:
        """Store a position message (a dict keyed by VehiclePosition field names).

        A message that fails to parse, including a non-dict, keeps the last good
        position and its arrival time but marks position bad, so it is stale at
        once. Called only from the ROS thread.
        """
        now = self._clock()
        prev = self._position
        try:
            position = VehiclePosition.model_validate(raw)
        except ValidationError as e:
            if not prev.bad:
                first = e.errors()[0]
                where = ".".join(str(part) for part in first["loc"])
                log.warning("position from Path Following is bad, treating as stale: "
                            "%s: %s; message: %r", where, first["msg"], raw)
            self._position = _PositionEntry(position=prev.position,
                                            arrived_at=prev.arrived_at, bad=True)
            return

        if prev.bad:
            log.info("position from Path Following is valid again")
        self._position = _PositionEntry(position=position, arrived_at=now, bad=False)

    def snapshot(self) -> RelaySnapshot:
        """Status, position, ages, stale flags and GateState, all as of now."""
        # Copy both entries first, then read the clock, so no arrival time can
        # be newer than "now". Each attribute is read exactly once.
        status_entry = self._status
        position_entry = self._position
        now = self._clock()

        status_age = _age(status_entry.arrived_at, now)
        position_age = _age(position_entry.arrived_at, now)
        status_stale = status_age is None or status_age >= STALE_AFTER_S
        position_stale = (position_age is None or position_entry.bad
                          or position_age >= STALE_AFTER_S)

        status = status_entry.status
        if status is None or status_stale or position_stale:
            gate_state = GateState.STALE
        else:
            gate_state = GateState(status.state.value)

        return RelaySnapshot(
            status=status,
            position=position_entry.position,
            status_age_s=status_age,
            position_age_s=position_age,
            status_stale=status_stale,
            position_stale=position_stale,
            gate_state=gate_state,
        )
