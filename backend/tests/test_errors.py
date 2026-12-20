"""The answer to an invalid request names the fields, but it does not show the input."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import login_as, make_user

LOGIN = "/api/v1/auth/login"
USERS = "/api/v1/users"
QUOTE = "/api/v1/quote/check"
SECRET = "MY-SECRET"

NAN = "NaN"
LONE_SURROGATE = '"\\ud800"'


def _post(client, url, body, headers=None):
    """Send the body as raw JSON. A JSON library of a client refuses some of these values."""
    # Show an error in the application as the answer 500, as the real server does.
    client = TestClient(client.app, cookies=client.cookies, raise_server_exceptions=False)
    headers = {"Content-Type": "application/json", **(headers or {})}
    return client.post(url, content=body, headers=headers)


def _assert_only_names_the_field(response, field, error_type):
    assert response.status_code == 422
    assert SECRET not in response.text
    body = response.json()
    assert body["error"] == {"code": "invalid_request", "message": "The request is not valid."}
    [item] = body["detail"]
    assert set(item) == {"type", "loc", "msg"}
    assert item["type"] == error_type
    assert item["loc"] == ["body", field]
    assert item["msg"]


@pytest.mark.parametrize(
    ("body", "error_type"),
    [
        (f'{{"password": "{SECRET}"}}', "missing"),
        (f'{{"email": {NAN}, "password": "{SECRET}"}}', "string_type"),
        (f'{{"email": {LONE_SURROGATE}, "password": "{SECRET}"}}', "string_unicode"),
    ],
)
def test_an_invalid_login_does_not_show_the_input(client, body, error_type):
    _assert_only_names_the_field(_post(client, LOGIN, body), "email", error_type)


@pytest.mark.parametrize(
    ("email", "password", "field", "error_type"),
    [
        (None, f'"{SECRET}-12345"', "email", "missing"),
        ('"a@example.org"', f'"{SECRET}"', "password", "string_too_short"),
        ('"a@example.org"', NAN, "password", "string_type"),
        ('"a@example.org"', LONE_SURROGATE, "password", "string_unicode"),
    ],
)
def test_an_invalid_user_does_not_show_the_input(client, db, email, password, field, error_type):
    headers = login_as(client, make_user(db, "superadmin", totp=True))
    start = "" if email is None else f'"email": {email}, '
    body = f'{{{start}"display_name": "A", "password": {password}, "roles": []}}'
    _assert_only_names_the_field(_post(client, USERS, body, headers), field, error_type)


@pytest.mark.parametrize(
    ("body", "field", "error_type"),
    [
        (f'{{"ui_language": "en", "other": "{SECRET}"}}', "text", "missing"),
        (f'{{"text": {NAN}}}', "text", "string_type"),
        (f'{{"text": {LONE_SURROGATE}}}', "text", "string_unicode"),
        (f'{{"text": "a", "ui_language": "{SECRET}"}}', "ui_language", "literal_error"),
    ],
)
def test_an_invalid_quote_does_not_show_the_input(client, body, field, error_type):
    _assert_only_names_the_field(_post(client, QUOTE, body), field, error_type)
