"""Commentaries: import, review, and release."""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.errors import AppError
from app.modules.jobs.models import Job
from app.modules.register.models import Edition, Source
from app.modules.releases.service import (
    create_release,
    public_commentaries,
    public_passages,
    verify_all_releases,
)
from app.modules.review.models import ReviewItem
from app.modules.review.service import decide
from app.modules.search.normalize import text_key
from app.modules.texts.importer import import_texts
from app.modules.texts.models import Commentary, Passage, Translation
from tests.conftest import login_as, make_user

AREA = "gita_yoga"
NOTE = {
    "ref": "BG 2.47",
    "commentator": "Śaṅkara",
    "school": "Advaita Vedānta",
    "language": "sa",
    "text": "तव च कर्मणि एव अधिकारः न ज्ञाननिष्ठायाम् ।",
}


@pytest.fixture
def edition(db):
    source = Source(code="BG", title_en="Bhagavad Gita", period="ancient", area=AREA)
    db.add(source)
    db.flush()
    edition = Edition(source_id=source.id, code="BG-SAMPLE", title="Sample")
    db.add(edition)
    db.flush()
    return edition


@pytest.fixture
def author(db):
    return make_user(db, "developer", totp=True)


@pytest.fixture
def reviewer(db):
    return make_user(db, "reviewer", area=AREA, totp=True)


@pytest.fixture
def releaser(db):
    return make_user(db, "superadmin", totp=True)


def _data(**changes):
    return {
        "edition_code": "BG-SAMPLE",
        "area": AREA,
        "passages": [{"ref": "BG 2.47", "chapter": 2, "verse": 47, "padas": ["कर्मण्येवाधिकारस्ते ॥"]}],
        "commentaries": [NOTE | changes],
    }


@pytest.fixture
def rows(db, edition, author):
    """Import one passage and its commentary."""
    import_texts(db, _data(), author, "developer")
    return db.execute(select(Passage)).scalar_one(), db.execute(select(Commentary)).scalar_one()


def _item(db, row):
    return db.execute(select(ReviewItem).where(ReviewItem.item_id == row.item_id)).scalar_one()


def _approve(db, approver, *rows):
    for row in rows:
        decide(db, _item(db, row).id, approver, "approve", None)


def _ref(row):
    item_type = "passage" if isinstance(row, Passage) else "commentary"
    return (item_type, row.item_id, row.version)


def _embed_jobs(db):
    return list(db.execute(select(Job.payload).where(Job.type == "embed_items")).scalars())


def _public_ids(db):
    return [row.item_id for row in db.execute(public_commentaries(db)).scalars()]


def test_commentary_import_goes_to_review(client, db, edition, author, reviewer):
    headers = login_as(client, author)
    response = client.post("/api/v1/texts/import", json=_data(), headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"passages": 1, "translations": 0, "commentaries": 1}
    passage = db.execute(select(Passage)).scalar_one()
    row = db.execute(select(Commentary)).scalar_one()
    assert {key: getattr(row, key) for key in NOTE if key != "ref"} == {
        key: value for key, value in NOTE.items() if key != "ref"
    }
    assert (row.passage_item_id, row.created_by) == (passage.item_id, author.id)
    assert (row.status, row.version, row.key_norm) == ("draft", 1, text_key(NOTE["text"]))
    item = _item(db, row)
    assert (item.item_type, item.status, item.area) == ("commentary", "open", AREA)

    headers = login_as(client, reviewer)
    shown = client.get(f"/api/v1/review/{item.id}", headers=headers).json()
    assert shown["item_type"] == "commentary"
    verse = shown["text"].pop("passage")
    assert (verse["text_dev"], verse["edition_code"]) == ("कर्मण्येवाधिकारस्ते ॥", "BG-SAMPLE")
    assert shown["text"] == NOTE
    response = client.post(
        f"/api/v1/review/{item.id}/decision", json={"decision": "approve"}, headers=headers
    )
    assert response.status_code == 200, response.text
    db.refresh(row)
    assert row.status == "approved"


def test_a_commentary_can_use_a_passage_that_exists(db, edition, author):
    import_texts(db, _data(), author, "developer")
    more = _data(commentator="Rāmānuja") | {"passages": []}
    assert import_texts(db, more, author, "developer").commentaries == 1
    assert len(set(db.execute(select(Commentary.passage_item_id)).scalars())) == 1


def test_a_commentary_with_an_unknown_ref_imports_nothing(client, db, edition, author):
    headers = login_as(client, author)
    response = client.post("/api/v1/texts/import", json=_data(ref="BG 9.9"), headers=headers)
    assert (response.status_code, response.json()["ref"]) == (422, "BG 9.9")
    assert response.json()["error"]["code"] == "unknown_ref"
    assert db.execute(select(Passage)).all() == []


@pytest.mark.parametrize("field", ["ref", "commentator", "school", "language", "text"])
def test_each_commentary_field_is_mandatory(client, edition, author, field):
    headers = login_as(client, author)
    data = _data()
    del data["commentaries"][0][field]
    for body in (data, _data(**{field: " "})):
        response = client.post("/api/v1/texts/import", json=body, headers=headers)
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["commentaries", 0, field]


