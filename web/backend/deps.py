"""FastAPI dependencies for objects the app keeps on app.state.

get_link hands endpoints the vehicle link. The lifespan does not create one yet.
Tests set app.state.link themselves.
"""

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from backend.vehicle_link import VehicleLink

LINK_UNAVAILABLE_DETAIL = "vehicle link not available"


def get_link(request: Request) -> VehicleLink:
    """The link in app.state.link. 503 if there is none or it is not a VehicleLink."""
    link = getattr(request.app.state, "link", None)
    if not isinstance(link, VehicleLink):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, LINK_UNAVAILABLE_DETAIL)
    return link


LinkDep = Annotated[VehicleLink, Depends(get_link)]
