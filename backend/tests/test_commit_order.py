from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db import get_session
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


def _used_dependencies(dependant):
    """Give each dependency of a route, also the nested ones."""
    for sub in dependant.dependencies:
        yield sub
        yield from _used_dependencies(sub)


def _api_routes(routes):
    """Give the routes with a dependant. A router that the app includes holds its own routes."""
    for route in routes:
        if hasattr(route, "original_router"):
            yield from _api_routes(route.original_router.routes)
        elif hasattr(route, "dependant"):
            yield route


def _routes_with_a_late_commit(app):
    """Give the routes that use get_session without the function scope (m139)."""
    late = []
    for route in _api_routes(app.routes):
        for sub in _used_dependencies(route.dependant):
            if sub.call is get_session and sub.scope != "function":
                late.append(route.path)
    return late


def test_no_route_commits_after_the_answer():
    """A route with the default scope of get_session commits after the answer."""
    app = create_app()
    uses = [
        route
        for route in _api_routes(app.routes)
        if any(sub.call is get_session for sub in _used_dependencies(route.dependant))
    ]
    assert len(uses) > 20
    assert _routes_with_a_late_commit(app) == []


def test_the_check_finds_a_route_with_the_default_scope():
    """FastAPI refuses this scope in a decorator today, so the test uses plain objects."""

    def dependency(scope):
        return SimpleNamespace(call=get_session, scope=scope, dependencies=[])

    def route(path, scope):
        return SimpleNamespace(
            path=path, dependant=SimpleNamespace(dependencies=[dependency(scope)])
        )

    app = SimpleNamespace(routes=[route("/late", "request"), route("/early", "function")])
    assert _routes_with_a_late_commit(app) == ["/late"]
