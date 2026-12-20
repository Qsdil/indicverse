"""The counters have their own connections. A request with a connection can always count."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from app import db as app_db
from app.main import create_app
from app.modules.auth.attempts import clear_attempts, start_attempt
from app.modules.quote.ratelimit import check_rate
from app.modules.search.embed import FakeEmbedder, get_embedder
from app.modules.users.models import ApiKey
from app.modules.users.service import hash_key

POOL_SIZE = 2
REQUESTS = 40
KEY = "jg_pooltest_correct"


@pytest.fixture
def small_pool(monkeypatch):
    """Give the normal engine few connections. A request that finds none fails after one second."""

    def small_engine(url, **options):
        limits = {"pool_size": POOL_SIZE, "max_overflow": 0, "pool_timeout": 1}
        return create_engine(url, **{**limits, **options})

    engines = (app_db.get_engine, app_db.get_counter_engine)
    for get in engines:
        get.cache_clear()
    monkeypatch.setattr(app_db, "create_engine", small_engine)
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
