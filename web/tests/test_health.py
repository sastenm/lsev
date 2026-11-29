from fastapi.testclient import TestClient

from backend.config import ENV_OPERATOR_TOKEN
from backend.main import app


def test_health(monkeypatch):
    monkeypatch.setenv(ENV_OPERATOR_TOKEN, "test-operator-token")
    with TestClient(app) as client:
        r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
