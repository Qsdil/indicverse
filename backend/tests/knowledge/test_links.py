# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
import uuid

import pytest
from sqlalchemy import event, select, text

from app.modules.audit.models import AuditEntry
from app.modules.knowledge.links import create_link, evidence_state, evidence_states, public_links
from app.modules.knowledge.service import new_version
from app.modules.releases.service import create_release, list_candidates, verify_all_releases
from app.modules.review.models import ReviewItem
from app.modules.review.service import decide, list_items
from app.modules.texts.models import Passage
from tests.conftest import login_as
from tests.knowledge.test_items import (  # pytest fixtures
    AREA,
    author,
    error_code,
    expert,
    make,
    passage,
    published,
    releaser,
    reviewer,
    rule_data,
)


def link_review(db, link):
    return db.execute(
        select(ReviewItem).where(ReviewItem.item_type == "link", ReviewItem.item_id == link.item_id)
    ).scalar_one()


def publish(db, rows, author_reviewer_expert_releaser):
    """Approve and release nodes and links in one release."""
    reviewer, expert, releaser = author_reviewer_expert_releaser
    refs = []
    for row in rows:
        kind = "link" if hasattr(row, "from_item_id") else "node"
        item = db.execute(
            select(ReviewItem).where(
                ReviewItem.item_type == kind, ReviewItem.item_id == row.item_id
            )
        ).scalar_one()
        for approver in (reviewer, expert)[: item.required_approvals]:
            decide(db, item.id, approver, "approve", None)
        if item.status != "approved":
            decide(db, item.id, expert, "approve", None)
        refs.append((kind, row.item_id, row.version))
    return create_release(db, refs, releaser, None)


@pytest.fixture
def people(reviewer, expert, releaser):
    return reviewer, expert, releaser


@pytest.fixture
def words(db, author):
    return [make(db, author, type="word") for _ in range(2)]


def link(db, actor, start, end, type="mentions", **fields):
    return create_link(
        db, from_item_id=start.item_id, to_item_id=end.item_id, type=type, actor=actor, **fields
    )


def public_link_ids(db):
    return [row.item_id for row in db.execute(public_links(db)).scalars()]


def test_a_new_link_is_a_draft_with_a_review_and_an_audit_row(db, author, words):
    row = link(db, author, *words)
    assert (row.version, row.status, row.weight) == (1, "draft", 1.0)
    assert (row.origin_source, row.origin_version) == ("Not stated", "Not stated")
    item = link_review(db, row)
    assert (item.area, item.risk, item.required_approvals) == (AREA, "normal", 1)
    query = select(AuditEntry.action).where(AuditEntry.target_id == str(row.item_id))
    assert db.execute(query).scalars().all() == ["knowledge.link"]
    assert public_link_ids(db) == []


@pytest.mark.parametrize("rule_is_start", [True, False])
def test_a_link_of_a_high_risk_item_has_its_risk_and_area(db, author, rule_is_start):
    word = make(db, author, type="word", area="mathematics")
    rule = make(db, author, area="jyotisha")
    ends = (rule, word) if rule_is_start else (word, rule)
    item = link_review(db, link(db, author, *ends, type="supports"))
    assert (item.area, item.risk, item.required_approvals) == ("jyotisha", "high", 2)


def test_a_link_needs_two_different_shared_items(db, author, words):
    first, second = words
    personal = make(db, author, type="word", library="personal")
    for end in (personal, type("Missing", (), {"item_id": uuid.uuid4()})):
        assert error_code(lambda end=end: link(db, author, first, end)) == (404, "not_found")
    assert error_code(lambda: link(db, author, first, first)) == (422, "invalid_data")


@pytest.mark.parametrize(
    "fields",
    [
        {"type": "causes"},
        {"weight": 0},
        {"weight": 1.5},
        {"weight": float("nan")},
        {"origin_source": "  "},
        {"origin_version": "a\ud800"},
    ],
)
def test_a_link_with_a_wrong_field_is_refused(db, author, words, fields):
    assert error_code(lambda: link(db, author, *words, **fields)) == (422, "invalid_data")


def test_the_evidence_passage_of_a_link_must_be_released(db, author, words, passage):
    row = link(db, author, *words, evidence_passage_id=passage.item_id)
    assert row.evidence_passage_id == passage.item_id
    call = lambda: link(db, author, *words, evidence_passage_id=uuid.uuid4())  # noqa: E731
    assert error_code(call) == (422, "passage_not_released")


def test_a_released_link_is_public_and_the_author_is_independent(
    db,
    author,
    words,
    people,
):
    row = link(db, author, *words)
    assert error_code(lambda: decide(db, link_review(db, row).id, author, "approve", None)) == (
        403,
        "author_cannot_approve",
    )
    publish(db, [*words, row], people)
    assert row.status == "released"
    assert public_link_ids(db) == [row.item_id]
    assert verify_all_releases(db) == []


