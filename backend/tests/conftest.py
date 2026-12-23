import os

TEST_DATABASE_URL = os.environ.get(
    "JG_TEST_DATABASE_URL", "postgresql+psycopg://jg:jg@localhost:5433/jg_test"
)
# Set the values before Settings loads. The code has no weak defaults for them.
os.environ["JG_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("JG_SECRET_KEY", "test-secret-key-not-for-production")
# No program listens at this port, so the model load at the start of the api fails immediately.
os.environ.setdefault("JG_OLLAMA_URL", "http://127.0.0.1:9")

import uuid
from functools import cache
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, object_session

from app.db import get_counter_engine, get_engine, get_session
from app.main import create_app
from app.modules.auth.models import TOTP_ROLES, User, UserRole, UserSession
from app.modules.auth.passwords import hash_password
from app.modules.quote import ratelimit

BACKEND_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def signing_key(tmp_path_factory):
    """Make one temporary signing key for the test session."""
    from app.config import get_settings
    from app.modules.releases.signing import generate_key

    path = tmp_path_factory.mktemp("signing") / "signing-key.pem"
    os.environ["JG_SIGNING_KEY_PATH"] = str(path)
    get_settings.cache_clear()
    generate_key(str(path))
    return path


@pytest.fixture(scope="session")
def engine():
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    command.upgrade(config, "head")
    engine = create_engine(TEST_DATABASE_URL)
    yield engine
    for each in (engine, get_engine(), get_counter_engine()):
        each.dispose()


@pytest.fixture(autouse=True)
def clean_rate_counters(signing_key, engine):
    """Delete the rate counters and the login attempts. They commit on their own."""
    from sqlalchemy import text

    def clear():
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM rate_counters"))
            connection.execute(text("DELETE FROM login_attempts"))

    clear()
    yield
    clear()


@pytest.fixture
def db(engine):
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def client(db):
    app = create_app()
    app.dependency_overrides[get_session] = lambda: db
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def fixed_window(monkeypatch):
    """Keep one window for the whole test. A slow test must not cross a window edge."""
    real = ratelimit._window
    cache = {}

    def window(seconds):
        cache.setdefault(seconds, (real(seconds)[0], 50.0))
        return cache[seconds]

    monkeypatch.setattr(ratelimit, "_window", window)


TEST_PASSWORD = "test-password-12345"


@cache
def _test_password_hash() -> str:
    """Hash TEST_PASSWORD one time for each test run, because each hash is slow."""
    return hash_password(TEST_PASSWORD)


def make_user(db, role, area=None, totp=False) -> User:
    """Add an active user with one role. The password is TEST_PASSWORD."""
    user = User(
        email=f"{role}-{uuid.uuid4().hex[:8]}@example.org",
        display_name=f"Test {role}",
        password_hash=_test_password_hash(),
        totp_enabled=totp,
        is_active=True,
    )
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role=role, area=area))
    db.flush()
    return user


def login_as(client, user) -> dict[str, str]:
    """Log in through the API. Return the CSRF header. Pass TOTP for staff users in the database."""
    response = client.post(
        "/api/v1/auth/login", json={"email": user.email, "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
    db = object_session(user)
    roles = db.query(UserRole.role).filter(UserRole.user_id == user.id).all()
    if any(role in TOTP_ROLES for (role,) in roles):
        for row in db.query(UserSession).filter(UserSession.user_id == user.id):
            row.totp_passed = True
        db.flush()
    return {"X-CSRF-Token": response.json()["csrf_token"]}


BG_ALIASES = ["BG", "Gita", "Bhagavad Gita", "गीता", "भगवद्गीता"]


def publish_fixture(db, path, before_release=lambda: None) -> None:
    """Import, approve, release, and embed the texts of a fixture file (Ruling R1).

    A developer imports, a reviewer approves, and a superadmin releases.
    The embedding uses FakeEmbedder. The release signs the rows that `before_release` adds.
    """
    import json

    from sqlalchemy import select

    from app.modules.jobs.models import Job
    from app.modules.register.models import Edition, Source
    from app.modules.releases.service import create_release
    from app.modules.review.models import ReviewItem
    from app.modules.review.service import decide
    from app.modules.search.embed import FakeEmbedder, embed_items
    from app.modules.texts.importer import import_texts

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    source = db.execute(select(Source).where(Source.code == "BG")).scalar_one_or_none()
    if source is None:
        source = Source(
            code="BG",
            title_en="Bhagavad Gita",
            title_iast="Bhagavadgītā",
            title_dev="भगवद्गीता",
            title_hi="भगवद्गीता",
            aliases=BG_ALIASES,
            period="ancient",
            area="gita_yoga",
        )
        db.add(source)
        db.flush()
    edition_code = data["edition_code"]
    edition = db.execute(select(Edition).where(Edition.code == edition_code)).scalar_one_or_none()
    if edition is None:
        db.add(Edition(source_id=source.id, code=edition_code, title="Bhagavad Gita sample"))
        db.flush()

    developer = make_user(db, "developer", totp=True)
    reviewer = make_user(db, "reviewer", area=data["area"], totp=True)
    releaser = make_user(db, "superadmin", totp=True)

    import_texts(db, data, developer, "developer")
    items = db.execute(
        select(ReviewItem)
        .where(ReviewItem.author_id == developer.id, ReviewItem.status == "open")
        .order_by(ReviewItem.item_type, ReviewItem.created_at)
    ).scalars()
    refs = []
    for item in list(items):
        decide(db, item.id, reviewer, "approve", None)
        refs.append((item.item_type, item.item_id, item.version))
    before_release()
    release = create_release(db, refs, releaser, None)

    # create_release queued one embed job for the release. Run it here and mark it done.
    payload = {
        "items": [[i["type"], i["item_id"], i["version"]] for i in release.manifest["items"]]
    }
    jobs = db.execute(
        select(Job).where(Job.type == "embed_items", Job.status == "queued")
    ).scalars()
    job = next(row for row in jobs if row.payload == payload)
    embed_items(db, job.payload, FakeEmbedder())
    job.status = "done"
    db.flush()