def test_commentary_release_needs_passage(client, db, rows, reviewer, releaser):
    passage, commentary = rows
    _approve(db, reviewer, passage, commentary)
    headers = login_as(client, releaser)
    candidates = client.get("/api/v1/releases/candidates", headers=headers).json()
    assert [(c["type"], c["ref"]) for c in candidates] == [
        ("passage", "BG 2.47"),
        ("commentary", "BG 2.47"),
    ]
    items = [
        {"type": kind, "item_id": str(row.item_id), "version": 1}
        for kind, row in (("passage", passage), ("commentary", commentary))
    ]
    alone = client.post("/api/v1/releases", json={"items": items[1:]}, headers=headers)
    assert alone.status_code == 409
    assert alone.json()["error"]["code"] == "passage_not_released"
    assert _public_ids(db) == []
    both = client.post("/api/v1/releases", json={"items": items}, headers=headers)
    assert both.status_code == 201, both.text
    assert _public_ids(db) == [commentary.item_id]
    db.expire_all()
    assert verify_all_releases(db) == []


def test_a_commentary_is_released_after_its_passage(db, rows, reviewer, releaser):
    passage, commentary = rows
    _approve(db, reviewer, passage, commentary)
    create_release(db, [_ref(passage)], releaser, None)
    second = create_release(db, [_ref(commentary)], releaser, None)
    assert (commentary.status, commentary.release_id) == ("released", second.id)
    # No code reads the embedding of a commentary. So the second release has no job.
    assert _embed_jobs(db) == [{"items": [["passage", str(passage.item_id), 1]]}]


def test_the_embedding_job_has_no_commentary(db, edition, author, reviewer, releaser):
    """A long commentary must not stop the embeddings of the passages in its release."""
    data = _data()
    data["translations"] = [{"ref": "BG 2.47", "language": "en", "translator": "A", "text": "Act."}]
    import_texts(db, data, author, "developer")
    passage = db.execute(select(Passage)).scalar_one()
    translation = db.execute(select(Translation)).scalar_one()
    commentary = db.execute(select(Commentary)).scalar_one()
    _approve(db, reviewer, passage, translation, commentary)
    note = ("translation", translation.item_id, 1)
    create_release(db, [_ref(commentary), note, _ref(passage)], releaser, None)
    assert commentary.status == "released"
    (job,) = _embed_jobs(db)
    assert sorted(job["items"]) == [
        ["passage", str(passage.item_id), 1],
        ["translation", str(translation.item_id), 1],
    ]


def test_the_author_or_an_approver_cannot_release_a_commentary(db, rows, releaser):
    passage, commentary = rows
    _approve(db, releaser, passage, commentary)
    with pytest.raises(AppError) as error:
        create_release(db, [_ref(passage), _ref(commentary)], releaser, None)
    assert error.value.code == "releaser_not_independent"


@pytest.mark.parametrize("column", ["commentator", "school", "language", "text"])
def test_tampered_commentary_is_not_public(db, rows, reviewer, releaser, column):
    passage, commentary = rows
    _approve(db, reviewer, passage, commentary)
    create_release(db, [_ref(passage)], releaser, None)
    release = create_release(db, [_ref(commentary)], releaser, None)
    db.execute(text(f"UPDATE commentaries SET {column} = 'x'"))
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert _public_ids(db) == []
    # The passage has its own release. So it stays public.
    assert len(db.execute(public_passages(db)).all()) == 1


def test_a_commentary_on_a_different_verse_is_not_public(db, rows, author, reviewer, releaser):
    """The signature has the reference of the verse."""
    passage, commentary = rows
    data = _data() | {"commentaries": []}
    data["passages"][0] |= {"ref": "BG 2.48", "verse": 48}
    import_texts(db, data, author, "developer")
    other = db.execute(select(Passage).where(Passage.ref == "BG 2.48")).scalar_one()
    _approve(db, reviewer, passage, other, commentary)
    create_release(db, [_ref(passage), _ref(other)], releaser, None)
    release = create_release(db, [_ref(commentary)], releaser, None)
    commentary.passage_item_id = other.item_id
    db.flush()
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert _public_ids(db) == []


def test_a_commentary_without_its_public_passage_is_not_public(db, rows, reviewer, releaser):
    passage, commentary = rows
    _approve(db, reviewer, passage, commentary)
    create_release(db, [_ref(passage)], releaser, None)
    create_release(db, [_ref(commentary)], releaser, None)
    assert _public_ids(db) == [commentary.item_id]
    passage.status = "replaced"
    db.flush()
    assert _public_ids(db) == []


def test_a_commentary_row_outside_the_manifest_invalidates_the_release(
    db, rows, reviewer, releaser
):
    passage, commentary = rows
    _approve(db, reviewer, passage)
    release = create_release(db, [_ref(passage)], releaser, None)
    commentary.status, commentary.release_id = "released", release.id
    db.flush()
    db.expire_all()
    assert verify_all_releases(db) == [release.id]
    assert _public_ids(db) == []


def test_the_database_permits_one_released_version(db, rows):
    _, commentary = rows
    copy = "item_id, passage_item_id, language, commentator, school, text, key_norm, status"
    db.execute(text("UPDATE commentaries SET status = 'released'"))
    with pytest.raises(IntegrityError, match="commentaries_one_released_idx"):
        with db.begin_nested():
            db.execute(
                text(
                    f"INSERT INTO commentaries (id, version, {copy}) SELECT :id, 2, {copy}"
                    " FROM commentaries"
                ),
                {"id": uuid.uuid4()},
            )