@pytest.mark.parametrize("end", [0, 1])
def test_a_link_of_a_node_that_is_not_public_is_not_public(db, author, words, people, end):
    row = link(db, author, *words)
    publish(db, [words[1 - end], row], people)
    assert row.status == "released"
    assert public_link_ids(db) == []


@pytest.mark.parametrize(
    "change",
    [
        "type = 'supports'",
        "from_item_id = gen_random_uuid()",
        "to_item_id = gen_random_uuid()",
        "weight = 0.5",
        "evidence_passage_id = gen_random_uuid()",
        "origin_source = 'X'",
        "origin_version = 'X'",
    ],
)
def test_the_signature_covers_each_field_of_a_link(db, author, words, people, change):
    row = link(db, author, *words)
    publish(db, [*words, row], people)
    db.execute(text(f"UPDATE links SET {change}"))
    assert len(verify_all_releases(db)) == 1
    assert public_link_ids(db) == []


def test_the_review_list_and_the_release_routes_accept_a_link(
    client,
    db,
    author,
    words,
    people,
):
    reviewer, _, releaser = people
    row = link(db, author, *words, weight=0.5)
    shown = list_items(db, "open", None, "link")[0]["text"]
    assert shown["text"] == f"{words[0].code} mentions {words[1].code}"
    assert (shown["weight"], shown["origin_source"], shown["passage"]) == (0.5, "Not stated", None)
    decide(db, link_review(db, row).id, reviewer, "approve", None)
    candidate = {"type": "link", "item_id": row.item_id, "version": 1, "ref": None}
    assert candidate in list_candidates(db)
    headers = login_as(client, releaser)
    body = {"items": [{"type": "link", "item_id": str(row.item_id), "version": 1}]}
    response = client.post("/api/v1/releases", json=body, headers=headers)
    assert response.status_code == 201, response.text
    assert client.get("/api/v1/review?item_type=link").status_code == 200


# Evidence groups


def draft_passage(db, released):
    row = Passage(
        edition_id=released.edition_id,
        ref="X 1.1",
        padas=["क"],
        text_dev="क",
        iast="ka",
        key_slp1="ka",
        status="draft",
    )
    db.add(row)
    db.flush()
    return row


def grouped(*groups):
    return rule_data(evidence_groups=[[str(p.item_id) for p in group] for group in groups])


def test_incomplete_group_gives_incomplete(db, author, people, passage):
    data = grouped([passage, draft_passage(db, passage)])
    rule = published(db, author, *people, data=data)
    assert evidence_state(db, rule.item_id) == "incomplete"


def test_one_complete_group_is_sufficient(db, author, people, passage):
    data = grouped([draft_passage(db, passage)], [passage])
    rule = published(db, author, *people, data=data)
    assert evidence_state(db, rule.item_id) == "complete"


def test_a_rule_with_no_group_or_no_release_is_incomplete(db, author, people, passage):
    assert evidence_state(db, published(db, author, *people).item_id) == "incomplete"
    assert evidence_state(db, make(db, author, data=grouped([passage])).item_id) == "incomplete"
    assert evidence_state(db, uuid.uuid4()) == "incomplete"


def test_a_claim_has_groups_and_the_released_version_counts(
    db,
    author,
    people,
    passage,
):
    data = {"evidence_groups": [[str(passage.item_id)]]}
    claim = published(db, author, *people, type="claim", data=data)
    new_version(db, claim.item_id, 1, {}, author, None)
    assert evidence_state(db, claim.item_id) == "complete"


@pytest.mark.parametrize(
    ("groups", "code"),
    [([[]], "invalid_data"), ([["x"]], "invalid_data"), ([[str(uuid.uuid4())]], "unknown_passage")],
)
def test_a_wrong_evidence_group_is_refused(db, author, groups, code):
    assert error_code(lambda: make(db, author, data=rule_data(evidence_groups=groups))) == (
        422,
        code,
    )


def test_the_signature_covers_the_evidence_groups(db, author, people, passage):
    draft = draft_passage(db, passage)
    rule = published(db, author, *people, data=grouped([draft]))
    db.execute(
        text(
            "UPDATE nodes SET data = jsonb_set(data, '{evidence_groups}',"
            " jsonb_build_array(jsonb_build_array(CAST(:id AS text))))"
        ),
        {"id": str(passage.item_id)},
    )
    assert len(verify_all_releases(db)) == 1
    assert evidence_state(db, rule.item_id) == "incomplete"


def test_the_states_of_many_rules_use_one_query(db, author, passage):
    rules = [make(db, author, data=grouped([passage])) for _ in range(3)]
    rules.append(make(db, author))
    statements = []

    def count(conn, cursor, statement, *rest):
        statements.append(statement)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", count)
    try:
        states = evidence_states(db, rules)
    finally:
        event.remove(connection, "before_cursor_execute", count)
    assert [states[rule.item_id] for rule in rules] == ["complete"] * 3 + ["incomplete"]
    assert len(statements) == 1
