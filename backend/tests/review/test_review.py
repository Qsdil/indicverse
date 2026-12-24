import json
from pathlib import Path

import pytest
from sqlalchemy import delete, event, select, text

from app.errors import AppError
from app.modules.audit.models import AuditEntry
from app.modules.register.models import Edition, Source
from app.modules.review.models import Approval, ReviewItem
from app.modules.review.service import decide
from app.modules.texts.models import Passage, Translation
from tests.conftest import login_as, make_user

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"
AREA = "gita_yoga"


@pytest.fixture
def data():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def edition(db):
    source = Source(code="BG", title_en="Bhagavad Gita", aliases=["BG"], period="ancient")
    source.area = AREA
    db.add(source)
    db.flush()
    edition = Edition(source_id=source.id, code="BG-SAMPLE", title="Sample")
    db.add(edition)
    db.flush()
    return edition


@pytest.fixture
def imported(client, db, edition, data):
    dev = login_as(client, make_user(db, "developer", totp=True))
    response = client.post("/api/v1/texts/import", json=data, headers=dev)
    assert response.status_code == 200, response.text


def _login(client, db, role, area=AREA):
    return login_as(client, make_user(db, role, area=area, totp=True))


def _item(db, ref="BG 2.47"):
    passage = db.execute(select(Passage).where(Passage.ref == ref)).scalar_one()
    item = db.execute(
        select(ReviewItem).where(
            ReviewItem.item_type == "passage", ReviewItem.item_id == passage.item_id
        )
    ).scalar_one()
    return passage, item


def _decide(client, headers, item, decision, note=None):
    return client.post(
        f"/api/v1/review/{item.id}/decision",
        json={"decision": decision, "note": note},
        headers=headers,
    )


def test_import_opens_review_items(db, imported):
    items = db.execute(select(ReviewItem)).scalars().all()
    assert len(items) == 6
    assert {i.item_type for i in items} == {"passage", "translation"}
    assert {i.status for i in items} == {"open"}
    assert {i.area for i in items} == {AREA}
    assert {(i.risk, i.required_approvals, i.version) for i in items} == {("normal", 1, 1)}
    assert all(i.author_id is not None for i in items)


def test_reviewer_approves_passage(client, db, imported):
    passage, item = _item(db)
    headers = _login(client, db, "reviewer")
    response = _decide(client, headers, item, "approve", "Looks right.")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    db.refresh(passage)
    assert passage.status == "approved"
    row = db.execute(select(Approval)).scalar_one()
    assert (row.decision, row.role, row.note) == ("approve", "reviewer", "Looks right.")
    actions = [a.action for a in db.execute(select(AuditEntry)).scalars()]
    assert "review.approve" in actions


def test_reviewer_approves_translation(client, db, imported):
    translation = db.execute(select(Translation)).scalars().first()
    item = db.execute(
        select(ReviewItem).where(ReviewItem.item_id == translation.item_id)
    ).scalar_one()
    headers = _login(client, db, "reviewer")
    assert _decide(client, headers, item, "approve").status_code == 200
    db.refresh(translation)
    assert translation.status == "approved"


def test_author_cannot_approve(client, db, imported):
    passage, _ = _item(db)
    reviewer = make_user(db, "reviewer", area=AREA, totp=True)
    headers = login_as(client, reviewer)
    edit = client.put(f"/api/v1/passages/{passage.item_id}", json={"padas": ["अ"]}, headers=headers)
    assert edit.status_code == 200, edit.text
    item = db.execute(
        select(ReviewItem).where(ReviewItem.item_id == passage.item_id, ReviewItem.version == 2)
    ).scalar_one()
    assert item.author_id == reviewer.id
    response = _decide(client, headers, item, "approve")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "author_cannot_approve"
    assert db.execute(select(Approval)).first() is None


