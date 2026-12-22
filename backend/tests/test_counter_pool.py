"""The counters have their own connections. A request with a connection can always count."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from app import db as app_db
from app.config import get_settings
from app.main import create_app
from app.modules.auth.attempts import clear_attempts, start_attempt
from app.modules.auth.deps import COOKIE_NAME
from app.modules.auth.models import User
from app.modules.auth.sessions import create_session
from app.modules.quote import routes
from app.modules.quote.ratelimit import check_rate
from app.modules.search.embed import FakeEmbedder, get_embedder
from app.modules.users.models import ApiKey
from app.modules.users.service import hash_key
from tests.conftest import make_user

POOL_SIZE = 2
REQUESTS = 40
KEY = "jg_pooltest_correct"


@pytest.fixture
def small_pool(monkeypatch):
    """Give the api few threads and connections. A wait of one second for a connection fails."""

    def small_engine(url, **options):
        return create_engine(url, **{"pool_timeout": 1, **options})

    engines = (app_db.get_engine, app_db.get_counter_engine)
    for get in engines:
        if get.cache_info().currsize:
            get().dispose()
        get.cache_clear()
    monkeypatch.setattr(app_db, "create_engine", small_engine)
    monkeypatch.setattr(get_settings(), "api_threads", POOL_SIZE)
    yield
    for get in engines:
        get().dispose()
        get.cache_clear()


@pytest.fixture
def api_key(engine):
    """Commit one key. The requests of this file use their own sessions."""
    with Session(engine) as session:
        session.add(ApiKey(name="pool", prefix="pooltest", key_hash=hash_key(KEY)))
        session.commit()
    yield KEY
    with Session(engine) as session:
        session.execute(delete(ApiKey).where(ApiKey.prefix == "pooltest"))
        session.commit()


def _parallel_statuses(key):
    app = create_app()
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()

    def send(_):
        return client.post(
            "/api/v1/quote/check", json={"text": "abc"}, headers={"X-API-Key": key}
        ).status_code

    with TestClient(app, raise_server_exceptions=False) as client:
        with ThreadPoolExecutor(REQUESTS) as pool:
            return list(pool.map(send, range(REQUESTS)))


def test_parallel_requests_with_an_invalid_api_key(small_pool):
    statuses = _parallel_statuses("jg_abcdefgh_wrong")
    assert set(statuses) <= {401, 429}
    assert 401 in statuses


def test_parallel_requests_with_a_correct_api_key(small_pool, api_key):
    assert _parallel_statuses(api_key) == [200] * REQUESTS


@pytest.fixture
def session_cookie(engine):
    """Commit a user with a session. Return the token of the cookie."""
    with Session(engine) as session:
        user = make_user(session, "reader")
        token, _ = create_session(session, user)
        session.commit()
        user_id = user.id
    yield token
    with Session(engine) as session:
        session.execute(delete(User).where(User.id == user_id))
        session.commit()


def test_parallel_requests_of_a_user(small_pool, session_cookie):
    """m152: current_user takes a connection. Then the route must wait for a free thread.

    All the threads can wait for a connection at this time. Then no request can continue.
    """
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        client.cookies.set(COOKIE_NAME, session_cookie)
        with ThreadPoolExecutor(REQUESTS) as pool:
            answers = pool.map(lambda _: client.get("/api/v1/auth/me"), range(REQUESTS))
            assert [answer.status_code for answer in answers] == [200] * REQUESTS


def test_a_slow_request_does_not_make_the_other_requests_fail(small_pool):
    """The other requests wait for their turn, and not for a connection with a time limit."""
    app = create_app()

    class Slow(FakeEmbedder):
        def embed(self, texts):
            time.sleep(0.8)
            return super().embed(texts)

    app.dependency_overrides[get_embedder] = Slow
    with TestClient(app, raise_server_exceptions=False) as client:
        with ThreadPoolExecutor(6) as pool:
            answers = pool.map(
                lambda _: client.post("/api/v1/quote/check", json={"text": "zzzz qqqq wwww"}),
                range(6),
            )
            assert [answer.status_code for answer in answers] == [200] * 6


def test_the_pool_has_one_connection_for_each_thread(small_pool):
    pool = app_db.get_engine().pool
    assert (pool.size(), pool._max_overflow) == (POOL_SIZE, 0)


def test_each_counter_works_when_the_normal_pool_is_empty(small_pool):
    held = [app_db.get_engine().connect() for _ in range(POOL_SIZE)]
    try:
        assert check_rate("t:pool", limit=1)
        assert start_attempt("pool") == 0
        clear_attempts("pool")
    finally:
        for connection in held:
            connection.close()


def test_the_counters_use_at_most_five_connections(small_pool):
    with ThreadPoolExecutor(REQUESTS) as pool:
        counted = list(pool.map(lambda _: check_rate("t:many", limit=REQUESTS), range(REQUESTS)))
    assert all(counted)
    counters = app_db.get_counter_engine().pool
    assert counters is not app_db.get_engine().pool
    assert (counters.size(), counters._max_overflow) == (5, 0)


def test_slow_quotes_do_not_stop_the_other_requests(small_pool):
    """Task 26, minor 3: a login and the health check must not wait for public quotes."""
    app = create_app()
    started, go_on = threading.Event(), threading.Event()

    class Waiting(FakeEmbedder):
        def embed(self, texts):
            started.set()
            go_on.wait(20)
            return super().embed(texts)

    app.dependency_overrides[get_embedder] = Waiting
    with TestClient(app, raise_server_exceptions=False) as client, ThreadPoolExecutor(6) as pool:
        quotes = [
            pool.submit(client.post, "/api/v1/quote/check", json={"text": "zzzz qqqq wwww"})
            for _ in range(4)
        ]
        try:
            assert started.wait(10)
            time.sleep(0.5)
            health = pool.submit(client.get, "/api/health").result(timeout=5)
        finally:
            go_on.set()
        assert health.status_code == 200
        assert [quote.result().status_code for quote in quotes] == [200] * 4


def test_only_some_quotes_use_the_processor_at_the_same_time(monkeypatch, engine):
    """Python runs one thread at a time. More threads only make each check slower."""
    app = create_app()
    lock, now, most = threading.Lock(), 0, 0
    # All the requests must be in the embedding call together: it does not use a turn.
    together = threading.Barrier(5)
    real = routes.check_quote

    def counted(session, text, embedder):
        nonlocal now, most
        with lock:
            now += 1
            most = max(most, now)
        time.sleep(0.05)

        class Leaves(FakeEmbedder):
            def embed(self, texts):
                nonlocal now
                with lock:
                    now -= 1
                try:
                    return embedder.embed(texts)
                finally:
                    with lock:
                        now += 1

        try:
            return real(session, text, Leaves())
        finally:
            with lock:
                now -= 1

    class Together(FakeEmbedder):
        def embed(self, texts):
            together.wait(10)
            return super().embed(texts)

    monkeypatch.setattr(routes, "check_quote", counted)
    app.dependency_overrides[get_embedder] = Together
    with TestClient(app, raise_server_exceptions=False) as client, ThreadPoolExecutor(5) as pool:
        answers = pool.map(
            lambda _: client.post("/api/v1/quote/check", json={"text": "zzzz qqqq wwww"}), range(5)
        )
        bodies = [answer.json() for answer in answers]
    assert [body["semantic_skipped"] for body in bodies] == [False] * 5
    assert most == routes.PARALLEL_CHECKS
