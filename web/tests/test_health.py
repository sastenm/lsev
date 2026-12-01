from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from backend.config import ENV_DB_PATH, ENV_OPERATOR_TOKEN, ConfigError
from backend.main import app


@pytest.fixture
def app_env(monkeypatch, tmp_path) -> Path:
    """Token set and the database under tmp_path, so the real lifespan never writes web/lsev.db.

    clean_env has cleared LSEV_DB_PATH, so without this the default path would be used.
    Returns the database path.
    """
    db_path = tmp_path / "lsev.db"
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, "test-operator-token")
    monkeypatch.setenv(ENV_DB_PATH, str(db_path))
    return db_path


@pytest.mark.usefixtures("app_env")
def test_health():
    with TestClient(app) as client:
        r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_app_refuses_to_start_without_token():
    with pytest.raises(ConfigError, match=ENV_OPERATOR_TOKEN):
        with TestClient(app):
            pass


def test_lifespan_creates_store_at_db_path(app_env):
    # Imported here, not at the top, so a broken store.py fails only this test.
    from backend.store import RouteStore

    with TestClient(app):
        assert isinstance(app.state.store, RouteStore)
    assert app_env.is_file()