def test_edit_version_does_not_change_old_version(client, db, imported):
    passage, old_item = _item(db)
    reviewer = _login(client, db, "reviewer")
    client.put(f"/api/v1/passages/{passage.item_id}", json={"padas": ["अ"]}, headers=reviewer)
    new_item = db.execute(
        select(ReviewItem).where(ReviewItem.item_id == passage.item_id, ReviewItem.version == 2)
    ).scalar_one()
    other = _login(client, db, "reviewer")
    assert _decide(client, other, new_item, "approve").status_code == 200
    db.refresh(passage)
    db.refresh(old_item)
    assert passage.status == "draft"
    assert old_item.status == "open"
    new_row = db.execute(
        select(Passage).where(Passage.item_id == passage.item_id, Passage.version == 2)
    ).scalar_one()
    assert new_row.status == "approved"


def test_high_risk_needs_expert(client, db, imported):
    passage, item = _item(db)
    first = _login(client, db, "reviewer")
    response = _decide(client, first, item, "ask_expert")
    assert response.status_code == 200
    assert response.json()["risk"] == "high"
    assert response.json()["required_approvals"] == 2
    assert _decide(client, first, item, "approve").json()["status"] == "open"
    second = _login(client, db, "reviewer")
    assert _decide(client, second, item, "approve").json()["status"] == "open"
    db.refresh(passage)
    assert passage.status == "draft"
    expert = _login(client, db, "expert")
    done = _decide(client, expert, item, "approve")
    assert done.json()["status"] == "approved"
    db.refresh(passage)
    assert passage.status == "approved"


def test_superadmin_is_not_the_expert(client, db, imported):
    _, item = _item(db)
    reviewer = _login(client, db, "reviewer")
    _decide(client, reviewer, item, "ask_expert")
    _decide(client, reviewer, item, "approve")
    admin = login_as(client, make_user(db, "superadmin", totp=True))
    assert _decide(client, admin, item, "approve").json()["status"] == "open"


def test_expert_in_other_area_does_not_count(client, db, imported):
    _, item = _item(db)
    reviewer = _login(client, db, "reviewer")
    _decide(client, reviewer, item, "ask_expert")
    _decide(client, reviewer, item, "approve")
    other = _login(client, db, "expert", area="mathematics")
    assert _decide(client, other, item, "approve").status_code == 403


def test_reject_sets_status(client, db, imported):
    passage, item = _item(db)
    headers = _login(client, db, "reviewer")
    response = _decide(client, headers, item, "reject", "Wrong text.")
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    db.refresh(passage)
    assert passage.status == "rejected"


def test_reject_after_one_of_two_approvals(client, db, imported):
    passage, item = _item(db)
    first = _login(client, db, "reviewer")
    _decide(client, first, item, "ask_expert")
    _decide(client, first, item, "approve")
    second = _login(client, db, "reviewer")
    assert _decide(client, second, item, "reject").json()["status"] == "rejected"
    db.refresh(passage)
    assert passage.status == "rejected"


def test_reviewer_wrong_area_forbidden(client, db, imported):
    _, item = _item(db)
    headers = _login(client, db, "reviewer", area="mathematics")
    response = _decide(client, headers, item, "approve")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


def test_reader_forbidden(client, db, imported):
    _, item = _item(db)
    headers = login_as(client, make_user(db, "reader"))
    assert _decide(client, headers, item, "approve").status_code == 403
    assert client.get("/api/v1/review", headers=headers).status_code == 403


def test_superadmin_approves_in_any_area(client, db, imported):
    passage, item = _item(db)
    headers = login_as(client, make_user(db, "superadmin", totp=True))
    assert _decide(client, headers, item, "approve").json()["status"] == "approved"


def test_same_approver_twice_gives_already_decided(client, db, imported):
    _, item = _item(db)
    first = _login(client, db, "reviewer")
    _decide(client, first, item, "ask_expert")
    assert _decide(client, first, item, "approve").status_code == 200
    again = _decide(client, first, item, "approve")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "already_decided"
    reject = _decide(client, first, item, "reject")
    assert reject.status_code == 409


def test_decision_on_closed_item_gives_not_open(client, db, imported):
    _, item = _item(db)
    first = _login(client, db, "reviewer")
    _decide(client, first, item, "approve")
    second = _login(client, db, "reviewer")
    response = _decide(client, second, item, "approve")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_open"


