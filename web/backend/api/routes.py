"""Route endpoints under /api/routes.

Reads are open. Writes are on write_router, which carries require_operator_token at router
level.

Routes are immutable: there is no PUT. The frontend's "edit" saves a new route and deletes
the old one, so a route id always means one fixed set of waypoints, which command_log and
the route check rely on.
"""

from fastapi import APIRouter, Depends, HTTPException, status

from backend.auth import require_operator_token
from backend.deps import RelayDep, StoreDep
from backend.models import Route, RouteIn, RouteSummary

PREFIX = "/api/routes"

read_router = APIRouter(prefix=PREFIX, tags=["routes"])
write_router = APIRouter(
    prefix=PREFIX, tags=["routes"], dependencies=[Depends(require_operator_token)]
)


def _not_found(route_id: int) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"route {route_id} not found")


@read_router.get("")
def list_routes(store: StoreDep) -> list[RouteSummary]:
    """Every saved route, by id, without waypoints. Fetch one route for its map path."""
    return [
        RouteSummary(
            id=route.id,
            name=route.name,
            waypoint_count=len(route.waypoints),
            created_at=route.created_at,
            updated_at=route.updated_at,
        )
        for route in store.list_routes()
    ]


@read_router.get("/{route_id}")
def get_route(route_id: int, store: StoreDep) -> Route:
    route = store.get(route_id)
    if route is None:
        raise _not_found(route_id)
    return route


@write_router.post("", status_code=status.HTTP_201_CREATED)
def create_route(route: RouteIn, store: StoreDep) -> Route:
    return store.create(route)


@write_router.delete("/{route_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_route(route_id: int, store: StoreDep, relay: RelayDep) -> None:
    """Delete a saved route. 
    404 if route does not exist. 
    409 if the vehicle's latest status holds it.

    Known gap: a loaded route can still be deleted when the latest status doesn't name it
    (none yet, unreadable, or sent before the load). That removes the stored copy and the
    map path, never what the vehicle drives.
    """
    if store.get(route_id) is None:
        raise _not_found(route_id)
    reported = relay.snapshot().status
    if reported is not None and reported.route_id == route_id:
        raise HTTPException(status.HTTP_409_CONFLICT, f"route {route_id} is loaded on the vehicle")
    if not store.delete(route_id):  # deleted by another request since the check above
        raise _not_found(route_id)
