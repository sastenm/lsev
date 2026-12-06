"""FastAPI dependencies for objects the app keeps on app.state.

get_link hands endpoints the vehicle link. The lifespan does not create one yet.
Tests set app.state.link themselves. find_link / OptionalLinkDep give None instead of a
503, for endpoints that must log a missing link before answering.

get_store hands endpoints the route store, which the lifespan creates.

get_relay hands endpoints the status relay, which the lifespan creates. Nothing feeds it
until the ROS link; tests call relay.update_status themselves.
"""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from backend.status_relay import StatusRelay
from backend.store import RouteStore
from backend.vehicle_link import VehicleLink

LINK_UNAVAILABLE_DETAIL = "vehicle link not available"
STORE_UNAVAILABLE_DETAIL = "route store not available"
RELAY_UNAVAILABLE_DETAIL = "status relay not available"


def find_link(request: Request) -> VehicleLink | None:
    """The link in app.state.link, or None if there is none or it is not a VehicleLink."""
    link = getattr(request.app.state, "link", None)
    return link if isinstance(link, VehicleLink) else None


def get_link(request: Request) -> VehicleLink:
    """The link in app.state.link. 503 if there is none or it is not a VehicleLink."""
    link = find_link(request)
    if link is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, LINK_UNAVAILABLE_DETAIL)
    return link


LinkDep = Annotated[VehicleLink, Depends(get_link)]
# Never raises, so the endpoint runs and can log the missing link before its own 503.
OptionalLinkDep = Annotated[VehicleLink | None, Depends(find_link)]


def get_store(request: Request) -> RouteStore:
    """The store in app.state.store. 503 if there is none or it is not a RouteStore."""
    store = getattr(request.app.state, "store", None)
    if not isinstance(store, RouteStore):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORE_UNAVAILABLE_DETAIL)
    return store


StoreDep = Annotated[RouteStore, Depends(get_store)]


def get_relay(request: Request) -> StatusRelay:
    """The relay in app.state.relay. 503 if there is none or it is not a StatusRelay."""
    relay = getattr(request.app.state, "relay", None)
    if not isinstance(relay, StatusRelay):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, RELAY_UNAVAILABLE_DETAIL)
    return relay


RelayDep = Annotated[StatusRelay, Depends(get_relay)]
