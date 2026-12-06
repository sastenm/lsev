"""Pydantic data models for the App Backend.

These types are the route validator: FastAPI checks every request body
against them and answers 422 when one does not match. They also define what
the backend can express at all. A route holds only a name and waypoints, and
a command is one of four values, so no request can carry a steering, throttle
or brake value.

Plain Pydantic only: this module must never import rclpy or FastAPI.
"""

from enum import Enum
from typing import Annotated, Any, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

MIN_WAYPOINTS = 2
MAX_WAYPOINTS = 500
MAX_NAME_LENGTH = 64

Latitude = Annotated[
    float, Field(ge=-90, le=90, allow_inf_nan=False, strict=True,
                 description="Decimal degrees, -90 to 90")
]
Longitude = Annotated[
    float, Field(ge=-180, le=180, allow_inf_nan=False, strict=True,
                 description="Decimal degrees, -180 to 180")
]


class _NoExtra(BaseModel):
    """Base for every model the backend accepts or sends. No extra fields permitted."""

    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ routes --


class Waypoint(_NoExtra):
    latitude: Latitude
    longitude: Longitude


class RouteIn(_NoExtra):
    """Body of POST /api/routes (front_back_req). Routes are immutable: there is no PUT."""

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1,
                          max_length=MAX_NAME_LENGTH),
        Field(description=f"1 to {MAX_NAME_LENGTH} characters after leading and trailing "
                          "spaces are removed; need not be unique"),
    ]
    waypoints: Annotated[
        list[Waypoint], Field(min_length=MIN_WAYPOINTS, max_length=MAX_WAYPOINTS,
                              description=f"{MIN_WAYPOINTS} to {MAX_WAYPOINTS} points, in driving order")
    ]


class Route(RouteIn):
    """A saved route as returned by the API (back_front_res)."""

    id: Annotated[int, Field(strict=True, description="Assigned by SQLite")]
    created_at: AwareDatetime
    updated_at: AwareDatetime


class RouteSummary(_NoExtra):
    """One entry of GET /api/routes: a saved route without its waypoints.

    The list stays small; the frontend fetches one Route for its map path.
    """

    id: Annotated[int, Field(strict=True, description="Assigned by SQLite")]
    name: str
    waypoint_count: Annotated[int, Field(strict=True, ge=MIN_WAYPOINTS, le=MAX_WAYPOINTS)]
    created_at: AwareDatetime
    updated_at: AwareDatetime


# ---------------------------------------------------------------- commands --


class Command(str, Enum):
    """The only commands the app can send."""

    START = "start"
    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"


RouteId = Annotated[int, Field(strict=True, ge=1, description="Id of a saved route")]

# Commands that make the vehicle move. They name the route the operator saw loaded,
# so Path Following can reject a start or resume for a different route.
MOTION_COMMANDS = frozenset({Command.START, Command.RESUME})
# Commands that stop the vehicle. A route id is never needed for them.
_STOP_VALUES = frozenset({Command.PAUSE.value, Command.CANCEL.value})


class LoadRequest(_NoExtra):
    """Body of POST /api/mission/load: the saved route to send to Path Following."""

    route_id: RouteId


class CommandRequest(_NoExtra):
    """Body of POST /api/mission/command.

    "load" is not accepted here: it has its own endpoint because it sends the stored
    route's waypoints, not just a command.

    route_id is required for start and resume. For pause and cancel any route_id is
    dropped before validation, whatever its value, so a bad one can never stop a stop
    from going out. Other unknown fields are still rejected.
    """

    command: Command
    route_id: RouteId | None = None

    @model_validator(mode="before")
    @classmethod
    def _ignore_route_id_on_stops(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("command") in _STOP_VALUES:
            # A copy: never change the caller's dict.
            return {key: value for key, value in data.items() if key != "route_id"}
        return data

    @model_validator(mode="after")
    def _route_id_for_motion(self) -> Self:
        if self.command in MOTION_COMMANDS and self.route_id is None:
            raise ValueError("route_id is required for start and resume")
        return self


class GateAction(str, Enum):
    """What the command gate decides on: the four commands plus load.

    Internal only, never parsed from a request body. Convert explicitly,
    e.g. GateAction(command.value).
    """

    LOAD = "load"
    START = "start"
    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"


class CommandResult(str, Enum):
    """Outcome of one command, as stored in command_log."""

    ACCEPTED = "accepted"        # Path Following accepted it
    REJECTED = "rejected"        # Path Following said no
    REFUSED = "refused"          # the command gate refused it (409); never sent
    NO_ANSWER = "no_answer"      # no answer within the timeout (504); outcome unknown
    UNAVAILABLE = "unavailable"  # no vehicle link (503); never sent
    ERROR = "error"              # the link raised something other than a timeout (500);
                                 # outcome unknown


class MissionReply(_NoExtra):
    """Body of a 200 from the mission endpoints. Every other answer is {"detail": reason}."""

    result: CommandResult  # always "accepted" on a 200
    reason: str = ""       # Path Following's text, passed through unchanged; "" if none


class CommandLogEntry(_NoExtra):
    """One command_log row as read back from the store. Every field is required, so a
    missing column fails validation."""

    model_config = ConfigDict(frozen=True)  # merged with _NoExtra's extra="forbid"

    id: Annotated[int, Field(strict=True)]
    time: AwareDatetime
    command: GateAction
    route_id: Annotated[int, Field(ge=1, strict=True)] | None
    result: CommandResult
    reason: str


# ------------------------------------------------------- vehicle reporting --


class MissionState(str, Enum):
    """States Path Following may report (path_back_status). No STALE: the status
    relay derives it from message age."""

    IDLE = "IDLE"
    READY = "READY"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    FAULT = "FAULT"


class GateState(str, Enum):
    """State the command gate decides on: a reported MissionState, or STALE
    when status or position is 2.0 s old or more. Internal only.
    """

    IDLE = "IDLE"
    READY = "READY"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    FAULT = "FAULT"
    STALE = "STALE"


class FixQuality(str, Enum):
    """GNSS fix quality reported by Path Following.

    Must match lsev_interfaces."""

    NO_FIX = "NO_FIX"        # no position
    GNSS = "GNSS"            # plain GNSS
    RTK_FLOAT = "RTK_FLOAT"  # RTK corrections, ambiguities not fixed
    RTK_FIXED = "RTK_FIXED"  # RTK fixed


class VehicleStatus(_NoExtra):
    """Newest path_back_status, as relayed to the browser."""

    model_config = ConfigDict(frozen=True)  # merged with _NoExtra's extra="forbid"

    state: MissionState
    route_id: Annotated[int, Field(ge=1, strict=True)] | None = None
    waypoint_index: Annotated[int, Field(ge=0, strict=True)] | None = None
    fault_text: str = ""


class VehiclePosition(_NoExtra):
    """Newest path_back_position, as relayed to the browser."""

    model_config = ConfigDict(frozen=True)  # merged with _NoExtra's extra="forbid"

    latitude: Latitude
    longitude: Longitude
    heading_deg: Annotated[
        float, Field(ge=0, le=360, allow_inf_nan=False, strict=True,
                     description="Degrees clockwise from true north")
    ]
    speed_mps: Annotated[
        float, Field(allow_inf_nan=False, strict=True,
                     description="Ground speed in m/s")
    ]
    fix_quality: FixQuality