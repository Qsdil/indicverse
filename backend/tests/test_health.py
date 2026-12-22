from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.main import create_app
from app.modules.search import keyindex


def test_health_ok(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_gives_503_when_the_database_is_down(client, db, monkeypatch):
    def down(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(db, "execute", down)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "refused" not in response.text


def test_the_start_of_the_api_reads_the_search_keys(monkeypatch, engine):
    """The first request must not wait for the keys of 50,000 verses."""
    indexes = {}
    monkeypatch.setattr(keyindex, "_indexes", indexes)
    with TestClient(create_app()):
        assert set(indexes) == {"Passage.key_slp1", "Translation.key_norm"}
