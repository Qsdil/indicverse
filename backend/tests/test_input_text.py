"""A public request with characters or numbers that Postgres cannot store must not give 500."""

import json

import pytest
from fastapi.testclient import TestClient

from app.db import get_session
from app.main import create_app
from app.modules.search.embed import FakeEmbedder, get_embedder
from tests.conftest import TEST_PASSWORD, login_as, make_user

NUL = "\x00"
# JSON can have one half of a surrogate pair. UTF-8 cannot.
HALF_PAIR = "\ud800"


@pytest.fixture
def client(db):
    """Give an error of the server as an answer 500, as in production."""
    app = create_app()
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[get_embedder] = lambda: FakeEmbedder()
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _post(client, path, body):
    # json.dumps writes the two characters with an escape, as an attacker can do it.
    return client.post(
        path, content=json.dumps(body), headers={"Content-Type": "application/json"}
    ).status_code


@pytest.mark.parametrize("char", [NUL, HALF_PAIR])
def test_login_refuses_the_character_in_the_email(client, char):
    body = {"email": f"a{char}b@example.org", "password": TEST_PASSWORD}
    assert _post(client, "/api/v1/auth/login", body) == 422


def test_a_password_with_the_character_is_only_a_wrong_password(client):
    # The database does not get the password, only the hash of it.
    body = {"email": "a@example.org", "password": f"a{NUL}b"}
    assert _post(client, "/api/v1/auth/login", body) == 401


@pytest.mark.parametrize("char", [NUL, HALF_PAIR])
def test_the_quote_check_refuses_the_character(client, char):
    body = {"text": f"karmany{char} eva adhikaras te", "consent": True}
    assert _post(client, "/api/v1/quote/check", body) == 422


def test_the_codes_of_the_second_step_refuse_the_character(client, db):
    headers = login_as(client, make_user(db, "reader"))
    for step in ("confirm", "verify"):
        answer = client.post(
            f"/api/v1/auth/totp/{step}", json={"code": f"12345{NUL}"}, headers=headers
        )
        assert answer.status_code == 422


@pytest.mark.parametrize("place", ["B%00G/2/47", "BG/99999999999/47", "BG/2/99999999999"])
def test_the_public_passage_route_refuses_the_value(client, place):
    assert client.get(f"/api/v1/passages/public/{place}").status_code == 422
