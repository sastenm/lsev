"""Fixtures for tests that run the real app: lifespan, SQLite in db_dir, routers."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import State

from backend.config import ENV_DB_PATH, ENV_OPERATOR_TOKEN
from backend.main import app

TEST_TOKEN = "test-operator-token"


@pytest.fixture(autouse=True)
def fresh_app_state() -> Iterator[None]:
    """Empty app.state before and after every test.

    `app` is one module-level object, so without this a test could inherit the settings,
    store or relay of an earlier one and pass even if the lifespan stopped creating them.
    """
    app.state = State()
    yield
    app.state = State()


@pytest.fixture
def app_env(monkeypatch, db_dir) -> Path:
    """Token set and the database in db_dir, so the real lifespan never writes web/lsev.db.

    clean_env has cleared LSEV_DB_PATH, so without this the default path would be used.
    Returns the database path.
    """
    db_path = db_dir / "lsev.db"
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, TEST_TOKEN)
    monkeypatch.setenv(ENV_DB_PATH, str(db_path))
    return db_path


@pytest.fixture
def client(app_env) -> Iterator[TestClient]:
    """A client on the real app with the lifespan running (fresh store and relay)."""
    with TestClient(app) as c:
        yield c


@pytest.fixture
def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_TOKEN}"}
