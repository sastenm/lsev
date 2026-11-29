"""require_operator_token: only the exact token gets through, and the endpoint never runs otherwise.

Tested once here on a test-only app, because the logic is the same for every endpoint.
"""

from pathlib import Path

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from backend.auth import (
    MISSING_TOKEN_DETAIL,
    NOT_CONFIGURED_DETAIL,
    WRONG_TOKEN_DETAIL,
    require_operator_token,
)
from backend.config import Settings

TOKEN = "this-is-a-test-token-123"


class Protected:
    """    A test-only app with one route that requires the token.
    `calls` records endpoint runs.
    """

    def __init__(self, settings: Settings | None) -> None:
        self.calls: list[str] = []
        app = FastAPI()
        if settings is not None:
            app.state.settings = settings
        router = APIRouter(dependencies=[Depends(require_operator_token)])

        @router.get("/protected")
        def get_protected() -> dict:
            self.calls.append("get")
            return {"ok": True}

        app.include_router(router)
        self.client = TestClient(app)


@pytest.fixture
def protected() -> Protected:
    return Protected(Settings(Path("unused.db"), Path("unused-tiles"), TOKEN))


def _bearer(value: str) -> dict:
    return {"Authorization": f"Bearer {value}"}


UNAUTHORIZED_CASES = {
    "no header": ({}, MISSING_TOKEN_DETAIL),
    "wrong token": (_bearer("not-the-token"), WRONG_TOKEN_DETAIL),
    # A comparison that accepts a prefix would let one correct character through.
    "token prefix": (_bearer(TOKEN[:-1]), WRONG_TOKEN_DETAIL),
    "wrong case": (_bearer(TOKEN.upper()), WRONG_TOKEN_DETAIL),
}


@pytest.mark.parametrize(("headers", "detail"), UNAUTHORIZED_CASES.values(), ids=UNAUTHORIZED_CASES.keys())
def test_unauthorized_is_401_with_reason_and_no_token(protected, headers, detail):
    r = protected.client.get("/protected", headers=headers)
    assert r.status_code == 401
    assert r.json() == {"detail": detail}
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert TOKEN not in r.text
    assert protected.calls == []


def test_right_token_passes(protected):
    r = protected.client.get("/protected", headers=_bearer(TOKEN))
    assert r.status_code == 200
    assert protected.calls == ["get"]


def test_settings_never_loaded_is_503_not_open():
    unconfigured = Protected(settings=None)
    r = unconfigured.client.get("/protected", headers=_bearer(TOKEN))
    assert r.status_code == 503
    assert r.json() == {"detail": NOT_CONFIGURED_DETAIL}
    assert unconfigured.calls == []
