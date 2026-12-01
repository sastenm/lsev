import pytest

from fastapi.testclient import TestClient

from backend.config import ENV_OPERATOR_TOKEN, ConfigError
from backend.main import app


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


def test_lifespan_creates_relay_with_no_status(app_env):
    from backend.status_relay import StatusRelay

    with TestClient(app):
        assert isinstance(app.state.relay, StatusRelay)
        assert app.state.relay.snapshot().status is None
