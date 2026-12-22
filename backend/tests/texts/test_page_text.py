"""The text versions of a page, and their approval."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.models import AuditEntry
from app.modules.auth.models import User, UserRole
from app.modules.intake.models import Page
from app.modules.ocr.models import OcrRun
from app.modules.register.models import Edition, Source, SourceFile
from app.modules.releases.service import create_release
from app.modules.review import service as review
from app.modules.review.models import Approval, ReviewItem
from app.modules.texts import page_text
from app.modules.texts.models import TextVersion
from app.modules.texts.page_text import approved_text, save_page_text
from tests.conftest import login_as, make_user

AREA = "gita_yoga"
TEXT = "कर्मण्येवाधिकारस्ते\r\n  मा फलेषु \u200dकदाचन\u0951 ।\n"


def _add_page(session, text_layer=None):
    source = Source(code=uuid.uuid4().hex[:8], title_en="T", period="a", area=AREA)
    session.add(source)
    session.flush()
    edition = Edition(source_id=source.id, code=uuid.uuid4().hex[:8], title="T")
    session.add(edition)
    session.flush()
    file = SourceFile(
        edition_id=edition.id,
        file_name="book.pdf",
        sha256=uuid.uuid4().hex * 2,
        mime="application/pdf",
        size=1,
        storage_path="aa/a",
    )
    session.add(file)
    session.flush()
    page = Page(
        file_id=file.id,
        number=7,
        image_path="x",
        width=1,
        height=1,
        text_layer=text_layer,
        text_source="text_layer" if text_layer else "ocr",
    )
    session.add(page)
    session.flush()
    return page


def _add_run(session, page, slot, text, minutes=0):
    session.add(
        OcrRun(
            page_id=page.id,
            slot=slot,
            engine="e",
            engine_version="1",
            text=text,
            confidence=1,
            lines=[],
            created_at=datetime.now(UTC) + timedelta(minutes=minutes),
        )
    )
    session.flush()


@pytest.fixture
def page(db):
    return _add_page(db)


@pytest.fixture
def reviewer(db):
    return lambda: make_user(db, "reviewer", area=AREA, totp=True)


def _save(session, page, actor, base_version, text="अ", origin="edited", reason=None):
    return save_page_text(
        session,
        page.id,
        text=text,
        origin=origin,
        base_version=base_version,
        actor=actor,
        reason=reason,
    )


def _item(session, version):
    return session.execute(
        select(ReviewItem).where(
            ReviewItem.item_type == "page_text",
            ReviewItem.item_id == version.item_id,
            ReviewItem.version == version.version,
        )
    ).scalar_one()


def _decide(session, version, actor, decision="approve"):
    return review.decide(session, _item(session, version).id, actor, decision, None)


def _put(client, headers, page_id, **body):
    body = {"text": TEXT, "origin": "edited", "base_version": None} | body
    return client.put(f"/api/v1/pages/{page_id}/text", json=body, headers=headers)


def test_save_opens_review_item(client, db, page):
    user = make_user(db, "reviewer", area=AREA, totp=True)
    response = _put(client, login_as(client, user), page.id, reason="First read.")
    assert response.status_code == 200, response.text
    version = db.execute(select(TextVersion)).scalar_one()
    assert response.json() == {
        "id": str(version.id),
        "item_id": str(version.item_id),
        "page_id": str(page.id),
        "version": 1,
        # The text does not change.
        "text": TEXT,
        "origin": "edited",
        "status": "draft",
        "created_by": str(user.id),
        "created_at": version.created_at.isoformat().replace("+00:00", "Z"),
        "reason": "First read.",
    }
    item = _item(db, version)
    assert (item.status, item.area, item.risk, item.author_id) == ("open", AREA, "normal", user.id)
    expected = {
        "ref": None,
        "text": TEXT,
        "origin": "edited",
        "page_id": str(page.id),
        "page_number": 7,
        "file_name": "book.pdf",
    }
    assert client.get(f"/api/v1/review/{item.id}").json()["text"] == expected
    assert [row["text"] for row in client.get("/api/v1/review").json()] == [expected]


def test_second_save_on_old_version_conflicts(client, db, page):
    headers = login_as(client, make_user(db, "expert", area=AREA, totp=True))
    assert _put(client, headers, page.id, base_version=1).status_code == 409
    assert _put(client, headers, page.id).status_code == 200
    assert _put(client, headers, page.id, base_version=1, text="आ").status_code == 200
    for base in (None, 0, 1, 3):
        response = _put(client, headers, page.id, base_version=base)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "stale_version"
    rows = client.get(f"/api/v1/pages/{page.id}/text").json()
    assert [(row["version"], row["text"], row["status"]) for row in rows] == [
        (1, TEXT, "replaced"),
        (2, "आ", "draft"),
    ]
    assert rows[0]["item_id"] == rows[1]["item_id"]


def test_a_replaced_draft_has_no_open_review(db, page, reviewer):
    first = _save(db, page, reviewer(), None)
    old_item = _item(db, first)
    second = _save(db, page, reviewer(), 1)
    assert (first.status, old_item.status) == ("replaced", "replaced")
    with pytest.raises(AppError) as error:
        _decide(db, first, reviewer())
    assert error.value.code == "not_open"
    assert (second.status, _item(db, second).status) == ("draft", "open")


def test_a_new_draft_keeps_the_request_for_an_expert(db, page, reviewer):
    first = _save(db, page, reviewer(), None)
    _decide(db, first, reviewer(), "ask_expert")
    second = _save(db, page, reviewer(), 1)
    item = _item(db, second)
    assert (item.risk, item.required_approvals) == ("high", 2)


def test_author_cannot_approve_page_text(client, db, page):
    user = make_user(db, "reviewer", area=AREA, totp=True)
    headers = login_as(client, user)
    _put(client, headers, page.id)
    item = db.execute(select(ReviewItem)).scalar_one()
    response = client.post(
        f"/api/v1/review/{item.id}/decision", json={"decision": "approve"}, headers=headers
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "author_cannot_approve"
    assert approved_text(db, page.id) is None


def test_each_author_since_the_last_approval_cannot_approve(db, page, reviewer):
    a, b, c = reviewer(), reviewer(), reviewer()
    _save(db, page, a, None)
    second = _save(db, page, b, 1)
    for author in (a, b):
        with pytest.raises(AppError) as error:
            _decide(db, second, author)
        assert error.value.code == "author_cannot_approve"
    _decide(db, second, c)
    # The text of A has an approval now. So A can approve the next change of B.
    third = _save(db, page, b, 2)
    _decide(db, third, a)
    assert approved_text(db, page.id) is third


def test_a_rejected_version_also_has_an_author(db, page, reviewer):
    a, b, c = reviewer(), reviewer(), reviewer()
    _decide(db, _save(db, page, a, None), c, "reject")
    second = _save(db, page, b, 1)
    with pytest.raises(AppError) as error:
        _decide(db, second, a)
    assert error.value.code == "author_cannot_approve"


def test_approval_keeps_old_versions(db, page, reviewer):
    a, b = reviewer(), reviewer()
    first = _save(db, page, a, None, "अ")
    assert approved_text(db, page.id) is None
    _decide(db, first, b)
    assert approved_text(db, page.id) is first
    second = _save(db, page, a, 1, "आ")
    # The approved version stays in use while the draft waits, and after a rejection.
    assert approved_text(db, page.id) is first
    _decide(db, second, b, "reject")
    assert approved_text(db, page.id) is first
    third = _save(db, page, a, 2, "इ")
    _decide(db, third, b)
    assert approved_text(db, page.id) is third
    rows = db.execute(select(TextVersion).order_by(TextVersion.version)).scalars().all()
    assert [(row.text, row.status) for row in rows] == [
        ("अ", "approved"),
        ("आ", "rejected"),
        ("इ", "approved"),
    ]


def test_page_text_is_not_a_release_candidate(client, db, page, reviewer):
    version = _save(db, page, reviewer(), None)
    _decide(db, version, reviewer())
    admin = make_user(db, "superadmin", totp=True)
    headers = login_as(client, admin)
    assert client.get("/api/v1/releases/candidates").json() == []
    item = {"type": "page_text", "item_id": str(version.item_id), "version": 1}
    response = client.post("/api/v1/releases", json={"items": [item]}, headers=headers)
    assert response.status_code == 422
    with pytest.raises(AppError) as error:
        create_release(db, [("page_text", version.item_id, 1)], admin, None)
    assert error.value.code == "invalid_items"
    assert version.status == "approved"


def test_each_save_and_decision_is_in_the_audit_log(client, db, page, reviewer):
    a, b = reviewer(), reviewer()
    assert _put(client, login_as(client, a), page.id, reason="Why").status_code == 200
    version = db.execute(select(TextVersion)).scalar_one()
    _decide(db, version, b)
    entries = db.execute(select(AuditEntry).order_by(AuditEntry.id)).scalars().all()
    found = [
        (entry.action, entry.target_type, entry.target_id, entry.actor_id, entry.actor_role)
        for entry in entries
        if entry.action.startswith(("texts.", "review."))
    ]
    item_id = str(_item(db, version).id)
    assert found == [
        ("texts.page_save", "page", str(page.id), a.id, "reviewer"),
        ("review.approve", "review_item", item_id, b.id, "reviewer"),
    ]
    save = next(entry for entry in entries if entry.action == "texts.page_save")
    assert save.reason == "Why" and save.after_hash is not None


@pytest.mark.parametrize(("origin", "slot"), [("ocr_a", "a"), ("ocr_b", "b")])
def test_the_origin_is_an_engine_only_if_the_text_is_its_last_result(
    db, page, reviewer, origin, slot
):
    user = reviewer()
    assert _save(db, page, user, None, "नव", origin).origin == "edited"
    _add_run(db, page, slot, "पुरा")
    _add_run(db, page, slot, "नव", minutes=1)
    _add_run(db, page, "b" if slot == "a" else "a", "अन्य", minutes=2)
    assert _save(db, page, user, 1, "नव", origin).origin == origin
    for base, text in enumerate(("नव ", "पुरा", "अन्य"), 2):
        assert _save(db, page, user, base, text, origin).origin == "edited"


def test_the_origin_is_the_e_text_only_if_the_text_is_the_text_layer(db, reviewer):
    page, user = _add_page(db, text_layer="मूल"), reviewer()
    assert _save(db, page, user, None, "मूल", "etext").origin == "etext"
    assert _save(db, page, user, 1, "मूलम्", "etext").origin == "edited"


@pytest.mark.parametrize(
    "body",
    [
        {"text": "क\x00"},
        {"text": "क" * 10_001},
        {"text": None},
        {"origin": "other"},
        {"reason": "\x00"},
        {"reason": "a" * 2001},
    ],
)
def test_incorrect_data_is_refused(client, db, page, body):
    headers = login_as(client, make_user(db, "developer", totp=True))
    assert _put(client, headers, page.id, **body).status_code == 422
    assert db.execute(select(TextVersion)).first() is None


def test_the_longest_text_and_an_empty_page_can_be_saved(client, db, page):
    headers = login_as(client, make_user(db, "developer", totp=True))
    assert _put(client, headers, page.id, text="क" * 10_000).status_code == 200
    # A book has blank pages. Their correct text is empty.
    response = _put(client, headers, page.id, text="", base_version=1)
    assert (response.status_code, response.json()["text"]) == (200, "")


def test_the_base_version_is_mandatory(client, db, page):
    headers = login_as(client, make_user(db, "developer", totp=True))
    body = {"text": "अ", "origin": "edited"}
    response = client.put(f"/api/v1/pages/{page.id}/text", json=body, headers=headers)
    assert response.status_code == 422


def test_the_roles_for_page_text(client, db, page):
    path = f"/api/v1/pages/{page.id}/text"
    assert client.get(path).status_code == 401
    base = None
    for role in ("reviewer", "expert", "developer", "superadmin"):
        headers = login_as(client, make_user(db, role, area=AREA, totp=True))
        assert client.get(path).status_code == 200
        base = _put(client, headers, page.id, base_version=base).json()["version"]
        assert _put(client, {}, page.id, base_version=base).status_code == 403
    headers = login_as(client, make_user(db, "reader"))
    assert client.get(path).status_code == 403
    assert _put(client, headers, page.id, base_version=base).status_code == 403


def test_an_unknown_page_gives_404(client, db):
    headers = login_as(client, make_user(db, "reviewer", area=AREA, totp=True))
    read = client.get(f"/api/v1/pages/{uuid.uuid4()}/text")
    for response in (read, _put(client, headers, uuid.uuid4())):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


@pytest.fixture
def committed(engine, monkeypatch):
    """Commit a page and two reviewers. Write no audit row, because it would stay."""
    for module in (page_text, review):
        monkeypatch.setattr(module, "record", lambda *args, **kwargs: None)
    with Session(engine, expire_on_commit=False) as session:
        page = _add_page(session)
        users = [make_user(session, "reviewer", area=AREA, totp=True) for _ in range(2)]
        session.commit()
        file = session.get_one(SourceFile, page.file_id)
        edition = session.get_one(Edition, file.edition_id)
    yield page, users
    user_ids = [user.id for user in users]
    with Session(engine) as session:
        items = select(ReviewItem.id).where(ReviewItem.author_id.in_(user_ids))
        for query in (
            delete(Approval).where(Approval.review_item_id.in_(items)),
            delete(ReviewItem).where(ReviewItem.author_id.in_(user_ids)),
            delete(TextVersion).where(TextVersion.page_id == page.id),
            delete(Page).where(Page.id == page.id),
            delete(SourceFile).where(SourceFile.id == file.id),
            delete(Edition).where(Edition.id == edition.id),
            delete(Source).where(Source.id == edition.source_id),
            delete(UserRole).where(UserRole.user_id.in_(user_ids)),
            delete(User).where(User.id.in_(user_ids)),
        ):
            session.execute(query)
        session.commit()


def _save_in_thread(engine, page, user, base_version):
    """Save in a separate transaction. Return the new version, or the code of the error."""
    with Session(engine) as session:
        try:
            version = _save(session, page, user, base_version).version
        except AppError as error:
            return error.code
        session.commit()
        return version


@pytest.mark.parametrize("base", [None, 1])
def test_two_saves_at_the_same_time_make_one_version(engine, committed, base):
    page, (a, b) = committed
    if base is not None:
        assert _save_in_thread(engine, page, a, None) == base
    with Session(engine) as first, ThreadPoolExecutor(1) as pool:
        version = _save(first, page, a, base).version
        second = pool.submit(_save_in_thread, engine, page, b, base)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.5)
        first.commit()
        assert second.result(timeout=10) == "stale_version"
    with Session(engine) as session:
        query = select(TextVersion.version).where(TextVersion.page_id == page.id)
        assert max(session.execute(query).scalars()) == version


def test_a_save_keeps_an_approval_that_comes_at_the_same_time(engine, committed):
    page, (a, b) = committed
    assert _save_in_thread(engine, page, a, None) == 1
    with Session(engine) as first, ThreadPoolExecutor(1) as pool:
        version = first.execute(
            select(TextVersion).where(TextVersion.page_id == page.id)
        ).scalar_one()
        _decide(first, version, b)
        second = pool.submit(_save_in_thread, engine, page, a, 1)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.5)
        first.commit()
        assert second.result(timeout=10) == 2
    with Session(engine) as session:
        assert approved_text(session, page.id).version == 1