def test_add_detail_changes_nothing_and_repeats(client, db, imported):
    passage, item = _item(db)
    headers = _login(client, db, "reviewer")
    for note in ("First note.", "Second note."):
        response = _decide(client, headers, item, "add_detail", note)
        assert response.status_code == 200
        assert response.json()["status"] == "open"
        assert response.json()["risk"] == "normal"
    db.refresh(passage)
    assert passage.status == "draft"
    assert len(db.execute(select(Approval)).scalars().all()) == 2
    assert _decide(client, headers, item, "approve").status_code == 200


def test_decision_validation(client, db, imported):
    _, item = _item(db)
    headers = _login(client, db, "reviewer")
    assert _decide(client, headers, item, "publish").status_code == 422
    assert _decide(client, headers, item, "approve", "x" * 2001).status_code == 422


def test_unknown_item_gives_404(client, db, imported):
    headers = _login(client, db, "reviewer")
    missing = "00000000-0000-0000-0000-000000000000"
    r = client.post(
        f"/api/v1/review/{missing}/decision", json={"decision": "approve"}, headers=headers
    )
    assert r.status_code == 404
    assert client.get(f"/api/v1/review/{missing}", headers=headers).status_code == 404


def test_list_shows_text_first_with_filters(client, db, imported):
    headers = _login(client, db, "reviewer")
    items = client.get("/api/v1/review", headers=headers).json()
    assert len(items) == 6
    passage = next(i for i in items if i["item_type"] == "passage")
    assert set(passage["text"]) == {"ref", "padas", "text_dev", "iast"}
    translation = next(i for i in items if i["item_type"] == "translation")
    assert set(translation["text"]) == {"ref", "language", "translator", "text", "passage"}
    assert translation["text"]["ref"] in {"BG 2.47", "BG 2.20", "BG 4.7"}
    assert list(passage)[0] == "text"
    assert passage["approvals"] == []
    created = [i["created_at"] for i in items]
    assert created == sorted(created, reverse=True)
    assert client.get("/api/v1/review?area=mathematics", headers=headers).json() == []
    assert len(client.get(f"/api/v1/review?area={AREA}&status=open", headers=headers).json()) == 6
    assert client.get("/api/v1/review?status=approved", headers=headers).json() == []


def test_get_one_shows_approvals(client, db, imported):
    _, item = _item(db)
    headers = _login(client, db, "reviewer")
    _decide(client, headers, item, "add_detail", "A note.")
    body = client.get(f"/api/v1/review/{item.id}", headers=headers).json()
    assert body["id"] == str(item.id)
    assert body["text"]["ref"] == "BG 2.47"
    assert [a["decision"] for a in body["approvals"]] == ["add_detail"]
    assert body["approvals"][0]["note"] == "A note."
    assert body["approvals"][0]["role"] == "reviewer"


@pytest.mark.parametrize("role", ["reviewer", "expert"])
def test_a_role_without_an_area_gives_no_approval(client, db, imported, role):
    """An old row can have no area. It must not give the right to decide in all the areas."""
    _, item = _item(db)
    response = _decide(client, _login(client, db, role, area=None), item, "approve")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert db.execute(select(Approval)).first() is None


def test_decide_reads_the_current_status(db, imported):
    """An old object in the session must not hide the change of a different request."""
    _, item = _item(db)
    reviewer = make_user(db, "reviewer", area=AREA, totp=True)
    db.execute(text("UPDATE review_items SET status = 'rejected' WHERE id = :id"), {"id": item.id})
    assert item.status == "open"
    with pytest.raises(AppError) as error:
        decide(db, item.id, reviewer, "approve", None)
    assert error.value.code == "not_open"


