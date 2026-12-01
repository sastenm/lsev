"""Route endpoints through the real app: lifespan, SQLite in db_dir, both routers, the
operator token, the app-wide body limit and the 422 handler.

Routes are immutable: there is no PUT. An edit saves a new route and
deletes the old one.
"""

import json
import re
from datetime import datetime, timedelta

import pytest
from fastapi.routing import iter_route_contexts

from backend.auth import MISSING_TOKEN_DETAIL
from backend.main import app

BODY_LIMIT = 64 * 1024  # hard-coded on purpose; the largest valid route is ~25 KB (38 KB pretty-printed)
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
JSON = {"Content-Type": "application/json"}

ROUTE = {
    "name": "Test loop",
    "waypoints": [  # 7 decimal places: the API must return them unchanged
        {"latitude": 44.5672345, "longitude": -123.2789012},
        {"latitude": 44.5675678, "longitude": -123.2781234},
    ],
}
SECOND_WAYPOINT = ROUTE["waypoints"][1]


def _write_routes() -> list[tuple[str, str]]:
    """(method, path) for every write route in the app.
    """
    return sorted(
        (method, ctx.path)
        for ctx in iter_route_contexts(app.routes)
        if ctx.path is not None
        for method in (ctx.methods or ())
        if method in WRITE_METHODS
    )


WRITE_ROUTES = _write_routes()


