"""SQLite store for saved routes and the command log (AB-05).

Plain Python: standard library and backend.models only. Never import FastAPI or rclpy here.

Every method opens its own short-lived connection, so the store holds no connection and
can be called from any thread. sqlite3 blocks: call the store from plain `def` endpoints
(FastAPI runs them in its threadpool) or through asyncio.to_thread, never directly in
async code.

Every row read back goes through the Pydantic models, so a bad row (a hand edit or a bug)
raises instead of being returned, and so never reaches Path Following.
"""

import json
import sqlite3
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from backend.models import CommandLogEntry, CommandResult, GateAction, Route, RouteIn

BUSY_TIMEOUT_S = 5.0  # how long a write waits for another connection's lock

_CREATE_ROUTES = """
CREATE TABLE IF NOT EXISTS routes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    waypoints  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)"""

# AUTOINCREMENT: ids are never reused, so "route 3" in the log or in a START always means
# the same route. route_id is not a foreign key: the log keeps its history after a route
# is deleted.
_CREATE_COMMAND_LOG = """
CREATE TABLE IF NOT EXISTS command_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    time     TEXT NOT NULL,
    command  TEXT NOT NULL,
    route_id INTEGER,
    result   TEXT NOT NULL,
    reason   TEXT NOT NULL DEFAULT ''
)"""

_ROUTE_COLUMNS = "id, name, waypoints, created_at, updated_at"
_LOG_COLUMNS = "id, time, command, route_id, result, reason"


class StoreError(RuntimeError):
    """The database file cannot be used. The message names the file."""


class RouteStore:
    """Routes and command log in one SQLite file. Only init() and the methods open it."""

    def __init__(self, db_path: Path,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._db_path = Path(db_path)
        self._now = now

    def init(self) -> None:
        """Create the tables if missing. Called once from the lifespan.

        Each statement commits on its own, so an init() that stops halfway is completed
        by the next one. Raises StoreError if the file cannot be opened.
        """
        try:
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode=WAL")  # stored in the file
                conn.execute(_CREATE_ROUTES)
                conn.execute(_CREATE_COMMAND_LOG)
        except sqlite3.Error as e:
            raise StoreError(f"cannot open database {self._db_path}: {e}") from e

    # ---------------------------------------------------------------- routes --

    def create(self, route: RouteIn) -> Route:
        stamp = _utc_text(self._now(), "now()")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO routes (name, waypoints, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (route.name, _waypoints_text(route), stamp, stamp),
            )
            # Read back in the same transaction: if it fails validation, the insert is
            # rolled back.
            row = conn.execute(f"SELECT {_ROUTE_COLUMNS} FROM routes WHERE id = ?",
                               (cur.lastrowid,)).fetchone()
            return _route_from_row(row)

    def get(self, route_id: int) -> Route | None:
        with self._connect() as conn:
            return _read_route(conn, route_id)

    def list_routes(self) -> list[Route]:
        with self._connect() as conn:
            rows = conn.execute(f"SELECT {_ROUTE_COLUMNS} FROM routes ORDER BY id").fetchall()
        return [_route_from_row(row) for row in rows]

    def replace(self, route_id: int, route: RouteIn) -> Route | None:
        """New name and waypoints; keeps id and created_at, sets updated_at. None if missing."""
        stamp = _utc_text(self._now(), "now()")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE routes SET name = ?, waypoints = ?, updated_at = ? WHERE id = ?",
                (route.name, _waypoints_text(route), stamp, route_id),
            )
            if cur.rowcount == 0:
                return None
            return _read_route(conn, route_id)

    def delete(self, route_id: int) -> bool:
        """True if a route was deleted, False if there was none with this id."""
        with self._connect() as conn:
            return conn.execute("DELETE FROM routes WHERE id = ?", (route_id,)).rowcount > 0

    # ----------------------------------------------------------- command log --

    def log_command(self, time: datetime, command: GateAction, route_id: int | None,
                    result: CommandResult, reason: str = "") -> int:
        """Add one command_log row and return its id. `time` is the endpoint's requested_at."""
        stamp = _utc_text(time, "time")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO command_log (time, command, route_id, result, reason) "
                "VALUES (?, ?, ?, ?, ?)",
                (stamp, command.value, route_id, result.value, reason),
            )
            row_id = cur.lastrowid
            if row_id is None:  # can't happen after a successful INSERT; keeps the type honest
                raise StoreError("command_log INSERT gave no row id")
            return row_id

    def recent_commands(self, limit: int = 50) -> list[CommandLogEntry]:
        """Up to `limit` rows, newest first (by id, not by time)."""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_LOG_COLUMNS} FROM command_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_entry_from_row(row) for row in rows]

    # --------------------------------------------------------------- helpers --

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        """One connection per operation: commit on success, roll back on error, always close.

        `with conn:` alone would not close it, hence closing().
        """
        with closing(sqlite3.connect(self._db_path, timeout=BUSY_TIMEOUT_S)) as conn:
            with conn:
                yield conn


def _utc_text(dt: datetime, what: str) -> str:
    """ISO 8601 text in UTC with the offset. A naive datetime raises ValueError."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware, got naive {dt.isoformat()}")
    return dt.astimezone(UTC).isoformat()


def _waypoints_text(route: RouteIn) -> str:
    # json writes each float as the shortest text that reads back as the same float.
    return json.dumps([w.model_dump() for w in route.waypoints], allow_nan=False)


def _read_route(conn: sqlite3.Connection, route_id: int) -> Route | None:
    row = conn.execute(f"SELECT {_ROUTE_COLUMNS} FROM routes WHERE id = ?",
                       (route_id,)).fetchone()
    return None if row is None else _route_from_row(row)


def _route_from_row(row: tuple) -> Route:
    """Raises json.JSONDecodeError or pydantic.ValidationError for a bad row."""
    id_, name, waypoints, created_at, updated_at = row
    return Route.model_validate({
        "id": id_,
        "name": name,
        "waypoints": json.loads(waypoints),
        "created_at": datetime.fromisoformat(created_at),
        "updated_at": datetime.fromisoformat(updated_at),
    })


def _entry_from_row(row: tuple) -> CommandLogEntry:
    """Raises pydantic.ValidationError for a bad row."""
    id_, time, command, route_id, result, reason = row
    return CommandLogEntry.model_validate({
        "id": id_,
        "time": datetime.fromisoformat(time),
        "command": command,
        "route_id": route_id,
        "result": result,
        "reason": reason,
    })
