"""RouteStore: SQLite routes and command log.

Every test uses a fresh database file in db_dir (tests/conftest.py: in RAM when
/dev/shm exists, else under tmp_path). Route timestamps come from FakeNow,
so they are exact. Hand edits go straight to the file with sqlite3, behind the
store's back.
"""

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.models import (
    CommandLogEntry,
    CommandResult,
    GateAction,
    RouteIn,
    Waypoint,
)
from backend.store import RouteStore, StoreError

T0 = datetime(2026, 11, 30, 18, 0, 0, 123456, tzinfo=UTC)  
NAIVE = datetime(2026, 11, 30, 18, 0, 0)


class FakeNow:
    """Stands in for datetime.now(UTC). Time moves only when a test sets `now`."""

    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def now() -> FakeNow:
    return FakeNow()


@pytest.fixture
def db_path(db_dir) -> Path:
    return db_dir / "lsev.db"


@pytest.fixture
def store(db_path, now) -> RouteStore:
    s = RouteStore(db_path, now=now)
    s.init()
    return s


def make_route(name: str = "Test loop",
               points=((44.5638123, -123.2794567), (44.5641000, -123.2801000))) -> RouteIn:
    return RouteIn(name=name, waypoints=[Waypoint(latitude=lat, longitude=lon) for lat, lon in points])


def run_sql(db_path: Path, sql: str, params=()) -> list[tuple]:
    """Run one statement on the file directly, like a hand edit, and commit."""
    with closing(sqlite3.connect(db_path)) as conn, conn:
        return conn.execute(sql, params).fetchall()


def assert_utc(dt: datetime) -> None:
    assert dt.tzinfo is not None and dt.utcoffset() == timedelta(0)


# -------------------------------------------------------------- round trip --


def test_saved_route_reads_back_equal(store):
    route = make_route()
    created = store.create(route)
    assert created.id >= 1
    assert (created.name, created.waypoints) == (route.name, route.waypoints)
    assert store.get(created.id) == created


def test_coordinates_extremes_and_order_unchanged(store):
    # Not sorted by anything, so a store that reorders points fails.
    points = [
        (44.5638123, -123.2794567),
        (90.0, 180.0),
        (-90.0, -180.0),
        (0.0000001, -0.0000001),
        (-33.8688197, 151.2092955),
        (44.5638124, -123.2794566),
    ]
    created = store.create(make_route(points=points))
    got = store.get(created.id)
    assert [(w.latitude, w.longitude) for w in got.waypoints] == points


# ------------------------------------------------------ timestamps, replace --


def test_create_sets_both_timestamps_from_now_as_aware_utc(store):
    created = store.create(make_route())
    got = store.get(created.id)
    for dt in (created.created_at, created.updated_at, got.created_at, got.updated_at):
        assert dt == T0
        assert_utc(dt)


def test_replace_keeps_id_and_created_at_and_sets_updated_at(store, now):
    created = store.create(make_route())
    now.now = T0 + timedelta(minutes=5)
    new = make_route(name="Library run", points=((44.5650, -123.2760), (44.5660, -123.2770),
                                                 (44.5670, -123.2780)))
    replaced = store.replace(created.id, new)
    assert replaced.id == created.id
    assert replaced.created_at == T0
    assert replaced.updated_at == now.now
    assert_utc(replaced.updated_at)
    assert (replaced.name, replaced.waypoints) == (new.name, new.waypoints)
    assert store.get(created.id) == replaced
    assert store.list_routes() == [replaced]


def test_replace_changes_only_that_route(store):
    first = store.create(make_route(name="first"))
    second = store.create(make_route(name="second"))
    store.replace(first.id, make_route(name="changed"))
    assert store.get(second.id) == second


# ------------------------------------------------- missing id, delete, list --


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda s, i: s.get(i), None),
        (lambda s, i: s.replace(i, make_route(name="ghost")), None),
        (lambda s, i: s.delete(i), False),
    ],
    ids=["get", "replace", "delete"],
)
def test_missing_id(store, call, expected):
    existing = store.create(make_route())
    assert call(store, existing.id + 1) is expected
    assert store.list_routes() == [existing]  # replace did not insert, delete removed nothing


def test_delete_removes_only_that_route(store):
    first = store.create(make_route(name="first"))
    second = store.create(make_route(name="second"))
    assert store.delete(first.id) is True
    assert store.get(first.id) is None
    assert store.list_routes() == [second]


def test_list_routes_in_id_order(store, now):
    assert store.list_routes() == []
    # Names and updated_at both run in a different order from ids.
    c = store.create(make_route(name="C"))
    a = store.create(make_route(name="A"))
    b = store.create(make_route(name="B"))
    now.now = T0 + timedelta(minutes=1)
    c = store.replace(c.id, make_route(name="C2"))
    assert [r.id for r in store.list_routes()] == [c.id, a.id, b.id]


def test_ids_not_reused_after_deleting_highest(store):
    store.create(make_route(name="a"))
    b = store.create(make_route(name="b"))
    store.delete(b.id)
    assert store.create(make_route(name="c")).id > b.id


# ----------------------------------------------------- file, init, schema --


def test_data_survives_new_store_on_same_file(store, db_path, now):
    created = store.create(make_route())
    log_id = store.log_command(T0, GateAction.LOAD, created.id, CommandResult.ACCEPTED)
    again = RouteStore(db_path, now=now)
    again.init()
    assert again.get(created.id) == created
    assert [e.id for e in again.recent_commands(10)] == [log_id]


