"""get_link and get_store: hand endpoints the link and the store from app.state, 503 when
there is none.

Tested on a test-only app, like test_auth.py. No lifespan runs, so nothing creates them.
"""

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from backend.deps import LINK_UNAVAILABLE_DETAIL, STORE_UNAVAILABLE_DETAIL, LinkDep, StoreDep
from backend.store import RouteStore

MISSING = object()


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()

    @app.get("/probe")
    def probe(link: LinkDep, request: Request) -> dict[str, bool]:
        return {"same_object": link is request.app.state.link}

    @app.get("/store-probe")
    def store_probe(store: StoreDep, request: Request) -> dict[str, bool]:
        return {"same_object": store is request.app.state.store}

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


@pytest.mark.parametrize("store", [MISSING, "not a store"], ids=["missing", "wrong-type"])
def test_no_usable_store_gives_503_with_reason(app, store):
    if store is not MISSING:
        app.state.store = store
    response = TestClient(app).get("/store-probe")
    assert response.status_code == 503
    assert response.json() == {"detail": STORE_UNAVAILABLE_DETAIL}


def test_injected_store_is_returned(app, tmp_path):
    app.state.store = RouteStore(tmp_path / "lsev.db")  # init() not needed: nothing is read
    response = TestClient(app).get("/store-probe")
    assert response.status_code == 200
    assert response.json() == {"same_object": True}
