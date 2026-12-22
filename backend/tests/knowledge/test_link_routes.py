# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
import uuid

import pytest
from sqlalchemy import select

from app.modules.audit.models import AuditEntry
from app.modules.review.models import ReviewItem
from app.modules.review.service import authors, decide
from tests.conftest import login_as, make_user
from tests.knowledge.test_items import author, expert, make, releaser, reviewer
from tests.knowledge.test_links import link_review, people, public_link_ids, publish, words


def body(words, **fields):
    return {
        "from_item_id": str(words[0].item_id),
        "to_item_id": str(words[1].item_id),
        "type": "mentions",
        **fields,
    }


def post(client, headers, data, item_id=None):
    url = "/api/v1/links" + (f"/{item_id}/versions" if item_id else "")
    return client.post(url, json=data, headers=headers)


def refused(response):
    return response.status_code, response.json()["error"]["code"]


@pytest.fixture
def headers(client, author):
    return login_as(client, author)


def test_the_route_makes_a_link_with_a_review(client, db, headers, words):
    response = post(client, headers, body(words, weight=0.5))
    assert response.status_code == 201, response.text
    made = response.json()
    assert (made["version"], made["status"], made["weight"]) == (1, "draft", 0.5)
    item = db.execute(select(ReviewItem).where(ReviewItem.item_type == "link")).scalar_one()
    assert str(item.item_id) == made["item_id"]


@pytest.mark.parametrize("role", ["reader", "reviewer", "expert"])
def test_only_a_writer_role_makes_a_link(client, db, words, role):
    user = make_user(db, role, area="gita_yoga", totp=role != "reader")
    assert post(client, login_as(client, user), body(words)).status_code == 403


def test_the_route_refuses_wrong_ends_and_evidence(client, db, author, headers, words):
    personal = make(db, author, type="word", library="personal")
    for end in (str(uuid.uuid4()), str(personal.item_id)):
        response = post(client, headers, body(words, to_item_id=end))
        assert refused(response) == (404, "not_found")
    same = body(words, to_item_id=str(words[0].item_id))
    assert refused(post(client, headers, same)) == (422, "invalid_data")
    unreleased = body(words, evidence_passage_id=str(uuid.uuid4()))
    assert refused(post(client, headers, unreleased)) == (422, "passage_not_released")


def test_the_same_link_cannot_exist_two_times(client, db, headers, words, people):
    first = post(client, headers, body(words)).json()
    assert refused(post(client, headers, body(words))) == (409, "link_exists")
    # A different type or direction is a different link.
    assert post(client, headers, body(words, type="supports")).status_code == 201
    reverse = body(words[::-1])
    assert post(client, headers, reverse).status_code == 201
    review = db.execute(
        select(ReviewItem).where(ReviewItem.item_id == uuid.UUID(first["item_id"]))
    ).scalar_one()
    decide(db, review.id, people[0], "reject", None)
    assert post(client, headers, body(words)).status_code == 201


def test_a_new_version_replaces_the_open_draft(client, db, author, headers, words):
    first = post(client, headers, body(words)).json()
    data = body(words, weight=0.2, base_version=1, reason="Wrong weight")
    response = post(client, headers, data, first["item_id"])
    assert response.status_code == 201, response.text
    assert (response.json()["version"], response.json()["weight"]) == (2, 0.2)
    query = select(ReviewItem.version, ReviewItem.status).where(ReviewItem.item_type == "link")
    assert sorted(db.execute(query).all()) == [(1, "replaced"), (2, "open")]
    reasons = select(AuditEntry.reason).where(
        AuditEntry.action == "knowledge.link_version", AuditEntry.target_id == first["item_id"]
    )
    assert db.execute(reasons).scalars().all() == ["Wrong weight"]
    assert refused(post(client, headers, data, first["item_id"])) == (409, "stale_version")
    missing = post(client, headers, data, uuid.uuid4())
    assert refused(missing) == (404, "not_found")
    for wrong in ({"base_version": 2}, {"base_version": 2, "reason": "  "}):
        response = post(client, headers, body(words, **wrong), first["item_id"])
        assert response.status_code == 422


def test_a_new_version_cannot_be_a_copy_of_a_different_link(client, headers, words):
    post(client, headers, body(words))
    other = post(client, headers, body(words, type="supports")).json()
    data = body(words, base_version=1, reason="Change the type")
    assert refused(post(client, headers, data, other["item_id"])) == (409, "link_exists")


def test_a_released_link_gets_a_new_version_and_the_author_of_a_draft_stays_one(
    client, db, author, headers, words, people
):
    from app.modules.knowledge.links import new_link_version
    from app.modules.knowledge.models import Link

    first = post(client, headers, body(words)).json()
    row = db.execute(select(Link).where(Link.item_id == uuid.UUID(first["item_id"]))).scalar_one()
    publish(db, [*words, row], people)
    ends = {"from_item_id": words[0].item_id, "to_item_id": words[1].item_id}
    second = new_link_version(db, row.item_id, 1, author, "Change", type="supports", **ends)
    # The released version stays public until the new version has a release.
    assert (second.version, row.status) == (2, "released")
    assert public_link_ids(db) == [row.item_id]
    other = make_user(db, "developer", totp=True)
    third = new_link_version(db, row.item_id, 2, other, "Again", type="supports", **ends)
    assert authors(db, _review(db, third)) == {author.id, other.id}


def _review(db, link):
    return db.execute(
        select(ReviewItem).where(
            ReviewItem.item_id == link.item_id, ReviewItem.version == link.version
        )
    ).scalar_one()


def test_staff_see_the_links_of_an_item(client, db, author, headers, words):
    made = post(client, headers, body(words)).json()
    for word in words:
        shown = client.get(f"/api/v1/knowledge/{word.code}").json()
        assert [link["item_id"] for link in shown["links"]] == [made["item_id"]]
    third = make(db, author, type="word")
    assert client.get(f"/api/v1/knowledge/{third.code}").json()["links"] == []