def test_superadmin_with_expert_role_counts_as_expert(client, db, imported):
    from app.modules.auth.models import UserRole

    passage, item = _item(db)
    reviewer = _login(client, db, "reviewer")
    _decide(client, reviewer, item, "ask_expert")
    assert _decide(client, reviewer, item, "approve").json()["status"] == "open"
    both = make_user(db, "superadmin", totp=True)
    db.add(UserRole(user_id=both.id, role="expert", area=AREA))
    db.flush()
    headers = login_as(client, both)
    assert _decide(client, headers, item, "approve").json()["status"] == "approved"
    db.refresh(passage)
    assert passage.status == "approved"


def _translation_item(db, passage):
    translation = db.execute(
        select(Translation).where(Translation.passage_item_id == passage.item_id)
    ).scalar_one()
    return db.execute(
        select(ReviewItem).where(ReviewItem.item_id == translation.item_id)
    ).scalar_one()


def _add_versions(db, first, statuses):
    """Set the status of version 1, and add one version for each other status."""
    first.status = statuses[0]
    for version, status in enumerate(statuses[1:], start=2):
        db.add(
            Passage(
                item_id=first.item_id,
                edition_id=first.edition_id,
                ref=f"BG 2.47 v{version}",
                padas=["अ"],
                text_dev=f"पाठ {version}",
                iast=f"pāṭha {version}",
                key_slp1="a",
                status=status,
                version=version,
            )
        )
    db.flush()


@pytest.mark.parametrize(
    ("statuses", "shown"),
    [
        (["replaced", "released", "rejected", "draft"], 2),
        (["approved", "draft", "rejected"], 2),
        (["rejected", "rejected"], 2),
        (["draft"], 1),
    ],
)
def test_translation_shows_its_verse(client, db, imported, statuses, shown):
    passage, _ = _item(db)
    item = _translation_item(db, passage)
    _add_versions(db, passage, statuses)
    row = db.execute(
        select(Passage).where(Passage.item_id == passage.item_id, Passage.version == shown)
    ).scalar_one()
    headers = _login(client, db, "reviewer")
    text = client.get(f"/api/v1/review/{item.id}", headers=headers).json()["text"]
    assert text["ref"] == row.ref
    assert text["passage"] == {
        "text_dev": row.text_dev,
        "iast": row.iast,
        "version": shown,
        "status": row.status,
        "edition_code": "BG-SAMPLE",
    }


def test_translation_without_a_verse_gives_null(client, db, imported):
    passage, _ = _item(db)
    item = _translation_item(db, passage)
    db.execute(delete(Passage).where(Passage.item_id == passage.item_id))
    headers = _login(client, db, "reviewer")
    text = client.get(f"/api/v1/review/{item.id}", headers=headers).json()["text"]
    assert text["ref"] is None
    assert text["passage"] is None


def test_list_and_decision_also_show_the_verse(client, db, imported):
    passage, _ = _item(db)
    item = _translation_item(db, passage)
    headers = _login(client, db, "reviewer")
    detail = client.get(f"/api/v1/review/{item.id}", headers=headers).json()
    listed = client.get("/api/v1/review", headers=headers).json()
    assert next(i for i in listed if i["id"] == str(item.id))["text"] == detail["text"]
    answer = _decide(client, headers, item, "add_detail", "A note.").json()
    assert answer["text"]["passage"]["text_dev"] == passage.text_dev


def test_the_list_does_not_need_a_query_for_each_item(client, db, imported):
    """m47: a list can have 200 items. Each text type and the decisions need one query."""
    _, item = _item(db)
    headers = _login(client, db, "reviewer")
    for note in ("first", "second"):
        _decide(client, headers, item, "add_detail", note)
    statements = []

    def count(conn, cursor, statement, *rest):
        if any(f"FROM {name}" in statement for name in ("passages", "translations", "approvals")):
            statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", count)
    try:
        items = client.get("/api/v1/review", headers=headers).json()
    finally:
        event.remove(connection, "before_cursor_execute", count)
    assert len(items) == 6
    # The decisions, the decisions of the reader, the verses to review, the translations, and the
    # verses of the translations.
    assert len(statements) == 5
    for one in items:
        assert one == client.get(f"/api/v1/review/{one['id']}", headers=headers).json()
    notes = {one["id"]: [a["note"] for a in one["approvals"]] for one in items}
    assert notes.pop(str(item.id)) == ["first", "second"]
    assert list(notes.values()) == [[]] * 5