def _create(client, auth, route=ROUTE) -> dict:
    response = client.post("/api/routes", json=route, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


def _stored_ids() -> list[int]:
    return [r.id for r in app.state.store.list_routes()]


def _padded(route: dict, size: int) -> bytes:
    """`route` as JSON, padded with trailing spaces (still valid JSON) to exactly `size` bytes."""
    raw = json.dumps(route).encode()
    assert len(raw) <= size
    return raw + b" " * (size - len(raw))


# ------------------------------------------------------- create, get, list --


def test_post_saves_route_with_id_and_utc_timestamps(client, auth):
    body = _create(client, auth)
    assert body["name"] == ROUTE["name"]
    assert body["waypoints"] == ROUTE["waypoints"]
    assert isinstance(body["id"], int) and body["id"] >= 1
    assert datetime.fromisoformat(body["created_at"]).utcoffset() == timedelta(0)
    assert body["updated_at"] == body["created_at"]  # immutable: never updated
    assert _stored_ids() == [body["id"]]


def test_get_returns_the_saved_route(client, auth):
    saved = _create(client, auth)
    response = client.get(f"/api/routes/{saved['id']}")
    assert response.status_code == 200
    assert response.json() == saved


def test_list_returns_summaries_in_id_order(client, auth):
    assert client.get("/api/routes").json() == []
    first = _create(client, auth)
    second = _create(client, auth, {"name": "Second", "waypoints": ROUTE["waypoints"] * 2})
    response = client.get("/api/routes")
    assert response.status_code == 200
    # Exact dicts: a summary has a waypoint count and no waypoints.
    assert response.json() == [
        {"id": r["id"], "name": r["name"], "waypoint_count": n,
         "created_at": r["created_at"], "updated_at": r["updated_at"]}
        for r, n in ((first, 2), (second, 4))
    ]


# ---------------------------------------------------------------- 422 --


@pytest.mark.parametrize(
    ("body", "loc", "error_type"),
    [
        ({**ROUTE, "waypoints": ROUTE["waypoints"][:1]}, ["body", "waypoints"], "too_short"),
        ({**ROUTE, "waypoints": [{"latitude": 91, "longitude": 0}, SECOND_WAYPOINT]},
         ["body", "waypoints", 0, "latitude"], "less_than_equal"),
        ({**ROUTE, "steer_left": 5}, ["body", "steer_left"], "extra_forbidden"),
        ({**ROUTE, "id": 7}, ["body", "id"], "extra_forbidden"),
    ],
    ids=["one-waypoint", "latitude-91", "steer_left", "id-in-body"],
)
def test_invalid_route_gives_422_with_reasons(client, auth, body, loc, error_type):
    response = client.post("/api/routes", json=body, headers=auth)
    assert response.status_code == 422
    errors = response.json()["detail"]
    assert {"loc": loc, "type": error_type} in [{"loc": e["loc"], "type": e["type"]} for e in errors]
    for e in errors:  # whitelist: type, loc and a reason; never the rejected input
        assert set(e) == {"type", "loc", "msg"} and e["msg"]
    assert _stored_ids() == []


def test_nan_coordinate_gives_422_not_500(client, auth):
    body = {**ROUTE, "waypoints": [{"latitude": float("nan"), "longitude": 0.0}, SECOND_WAYPOINT]}
    # json.dumps writes NaN, which the request's JSON parser accepts. The default handler then
    # echoed it back and failed to serialize: 500.
    response = client.post("/api/routes", content=json.dumps(body), headers={**auth, **JSON})
    assert response.status_code == 422
    errors = response.json()["detail"]
    assert {"loc": ["body", "waypoints", 0, "latitude"], "type": "finite_number"} in [
        {"loc": e["loc"], "type": e["type"]} for e in errors
    ]
    assert "NaN" not in response.text


# --------------------------------------------------------- body size limit --


def test_body_exactly_at_limit_is_accepted(client, auth):
    response = client.post("/api/routes", content=_padded(ROUTE, BODY_LIMIT),
                           headers={**auth, **JSON})
    assert response.status_code == 201


# ------------------------------------------------------- 404 and delete --


def test_get_missing_route_gives_404_with_reason(client):
    response = client.get("/api/routes/999")
    assert response.status_code == 404
    assert response.json() == {"detail": "route 999 not found"}


def test_delete_missing_route_gives_404_with_reason(client, auth):
    response = client.delete("/api/routes/999", headers=auth)
    assert response.status_code == 404
    assert response.json() == {"detail": "route 999 not found"}


def test_delete_gives_204_then_get_gives_404(client, auth):
    rid = _create(client, auth)["id"]
    assert app.state.relay.snapshot().status is None  # no status yet: delete is allowed
    response = client.delete(f"/api/routes/{rid}", headers=auth)
    assert response.status_code == 204
    assert response.content == b""
    assert client.get(f"/api/routes/{rid}").status_code == 404
    assert _stored_ids() == []


def test_routes_are_immutable_put_is_405(client, auth):
    saved = _create(client, auth)
    response = client.put(f"/api/routes/{saved['id']}", json=ROUTE, headers=auth)
    assert response.status_code == 405
    assert client.get(f"/api/routes/{saved['id']}").json() == saved


# ------------------------------------------------- 409: route on the vehicle --


def test_delete_route_the_vehicle_reports_gives_409(client, auth):
    rid = _create(client, auth)["id"]
    app.state.relay.update_status({"state": "RUNNING", "route_id": rid})
    response = client.delete(f"/api/routes/{rid}", headers=auth)
    assert response.status_code == 409
    assert response.json() == {"detail": f"route {rid} is loaded on the vehicle"}
    assert _stored_ids() == [rid]


def test_delete_still_blocked_when_status_is_stale(client, auth, relay, clock):
    app.state.relay = relay  # fake clock, so the status can age without sleeping
    rid = _create(client, auth)["id"]
    relay.update_status({"state": "PAUSED", "route_id": rid})
    clock.now = 10.0
    assert relay.snapshot().status_stale  # precondition
    response = client.delete(f"/api/routes/{rid}", headers=auth)
    assert response.status_code == 409
    assert _stored_ids() == [rid]


def test_delete_other_route_is_allowed(client, auth):
    loaded = _create(client, auth)["id"]
    other = _create(client, auth)["id"]
    app.state.relay.update_status({"state": "READY", "route_id": loaded})
    assert client.delete(f"/api/routes/{other}", headers=auth).status_code == 204
    assert _stored_ids() == [loaded]


def test_delete_allowed_when_status_names_no_route(client, auth):
    rid = _create(client, auth)["id"]
    app.state.relay.update_status({"state": "IDLE"})
    assert client.delete(f"/api/routes/{rid}", headers=auth).status_code == 204


def test_missing_route_gives_404_even_if_vehicle_reports_it(client, auth):
    app.state.relay.update_status({"state": "RUNNING", "route_id": 999})
    response = client.delete("/api/routes/999", headers=auth)
    assert response.status_code == 404


# ------------------------------------------------------------ token policy --


@pytest.mark.parametrize(("method", "path"), WRITE_ROUTES,
                         ids=[f"{m} {p}" for m, p in WRITE_ROUTES])
def test_write_route_without_token_gives_401_and_does_not_run(client, auth, method, path):
    rid = _create(client, auth)["id"]
    url = re.sub(r"\{[^}]+\}", str(rid), path)
    before = _stored_ids()
    # ROUTE for every write route: a valid body for a POST that saves, and well-formed JSON for
    # the rest, so an unprotected endpoint would run (and change the store) instead of stopping
    # at 422.
    response = client.request(method, url, json=ROUTE)
    assert response.status_code == 401
    assert response.json() == {"detail": MISSING_TOKEN_DETAIL}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert _stored_ids() == before
    assert app.state.store.recent_commands() == []


def test_policy_walk_finds_route_writes():
    # Guards the walk: if it found nothing, the parametrized test above would quietly run zero cases.
    assert {("POST", "/api/routes"), ("DELETE", "/api/routes/{route_id}")} <= set(WRITE_ROUTES)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (json.dumps({**ROUTE, "waypoints": ROUTE["waypoints"][:1]}).encode(), 401),
        (b'{"name": ', 422),
        (_padded(ROUTE, BODY_LIMIT + 1), 413),
    ],
    ids=["invalid-body-401", "malformed-json-422", "oversized-413"],
)
def test_check_order_without_token(client, content, expected):
    # Size and JSON syntax are checked before the token; field validation comes after it.
    response = client.post("/api/routes", content=content, headers=JSON)
    assert response.status_code == expected
    if expected == 413:
        assert "Content Too Large" in response.text
    assert _stored_ids() == []
