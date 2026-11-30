"""get_link: hands endpoints the link from app.state.link, 503 when there is none.

Tested on a test-only app, like test_auth.py. No lifespan runs, so nothing creates a link.
"""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.deps import LINK_UNAVAILABLE_DETAIL, LinkDep

MISSING = object()


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()

    @app.get("/probe")
    def probe(link: LinkDep, request: Request) -> dict[str, bool]:
        return {"same_object": link is request.app.state.link}

    return app


@pytest.mark.parametrize("link", [MISSING, "not a link"], ids=["missing", "wrong-type"])
def test_no_usable_link_gives_503_with_reason(app, link):
    if link is not MISSING:
        app.state.link = link
    response = TestClient(app).get("/probe")
    assert response.status_code == 503
    assert response.json() == {"detail": LINK_UNAVAILABLE_DETAIL}


def test_injected_link_is_returned(app, fake_link):
    app.state.link = fake_link
    response = TestClient(app).get("/probe")
    assert response.status_code == 200
    assert response.json() == {"same_object": True}