def test_a_decision_reads_the_roles_of_the_approver_one_time(db, imported):
    """m46: the service gets the roles with one query, also for the superadmin test."""
    _, item = _item(db)
    reviewer = make_user(db, "reviewer", area=AREA, totp=True)
    statements = []

    def count(conn, cursor, statement, *rest):
        if "FROM user_roles" in statement:
            statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", count)
    try:
        decide(db, item.id, reviewer, "add_detail", None)
    finally:
        event.remove(connection, "before_cursor_execute", count)
    assert len(statements) == 1


def test_two_parallel_decisions_give_one_approval(engine, monkeypatch):
    """m49: the second decision waits for the first. It then sees that the item is closed."""
    import threading
    import uuid

    from sqlalchemy.orm import Session

    from app.modules.auth.models import User
    from app.modules.review import service
    from app.modules.review.service import open_item

    monkeypatch.setattr(service, "record", lambda *args, **kwargs: None)
    code = f"PT{uuid.uuid4().hex[:8]}"
    with Session(engine) as setup:
        source = Source(code=code, title_en="Parallel test", aliases=[code], period="ancient")
        source.area = AREA
        setup.add(source)
        setup.flush()
        edition = Edition(source_id=source.id, code=f"{code}-E", title="Parallel test")
        setup.add(edition)
        author = make_user(setup, "developer", area=AREA)
        reviewers = [make_user(setup, "reviewer", area=AREA) for _ in range(2)]
        passage = Passage(
            item_id=uuid.uuid4(),
            edition_id=edition.id,
            ref=f"{code} 1.1",
            padas=["अ"],
            text_dev="अ",
            iast="a",
            key_slp1="a",
            status="draft",
            version=1,
            created_by=author.id,
        )
        setup.add(passage)
        setup.flush()
        item = open_item(
            setup,
            item_type="passage",
            item_id=passage.item_id,
            version=1,
            area=AREA,
            author_id=author.id,
        )
        ids = (source.id, edition.id, author.id, [r.id for r in reviewers], passage.id, item.id)
        setup.commit()
    source_id, edition_id, author_id, reviewer_ids, passage_id, item_id = ids
    answers = []
    try:
        with Session(engine) as first, Session(engine) as second:

            def decide_second():
                try:
                    decide(second, item_id, second.get(User, reviewer_ids[1]), "approve", None)
                    answers.append("decided")
                except AppError as error:
                    answers.append(error.code)

            decide(first, item_id, first.get(User, reviewer_ids[0]), "approve", None)
            thread = threading.Thread(target=decide_second)
            thread.start()
            thread.join(0.5)
            assert thread.is_alive(), "The second decision must wait for the lock of the first."
            first.commit()
            thread.join(10)
            assert answers == ["not_open"]
            second.rollback()
        with Session(engine) as check:
            query = select(Approval).where(Approval.review_item_id == item_id)
            assert [a.approver_id for a in check.scalars(query)] == [reviewer_ids[0]]
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(Approval).where(Approval.review_item_id == item_id))
            cleanup.execute(delete(ReviewItem).where(ReviewItem.id == item_id))
            cleanup.execute(delete(Passage).where(Passage.id == passage_id))
            cleanup.execute(delete(Edition).where(Edition.id == edition_id))
            cleanup.execute(delete(Source).where(Source.id == source_id))
            for user_id in (author_id, *reviewer_ids):
                cleanup.execute(delete(User).where(User.id == user_id))
            cleanup.commit()


def test_an_unknown_filter_gives_422(client, db, imported):
    headers = _login(client, db, "reviewer")
    for query in ("status=released", "status=", "area=cooking"):
        assert client.get(f"/api/v1/review?{query}", headers=headers).status_code == 422, query
    for status in ("open", "approved", "rejected"):
        assert client.get(f"/api/v1/review?status={status}", headers=headers).status_code == 200
