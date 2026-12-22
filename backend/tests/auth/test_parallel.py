"""Two requests of one user at the same time. These tests use real transactions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, BrokenBarrierError
from time import sleep, time

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.main import create_app
from app.modules.auth import routes
from app.modules.auth.models import User, UserSession
from app.modules.auth.sessions import use_code
from app.modules.auth.totp import encrypt_secret
from app.modules.users import service as users
from tests.conftest import TEST_PASSWORD, make_user

BASE = "/api/v1/auth"


@pytest.fixture
def commit_user(engine, monkeypatch):
    """Commit a user. Delete it after the test. Write no audit row, because it would stay."""
    for module in (routes, users):
        monkeypatch.setattr(module, "record", lambda *args, **kwargs: None)
    ids = []

    def make(role, area=None, **values):
        with Session(engine) as session:
            user = make_user(session, role, area, totp=role != "reader")
            for name, value in values.items():
                setattr(user, name, value)
            session.commit()
            ids.append(user.id)
            return user.id, user.email

    yield make
    with Session(engine) as session:
        for user_id in ids:
            session.delete(session.get(User, user_id))
        session.commit()


def _together(barrier):
    """Wait for the other request. If it cannot come, continue alone."""
    try:
        barrier.wait(timeout=1)
    except BrokenBarrierError:
        pass


def _client():
    return TestClient(create_app(), raise_server_exceptions=False)


def _login(client, email):
    return client.post(f"{BASE}/login", json={"email": email, "password": TEST_PASSWORD})


def _sessions(engine, user_id):
    with Session(engine) as session:
        return session.execute(
            select(func.count()).select_from(UserSession).where(UserSession.user_id == user_id)
        ).scalar_one()


def test_two_parallel_logins_of_a_reader_leave_one_session(engine, commit_user, monkeypatch):
    user_id, email = commit_user("reader")
    barrier = Barrier(2)
    create = routes.create_session

    def slow_create(*args):
        result = create(*args)
        _together(barrier)
        return result

    monkeypatch.setattr(routes, "create_session", slow_create)
    # FastAPI hides a warning while it makes an app. This is not safe in two threads.
    clients = [_client(), _client()]
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda client: _login(client, email), clients))
    assert [answer.status_code for answer in answers] == [200, 200]
    assert _sessions(engine, user_id) == 1


@pytest.mark.parametrize("later_step", [0, 1])
def test_the_second_of_two_parallel_codes_gives_401(engine, commit_user, monkeypatch, later_step):
    """The first code ends the other session. The second request then has no session."""
    secret = pyotp.random_base32()
    user_id, email = commit_user("reviewer", "mathematics", totp_secret_enc=encrypt_secret(secret))
    now = time()
    totp = pyotp.TOTP(secret)
    requests = []
    for number in range(2):
        client = _client()
        token = _login(client, email).json()["csrf_token"]
        code = totp.at(now + 30 * later_step * number)
        requests.append((number, client, token, code))
    barrier = Barrier(2)
    start = routes.start_attempt

    def start_together(key):
        _together(barrier)
        return start(key)

    monkeypatch.setattr(routes, "start_attempt", start_together)
    use = routes.use_code

    def use_in_sequence(session, user, secret, code):
        if code != requests[0][3]:
            sleep(0.3)
        return use(session, user, secret, code)

    monkeypatch.setattr(routes, "use_code", use_in_sequence)

    def send(request):
        _, client, token, code = request
        headers = {"X-CSRF-Token": token}
        return client.post(f"{BASE}/totp/verify", json={"code": code}, headers=headers)

    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(send, requests))
    assert sorted(answer.status_code for answer in answers) == [200, 401]
    refused = next(answer for answer in answers if answer.status_code == 401)
    assert refused.json()["error"]["code"] == "session_closed"
    assert _sessions(engine, user_id) == 1


def test_a_wrong_code_stays_counted_with_the_real_get_session(engine, commit_user):
    """The other tests use the session of the test. Here the route commits in its own session."""
    user_id, email = commit_user(
        "reviewer", "mathematics", totp_secret_enc=encrypt_secret("A" * 32)
    )
    client = _client()
    token = _login(client, email).json()["csrf_token"]
    headers = {"X-CSRF-Token": token}
    answer = client.post(f"{BASE}/totp/verify", json={"code": "000000"}, headers=headers)
    assert answer.status_code == 400
    with Session(engine) as session:
        failures = session.execute(
            select(UserSession.totp_failures).where(UserSession.user_id == user_id)
        ).scalar_one()
    assert failures == 1


def test_one_code_works_in_one_of_two_transactions(engine, commit_user):
    secret = pyotp.random_base32()
    user_id, _ = commit_user("reviewer", "mathematics")
    code = pyotp.TOTP(secret).now()
    with Session(engine) as first, Session(engine) as second, ThreadPoolExecutor(1) as pool:
        assert use_code(first, first.get_one(User, user_id), secret, code) is True
        waiting = pool.submit(use_code, second, second.get_one(User, user_id), secret, code)
        sleep(0.3)
        assert not waiting.done()
        first.commit()
        assert waiting.result(timeout=5) is False


def test_a_session_that_ends_in_parallel_does_not_enable_totp(engine, commit_user, monkeypatch):
    user_id, email = commit_user("reviewer", "mathematics", totp_enabled=False)
    client = _client()
    headers = {"X-CSRF-Token": _login(client, email).json()["csrf_token"]}
    uri = client.post(f"{BASE}/totp/enroll", headers=headers).json()["otpauth_uri"]
    code = pyotp.parse_uri(uri).now()
    other_tab = TestClient(client.app, cookies=client.cookies)
    use = routes.use_code

    def log_out_after_the_code(*args):
        result = use(*args)
        assert other_tab.post(f"{BASE}/logout", headers=headers).status_code == 200
        return result

    monkeypatch.setattr(routes, "use_code", log_out_after_the_code)
    answer = client.post(f"{BASE}/totp/confirm", json={"code": code}, headers=headers)
    assert answer.status_code == 401
    assert answer.json()["error"]["code"] == "session_closed"
    with Session(engine) as session:
        assert session.get_one(User, user_id).totp_enabled is False


def test_a_login_during_a_deactivation_gives_no_session(engine, commit_user, monkeypatch):
    user_id, email = commit_user("reader")
    admin_id, _ = commit_user("superadmin")
    client = _client()
    check = routes.authenticate

    def change(function):
        with Session(engine) as session:
            actor, user = session.get_one(User, admin_id), session.get_one(User, user_id)
            function(session, actor=actor, user=user, reason=None)
            session.commit()

    def deactivate_after_the_check(*args):
        known, user = check(*args)
        change(users.deactivate_user)
        return known, user

    monkeypatch.setattr(routes, "authenticate", deactivate_after_the_check)
    answer = _login(client, email)
    change(users.activate_user)
    # A session of the login before the deactivation must not work after the activation.
    assert client.get(f"{BASE}/me").status_code == 401
    assert answer.status_code == 401
    assert answer.json()["error"]["code"] == "invalid_credentials"
    assert _sessions(engine, user_id) == 0