def test_init_refuses_unopenable_path_with_path_in_message(tmp_path):
    path = tmp_path / "no_such_folder" / "lsev.db"
    with pytest.raises(StoreError, match=re.escape(str(path))):
        RouteStore(path).init()
    assert not path.parent.exists()  # init does not create folders


@pytest.mark.usefixtures("store")
def test_init_sets_wal_journal_mode(db_path):
    assert run_sql(db_path, "PRAGMA journal_mode") == [("wal",)]


@pytest.mark.usefixtures("store")
def test_table_columns_are_exactly_these(db_path):
    # No speed cap (Decisions Log #23), nothing that could hold the token (#25).
    def columns(table: str) -> list[str]:
        return [row[1] for row in run_sql(db_path, f"PRAGMA table_info({table})")]

    assert columns("routes") == ["id", "name", "waypoints", "created_at", "updated_at"]
    assert columns("command_log") == ["id", "time", "command", "route_id", "result", "reason"]


# ------------------------------------------------------------- command log --


def test_command_log_fields_read_back(store):
    t1 = T0 + timedelta(seconds=1)
    load_id = store.log_command(T0, GateAction.LOAD, 3, CommandResult.ACCEPTED)
    pause_id = store.log_command(t1, GateAction.PAUSE, None, CommandResult.NO_ANSWER,
                                 "no answer, check the vehicle status")
    pause, load = store.recent_commands(10)
    assert load == CommandLogEntry(id=load_id, time=T0, command=GateAction.LOAD, route_id=3,
                                   result=CommandResult.ACCEPTED, reason="")
    assert pause == CommandLogEntry(id=pause_id, time=t1, command=GateAction.PAUSE, route_id=None,
                                    result=CommandResult.NO_ANSWER,
                                    reason="no answer, check the vehicle status")
    for entry in (load, pause):
        assert_utc(entry.time)
        assert type(entry.command) is GateAction and type(entry.result) is CommandResult


def test_recent_commands_newest_first_by_id_not_time(store):
    # The second request was made earlier but logged later (a slow call).
    a = store.log_command(T0, GateAction.LOAD, 1, CommandResult.ACCEPTED)
    b = store.log_command(T0 - timedelta(seconds=1), GateAction.START, 1, CommandResult.REFUSED,
                          "start not allowed in STALE")
    c = store.log_command(T0 + timedelta(seconds=1), GateAction.CANCEL, None,
                          CommandResult.UNAVAILABLE, "vehicle link not available")
    assert [e.id for e in store.recent_commands(10)] == [c, b, a]


def test_recent_commands_limit_keeps_newest(store):
    ids = [store.log_command(T0, GateAction.PAUSE, None, CommandResult.REJECTED, "busy")
           for _ in range(5)]
    assert [e.id for e in store.recent_commands(2)] == [ids[4], ids[3]]


def test_command_log_keeps_route_id_after_route_delete(store):
    route = store.create(make_route())
    store.log_command(T0, GateAction.LOAD, route.id, CommandResult.ACCEPTED)
    store.log_command(T0, GateAction.LOAD, route.id + 100, CommandResult.REJECTED, "unknown route")
    store.delete(route.id)
    assert [e.route_id for e in store.recent_commands(10)] == [route.id + 100, route.id]


# -------------------------------------------------------------- naive time --


def test_log_command_rejects_naive_time(store):
    with pytest.raises(ValueError, match="time must be timezone-aware"):
        store.log_command(NAIVE, GateAction.PAUSE, None, CommandResult.ACCEPTED)
    assert store.recent_commands(10) == []


def test_create_rejects_naive_now(store, now):
    now.now = NAIVE
    with pytest.raises(ValueError, match=r"now\(\) must be timezone-aware"):
        store.create(make_route())
    assert store.list_routes() == []


# ------------------------------------------------------ hand-edited rows --

TWO_POINTS = [{"latitude": 44.5, "longitude": -123.2}, {"latitude": 44.6, "longitude": -123.3}]


@pytest.mark.parametrize(
    ("column", "value", "error"),
    [
        ("waypoints", json.dumps([{"latitude": 91.0, "longitude": -123.2}, TWO_POINTS[1]]),
         ValidationError),
        ("waypoints", '[{"latitude": 44.5', json.JSONDecodeError),
        ("created_at", NAIVE.isoformat(), ValidationError),
    ],
    ids=["latitude-91", "broken-json", "naive-created-at"],
)
def test_bad_route_row_raises_on_get(store, db_path, column, value, error):
    created = store.create(make_route())
    run_sql(db_path, f"UPDATE routes SET {column} = ? WHERE id = ?", (value, created.id))
    with pytest.raises(error):
        store.get(created.id)


def test_bad_route_row_raises_on_list(store, db_path):
    store.create(make_route(name="good"))
    bad = store.create(make_route(name="bad"))
    value = json.dumps([{"latitude": 91.0, "longitude": -123.2}, TWO_POINTS[1]])
    run_sql(db_path, "UPDATE routes SET waypoints = ? WHERE id = ?", (value, bad.id))
    with pytest.raises(ValidationError):
        store.list_routes()


def test_bad_command_log_row_raises(store, db_path):
    log_id = store.log_command(T0, GateAction.PAUSE, None, CommandResult.ACCEPTED)
    run_sql(db_path, "UPDATE command_log SET command = 'steer_left' WHERE id = ?", (log_id,))
    with pytest.raises(ValidationError):
        store.recent_commands(10)
