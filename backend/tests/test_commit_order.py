from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.main import create_app


def test_the_commit_is_before_the_answer(db, monkeypatch):
    """A client that gets an answer must find its change in the next request."""
    app = create_app()
    monkeypatch.setattr("app.db.get_engine", db.connection)
    steps = []

    async def traced(scope, receive, send):
        async def traced_send(message):
            if message["type"] == "http.response.start":
                steps.append("answer")
            await send(message)

        await app(scope, receive, traced_send)

    def on_commit(session):
        steps.append("commit")

    client = TestClient(traced)
    event.listen(Session, "after_commit", on_commit)
    try:
        # A login that fails writes an audit entry.
        body = {"email": "nobody@example.org", "password": "wrong-password"}
        assert client.post("/api/v1/auth/login", json=body).status_code == 401
    finally:
        event.remove(Session, "after_commit", on_commit)
    assert steps == ["commit", "answer"]
