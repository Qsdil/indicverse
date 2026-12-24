# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""The Rule Forge: a private temporary draft, the decision of an expert, and the store."""

import json
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import uvicorn
from sqlalchemy import func, select, text

from app.modules.audit.models import AuditEntry
from app.modules.engine.run import Problem, run_engine
from app.modules.engine.select import eligible_rules, select_rules
from app.modules.engine.situation import Facts
from app.modules.forge import service
from app.modules.forge.models import ForgeDraft, ForgeJudgement
from app.modules.knowledge.models import Node
from app.modules.llm.client import FakeLlm, LlmUnavailable, get_llm
from app.modules.releases.service import create_release, list_candidates
from app.modules.review.models import ReviewItem
from app.modules.review.service import decide
from app.modules.search.embed import EmbedError, FakeEmbedder
from app.modules.texts.models import Passage
from app.modules.texts.service import edit_passage
from tests.conftest import login_as, make_user
from tests.knowledge.test_items import (  # pytest fixtures
    AREA,
    approve,
    author,
    error_code,
    expert,
    make,
    passage,
    public_ids,
    published,
    release,
    releaser,
    reviewer,
    rule_data,
)
from tests.knowledge.test_links import link, people, publish

ANGER = {"what": {"text": "Anger comes from desire."}, "do": {"text": "Wait before you speak."}}
JUDGEMENT = "The verse tells that anger comes from desire."
QUESTIONS = ["Does the verse support this line?"]


@pytest.fixture
def owner(db):
    return make_user(db, "reader")


@pytest.fixture
def other(db, passage):
    """A second released passage."""
    query = select(Passage).where(Passage.status == "released", Passage.item_id != passage.item_id)
    return db.execute(query.limit(1)).scalar_one()


@pytest.fixture
def draft(db, owner, passage):
    """A temporary draft with a rule that a person wrote."""
    row = service.start_draft(db, owner, [passage.item_id], AREA)
    said = {"text": "Anger comes from desire.", "label": "TEXT"}
    rule = rule_data(**{**ANGER, "what": {**said, "passage_item_id": str(passage.item_id)}})
    return service.edit_draft(db, row, owner, label="Anger", rule=rule)


def text_line(item_id, words="Act."):
    return {"text": words, "label": "TEXT", "passage_item_id": str(item_id)}


def asked(db, draft, owner):
    return service.ask_expert(db, draft, owner, QUESTIONS)


def expert_approved(db, draft, owner, expert):
    asked(db, draft, owner)
    return service.expert_decision(db, draft, expert, True, None, draft.revision)


def judged(client, draft, headers, text=JUDGEMENT):
    url = f"/api/v1/forge/drafts/{draft.id}/judgement"
    return client.post(url, json={"judgement": text}, headers=headers)


def candidates(db, user):
    found = select_rules(
        db, "anger", {}, user_id=user.id, use_graph=False, embedder=FakeEmbedder()
    ).candidates
    return [candidate.item_id for candidate in found]


def nodes(db):
    return db.execute(select(Node)).scalars().all()


# The lines


def test_unsupported_line_becomes_inference(db, owner, passage, other):
    draft = service.start_draft(db, owner, [passage.item_id], AREA)
    unknown, good = uuid.uuid4(), text_line(passage.item_id)
    rule = rule_data(
        what=good,
        why=text_line(other.item_id),  # Released, but not in the draft.
        how=text_line(unknown),
        do={"text": "Act.", "label": "TEXT"},
        voice={"text": "Shankara says so.", "label": "COMMENTATOR"},
        when={"text": "Now.", "passage_item_id": str(unknown)},
        exception=text_line("not an id"),
    )
    service.edit_draft(db, draft, owner, rule=rule, claims=[good, text_line(unknown)])
    lines = {
        name: (line["label"], line["passage_item_id"])
        for name, line in draft.rule.items()
        if isinstance(line, dict)
    }
    assert lines["what"] == ("TEXT", str(passage.item_id))
    for name in ("why", "how", "do", "voice", "when", "exception"):
        assert lines[name] == ("INFERENCE", None)
    assert [claim["label"] for claim in draft.claims] == ["TEXT", "INFERENCE"]
    # The draft shows each change.
    changes = {change["line"]: change for change in draft.line_changes}
    assert changes.keys() == {"why", "how", "do", "voice", "when", "exception", "claims.2"}
    assert (changes["why"]["old_label"], changes["why"]["passage_item_id"]) == (
        "TEXT",
        str(other.item_id),
    )
    assert changes["voice"]["old_label"] == "COMMENTATOR"
    # A new text of the lines gives a new list.
    service.edit_draft(db, draft, owner, rule=rule_data(what=good), claims=[])
    assert draft.line_changes == []


def test_a_group_with_a_different_passage_is_not_evidence(db, owner, passage, other):
    data = rule_data(evidence_groups=[[str(passage.item_id)], [str(other.item_id)]])
    checked, changes = service.check_lines(db, data, [passage.item_id])
    assert checked["evidence_groups"] == [[str(passage.item_id)]]
    assert [(c.line, c.passage_item_id) for c in changes] == [
        ("evidence_groups", str(other.item_id))
    ]
    # Without a group, all the passages of the draft are necessary.
    draft = service.start_draft(db, owner, [passage.item_id, other.item_id], AREA)
    service.edit_draft(db, draft, owner, rule=rule_data())
    assert draft.rule["evidence_groups"] == [[str(passage.item_id), str(other.item_id)]]


def new_text(db, passage, author, people):
    """Release a new version of the passage, with a different text."""
    reviewer, _, releaser = people
    row = edit_passage(db, passage.item_id, ["नया पाठः"], author, "developer")
    query = select(ReviewItem).where(ReviewItem.item_id == row.item_id, ReviewItem.version == 2)
    decide(db, db.execute(query).scalar_one().id, reviewer, "approve", None)
    create_release(db, [("passage", row.item_id, row.version)], releaser, None)


def changed_lines(draft):
    return {change["line"] for change in draft.line_changes}


@pytest.fixture
def two_groups(db, draft, owner, passage, other):
    """A draft with a line and an evidence group for each of two passages."""
    draft.passage_item_ids = [passage.item_id, other.item_id]
    good, second = text_line(passage.item_id), text_line(other.item_id)
    groups = [[str(passage.item_id)], [str(other.item_id)]]
    rule = rule_data(what=good, why=second, evidence_groups=groups)
    return service.edit_draft(db, draft, owner, rule=rule)


def test_the_approval_needs_the_content_that_the_expert_read(
    db, two_groups, owner, expert, passage, other
):
    """Ruling K61, scenario A: a passage loses its release while the expert reads the draft."""
    draft = asked(db, two_groups, owner)
    read = draft.revision
    other.status = "stale"
    db.flush()
    service.expert_decision(db, draft, expert, True, "Good.", read)
    assert (draft.state, draft.expert_id, draft.expert_note) == ("expert_review", None, None)
    assert draft.revision == read + 1
    assert draft.rule["why"]["label"] == "INFERENCE"
    assert draft.rule["evidence_groups"] == [[str(passage.item_id)]]
    assert changed_lines(draft) == {"why", "evidence_groups", "passages"}
    # The audit log has no approval.
    query = select(AuditEntry.action).where(AuditEntry.target_id == str(draft.id))
    actions = db.execute(query.order_by(AuditEntry.id)).scalars().all()
    assert actions[-1] == "forge.content_changed" and "forge.expert_approve" not in actions
    call = lambda: service.expert_decision(db, draft, expert, True, None, read)  # noqa: E731
    assert error_code(call) == (409, "stale_version")
    # The expert reads the new content, and approves it.
    service.expert_decision(db, draft, expert, True, None, draft.revision)
    service.decide(db, draft, owner, "store", "personal")
    [node] = nodes(db)
    assert node.data["why"]["label"] == "INFERENCE"


@pytest.mark.parametrize("choice", ["store", "keep"])
def test_a_change_after_the_approval_stores_nothing(
    client, db, two_groups, owner, expert, other, choice
):
    """Ruling K61, scenario B: a passage loses its release after the approval."""
    draft = expert_approved(db, two_groups, owner, expert)
    revision = draft.revision
    other.status = "stale"
    db.flush()
    headers = login_as(client, owner)
    body = {"choice": choice, **({"library": "personal"} if choice == "store" else {})}
    url = f"/api/v1/forge/drafts/{draft.id}/decision"
    answer = client.post(url, json=body, headers=headers)
    assert answer.status_code == 200, answer.text
    # The owner sees the change. The draft needs the expert again.
    shown = answer.json()
    assert (shown["state"], shown["node_code"], shown["revision"]) == ("temp", None, revision + 1)
    lines = {change["line"] for change in shown["line_changes"]}
    assert lines == {"why", "evidence_groups", "passages"}
    db.expire_all()
    assert (draft.state, draft.expert_id, nodes(db)) == ("temp", None, [])
    assert draft.rule["why"]["label"] == "INFERENCE"
    store = lambda: service.decide(db, draft, owner, "store", "personal")  # noqa: E731
    assert error_code(store) == (409, "wrong_state")


def test_a_change_between_the_two_steps_of_the_store_stores_nothing(
    db, two_groups, owner, expert, other
):
    draft = expert_approved(db, two_groups, owner, expert)
    service.advance(db, draft, "user_approve", owner)
    other.status = "stale"
    db.flush()
    service.store(db, draft, owner, "personal")
    assert (draft.state, draft.expert_id, nodes(db)) == ("temp", None, [])


def test_a_new_text_of_a_passage_needs_the_expert_again(
    db, draft, owner, expert, author, people, passage
):
    """Ruling K61, scenario C: the id of the passage stays, but its text is different."""
    expert_approved(db, draft, owner, expert)
    new_text(db, passage, author, people)
    service.decide(db, draft, owner, "store", "personal")
    assert (draft.state, draft.expert_id, nodes(db)) == ("temp", None, [])
    assert draft.line_changes == [
        {"line": "passages", "old_label": None, "passage_item_id": str(passage.item_id)}
    ]
    # After a new approval, the owner can store the rule.
    expert_approved(db, draft, owner, expert)
    service.decide(db, draft, owner, "store", "personal")
    assert (draft.state, len(nodes(db))) == ("stored", 1)


@pytest.mark.parametrize("keep", [False, True])
def test_an_approval_from_a_page_with_an_old_text_is_refused(
    db, draft, owner, expert, author, people, passage, keep
):
    """Ruling K61: the draft goes through `temp` with no edit, and the passage has a new text."""
    asked(db, draft, owner)
    read = draft.revision
    service.advance(db, draft, "edit", owner)
    new_text(db, passage, author, people)
    if keep:
        service.advance(db, draft, "keep", owner)
    asked(db, draft, owner)
    call = lambda: service.expert_decision(db, draft, expert, True, None, read)  # noqa: E731
    assert error_code(call) == (409, "stale_version")
    assert (draft.state, draft.revision) == ("expert_review", read + 1)
    service.expert_decision(db, draft, expert, True, None, draft.revision)
    assert draft.state == "expert_approved"


def test_the_same_content_keeps_its_revision(db, draft, owner):
    asked(db, draft, owner)
    read = draft.revision
    service.advance(db, draft, "edit", owner)
    asked(db, draft, owner)
    assert draft.revision == read


def test_a_new_text_during_the_review_goes_back_to_the_expert(
    client, db, draft, owner, expert, author, people, passage
):
    asked(db, draft, owner)
    read = draft.revision
    new_text(db, passage, author, people)
    headers = login_as(client, expert)
    judged(client, draft, headers)
    url = f"/api/v1/forge/drafts/{draft.id}/expert-decision"
    first = client.post(url, json={"approve": True, "revision": read}, headers=headers)
    assert (first.status_code, first.json()["state"]) == (200, "expert_review")
    assert first.json()["passages"][0]["text"] == "नया पाठः"
    revision = first.json()["revision"]
    assert revision == read + 1
    second = client.post(url, json={"approve": True, "revision": revision}, headers=headers)
    assert (second.status_code, second.json()) == (200, None)
    db.expire_all()
    assert draft.state == "expert_approved"


def test_a_rule_with_no_released_passage_is_not_stored(db, draft, owner, expert, passage):
    passage.status = "stale"
    asked(db, draft, owner)
    service.expert_decision(db, draft, expert, True, None, draft.revision)
    # The engine cannot use a rule without evidence.
    call = lambda: service.decide(db, draft, owner, "store", "personal")  # noqa: E731
    assert error_code(call) == (409, "no_evidence")
    assert nodes(db) == []


# The draft is private


def test_draft_is_private(client, db, draft, owner, expert, releaser, author):
    url = f"/api/v1/forge/drafts/{draft.id}"
    for user in (make_user(db, "reader"), expert, releaser, author):
        headers = login_as(client, user)
        assert client.get(url).status_code == 404
        assert client.get("/api/v1/forge/drafts").json() == []
        assert (
            client.put(url, json={"label": "X", "revision": 1}, headers=headers).status_code == 404
        )
        body = {"choice": "reject"}
        assert client.post(f"{url}/decision", json=body, headers=headers).status_code == 404
    login_as(client, expert)
    assert client.get("/api/v1/forge/reviews").json() == []
    login_as(client, owner)
    assert client.get(url).json()["label"] == "Anger"
    assert [row["id"] for row in client.get("/api/v1/forge/drafts").json()] == [str(draft.id)]
    client.cookies.clear()
    assert client.get(url).status_code == 401


def test_only_an_expert_of_the_area_sees_a_draft_and_only_for_the_review(
    client, db, draft, owner, expert, reviewer
):
    url = f"/api/v1/forge/drafts/{draft.id}"
    asked(db, draft, owner)
    login_as(client, reviewer)
    assert client.get(url).status_code == 404
    assert client.get("/api/v1/forge/reviews").status_code == 403
    login_as(client, make_user(db, "expert", area="jyotisha", totp=True))
    assert client.get(url).status_code == 404
    assert client.get("/api/v1/forge/reviews").json() == []
    headers = login_as(client, expert)
    assert judged(client, draft, headers).status_code == 200
    [row] = client.get("/api/v1/forge/reviews").json()
    assert (row["id"], row["questions"]) == (str(draft.id), QUESTIONS)
    shown = client.get(url).json()
    assert shown["passages"][0]["text"] and shown["passages"][0]["translation"]
    # An expert decides, but does not change the draft.
    assert client.put(url, json={"label": "X", "revision": 1}, headers=headers).status_code == 403
    body = {"choice": "reject"}
    assert client.post(f"{url}/decision", json=body, headers=headers).status_code == 403
    body = {"approve": False, "note": "Add a condition.", "revision": row["revision"]}
    assert client.post(f"{url}/expert-decision", json=body, headers=headers).status_code == 200
    assert client.get(url).status_code == 404
    login_as(client, owner)
    shown = client.get(url).json()
    assert (shown["state"], shown["expert_note"]) == ("temp", "Add a condition.")


def test_the_audit_log_shows_no_content_of_a_draft(db, draft, owner, expert):
    expert_approved(db, draft, owner, expert)
    query = select(AuditEntry).where(AuditEntry.target_id == str(draft.id))
    rows = db.execute(query.order_by(AuditEntry.id)).scalars().all()
    assert [(row.action, row.actor_id) for row in rows] == [
        ("forge.start", owner.id),
        ("forge.ask_expert", owner.id),
        ("forge.expert_approve", expert.id),
    ]
    assert {row.reason for row in rows} == {None}


def test_the_delete_of_a_user_removes_the_drafts(db, draft, owner):
    db.execute(text("ALTER TABLE users DISABLE TRIGGER USER"))
    db.execute(text("DELETE FROM user_roles WHERE user_id = :id"), {"id": owner.id})
    db.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner.id})
    db.expire_all()
    assert db.execute(select(ForgeDraft)).first() is None


# A draft is not knowledge


def test_draft_is_never_in_an_answer(db, draft, owner, expert):
    """Ruling K36: before the store, a draft is not a node."""

    def answer(user):
        problem = Problem("I feel anger.", "en", Facts())
        found = run_engine(db, problem, user, llm=None, embedder=FakeEmbedder())
        return found.verdict, [rule["code"] for rule in found.rule_versions]

    assert answer(owner) == ("no_rule", [])
    asked(db, draft, owner)
    assert answer(owner) == answer(expert) == ("no_rule", [])
    assert (nodes(db), eligible_rules(db, owner.id)) == ([], {})
    service.expert_decision(db, draft, expert, True, None, draft.revision)
    assert (draft.state, nodes(db)) == ("expert_approved", [])
    assert answer(owner) == answer(expert) == ("no_rule", [])
    assert candidates(db, owner) == candidates(db, expert) == []
    service.decide(db, draft, owner, "store", "personal")
    [node] = nodes(db)
    assert answer(owner) == ("answered", [node.code])
    assert answer(expert) == ("no_rule", [])
    assert candidates(db, owner) == [node.item_id]
    assert candidates(db, expert) == []


def test_draft_cannot_support_another_rule(db, draft, owner, author):
    start = lambda: service.start_draft(db, owner, [draft.id], AREA)  # noqa: E731
    assert error_code(start) == (422, "passage_not_released")
    data = rule_data(evidence_groups=[[str(draft.id)]])
    assert error_code(lambda: make(db, author, data=data)) == (422, "unknown_passage")
    data = rule_data(what=text_line(draft.id))
    assert error_code(lambda: make(db, author, data=data)) == (422, "passage_not_released")
    node = make(db, author)
    draft.item_id = draft.id
    assert error_code(lambda: link(db, author, node, draft)) == (404, "not_found")


# The states


def test_high_risk_needs_expert_for_personal_store(db, draft, owner, expert):
    assert draft.rule["risk"] == "high"

    def store():
        return service.decide(db, draft, owner, "store", "personal")

    assert error_code(store) == (409, "wrong_state")
    asked(db, draft, owner)
    assert error_code(store) == (409, "wrong_state")
    assert nodes(db) == []
    # The owner cannot be the expert of the draft, also with the role.
    own = service.start_draft(db, expert, draft.passage_item_ids, AREA)
    service.edit_draft(db, own, expert, rule=draft.rule)
    asked(db, own, expert)
    call = lambda: service.expert_decision(db, own, expert, True, None, own.revision)  # noqa: E731
    assert error_code(call) == (403, "author_cannot_approve")

    service.expert_decision(db, draft, expert, True, "Good.", draft.revision)
    store()
    [node] = nodes(db)
    assert (draft.state, draft.node_code) == ("stored", node.code)
    assert (node.library, node.owner_id, node.type, node.label) == (
        "personal",
        owner.id,
        "rule",
        "Anger",
    )
    # The status of a personal rule shows the decision of the expert.
    assert node.status == "approved"
    assert db.execute(select(ReviewItem).where(ReviewItem.item_type == "node")).first() is None
    assert [row["type"] for row in list_candidates(db) if row["type"] == "node"] == []


def test_shared_store_needs_review_and_release(db, draft, owner, author, people, passage):
    reviewer, expert, releaser = people
    expert_approved(db, draft, owner, expert)
    # A reader has only a personal library.
    store = lambda: service.decide(db, draft, owner, "store", "shared")  # noqa: E731
    assert error_code(store) == (403, "forbidden")
    assert (draft.state, nodes(db)) == ("expert_approved", [])

    draft = service.start_draft(db, author, [passage.item_id], AREA)
    service.edit_draft(db, draft, author, rule=rule_data(**ANGER))
    expert_approved(db, draft, author, expert)
    service.decide(db, draft, author, "store", "shared")
    [node] = nodes(db)
    assert (node.library, node.status, node.owner_id) == ("shared", "draft", None)
    assert public_ids(db) == []
    # The approval of the draft is not an approval of the review.
    item = approve(db, node, expert)
    assert (item.risk, item.required_approvals, item.status) == ("high", 2, "open")
    assert error_code(lambda: release(db, node, releaser)) == (409, "not_approved")
    approve(db, node, reviewer)
    release(db, node, releaser)
    assert public_ids(db) == [node.id]
    assert candidates(db, make_user(db, "reader")) == [node.item_id]


def test_wrong_state_change(db, draft, owner, expert):
    wrong = (409, "wrong_state")

    def refused(*actions, actor):
        for action in actions:
            call = lambda action=action: service.advance(db, draft, action, actor)  # noqa: E731
            assert error_code(call) == wrong

    refused("user_approve", "store", actor=owner)
    refused("expert_approve", "expert_return", actor=expert)
    asked(db, draft, owner)
    refused("ask_expert", "user_approve", "store", actor=owner)
    call = lambda: service.edit_draft(db, draft, owner, label="X")  # noqa: E731
    assert error_code(call) == wrong
    service.advance(db, draft, "expert_approve", expert)
    refused("expert_approve", "expert_return", actor=expert)
    refused("ask_expert", "store", actor=owner)
    service.advance(db, draft, "user_approve", owner)
    assert draft.state == "user_approved"
    service.store(db, draft, owner, "personal")
    refused("ask_expert", "user_approve", "store", "edit", "keep", "reject", actor=owner)
    # Only the owner and an expert have an action.
    assert error_code(lambda: service.advance(db, draft, "edit", expert)) == (403, "forbidden")


def test_a_change_after_the_approval_needs_the_expert_again(db, draft, owner, expert):
    expert_approved(db, draft, owner, expert)
    first = draft.revision
    service.decide(db, draft, owner, "edit")
    assert (draft.state, draft.expert_id) == ("temp", None)
    service.edit_draft(db, draft, owner, rule=rule_data(do={"text": "Shout."}))
    asked(db, draft, owner)
    # The expert possibly saw only the old text.
    call = lambda: service.expert_decision(db, draft, expert, True, None, first)  # noqa: E731
    assert error_code(call) == (409, "stale_version")
    service.expert_decision(db, draft, expert, True, None, draft.revision)
    assert draft.state == "expert_approved"


def test_the_expert_gets_a_rule_and_a_question(db, owner, passage):
    draft = service.start_draft(db, owner, [passage.item_id], AREA)
    assert error_code(lambda: asked(db, draft, owner)) == (409, "no_rule")


def test_reject_removes_the_draft_and_keep_does_not(db, draft, owner, expert):
    expert_approved(db, draft, owner, expert)
    draft.expires_at = datetime.now(UTC) + timedelta(days=1)
    service.decide(db, draft, owner, "keep")
    assert draft.state == "expert_approved"
    assert draft.expires_at > datetime.now(UTC) + timedelta(days=29)
    service.decide(db, draft, owner, "reject")
    db.expire_all()
    assert db.execute(select(ForgeDraft)).first() is None
    query = select(AuditEntry.action).where(AuditEntry.action == "forge.reject")
    assert db.execute(query).scalar_one()


def test_a_user_has_at_most_50_open_drafts(db, owner, passage, draft, expert):
    for _ in range(service.MAX_OPEN - 1):
        last = service.start_draft(db, owner, [passage.item_id], AREA)
    start = lambda: service.start_draft(db, owner, [passage.item_id], AREA)  # noqa: E731
    assert error_code(start) == (409, "too_many_drafts")
    service.start_draft(db, make_user(db, "reader"), [passage.item_id], AREA)
    service.decide(db, last, owner, "reject")
    start()
    # A stored draft is not open.
    expert_approved(db, draft, owner, expert)
    service.decide(db, draft, owner, "store", "personal")
    start()


# The end of a draft


def test_expiry_after_30_days(client, db, draft, owner, passage):
    assert timedelta(days=29) < draft.expires_at - datetime.now(UTC) <= timedelta(days=30)
    waiting = service.start_draft(db, owner, [passage.item_id], AREA)
    service.edit_draft(db, waiting, owner, rule=rule_data(**ANGER))
    asked(db, waiting, owner)
    fresh = service.start_draft(db, owner, [passage.item_id], AREA)
    old = datetime.now(UTC) - timedelta(seconds=1)
    draft.expires_at = waiting.expires_at = old
    db.flush()
    # Before the job, an expired draft is already not there for the user.
    login_as(client, owner)
    assert client.get(f"/api/v1/forge/drafts/{draft.id}").status_code == 404
    shown = {row["id"] for row in client.get("/api/v1/forge/drafts").json()}
    assert shown == {str(waiting.id), str(fresh.id)}

    assert service.expire_drafts(db) == 1
    left = set(db.execute(select(ForgeDraft.id)).scalars())
    # An expert has the other draft now. So it stays.
    assert left == {waiting.id, fresh.id}
    query = select(AuditEntry).where(AuditEntry.action == "forge.expire")
    [entry] = db.execute(query).scalars()
    assert (entry.actor_id, entry.reason) == (None, "Expired drafts: 1")
    # The job runs one time each day.
    fresh.expires_at = old
    db.flush()
    assert service.expire_drafts(db) is None
    assert service.expire_drafts(db, datetime.now(UTC) + timedelta(days=1, minutes=1)) == 1
    assert db.execute(select(func.count()).select_from(query.subquery())).scalar_one() == 2


def test_a_draft_that_comes_back_gets_30_new_days(db, draft, owner, expert):
    asked(db, draft, owner)
    draft.expires_at = datetime.now(UTC) - timedelta(days=3)
    service.expert_decision(db, draft, expert, False, "Add a limit.", draft.revision)
    assert draft.state == "temp"
    assert draft.expires_at > datetime.now(UTC) + timedelta(days=29)


# The LLM


def llm_line(words, passage=None, label="INFERENCE"):
    return {"text": words, "passage": passage, "label": label}


def test_the_llm_drafts_the_claims_and_the_rule(db, owner, passage, other):
    draft = service.start_draft(db, owner, [passage.item_id, other.item_id], AREA)
    words = passage.text_dev.split()
    changed = " ".join([*words[:2], "रामेषु", *words[3:]])
    llm = FakeLlm(
        [
            {
                "claims": [llm_line("Do your work.", 1, "TEXT"), llm_line("Stay.", 2, "TEXT")],
                "connection": "same_concept",
            },
            {
                "label": "Work with no fear",
                "what": llm_line("Do your work.", 1, "TEXT"),
                "why": llm_line("The mind is calm.", 9, "TEXT"),
                "how": llm_line(f"Read this. {changed}"),
                "do": llm_line("  "),
                "doubts": ["Is a fast included?", f"{changed}", ""],
                "counter_cases": ["A person who is ill."],
            },
        ]
    )
    service.draft_claims(db, draft, owner, llm)
    assert draft.connection == "same_concept"
    assert [(c["text"], c["label"], c["passage_item_id"]) for c in draft.claims] == [
        ("Do your work.", "TEXT", str(passage.item_id)),
        ("Stay.", "TEXT", str(other.item_id)),
    ]
    sent = json.loads(llm.calls[0][1]["content"])
    assert [p["number"] for p in sent["passages"]] == [1, 2]
    assert sent["passages"][0]["translation"]

    service.draft_rule(db, draft, owner, llm)
    rule = draft.rule
    assert (draft.label, rule["rule_type"], rule["risk"]) == (
        "Work with no fear",
        "INTERPRETIVE",
        "high",
    )
    assert rule["what"] == text_line(passage.item_id, "Do your work.")
    # The passage 9 is not in the draft.
    assert (rule["why"]["label"], rule["why"]["passage_item_id"]) == ("INFERENCE", None)
    assert "why" in {change["line"] for change in draft.line_changes}
    # The guard removes a verse that the LLM changed.
    assert words[0] not in rule["how"]["text"] and "रामेषु" not in rule["how"]["text"]
    assert rule["how"]["text"].startswith("Read this.")
    assert rule["do"]["text"] == rule["where"]["text"] == "Not stated"
    assert (draft.doubts, draft.counter_cases) == (
        ["Is a fast included?"],
        ["A person who is ill."],
    )
    assert json.loads(llm.calls[1][1]["content"])["claims"][0]["text"] == "Do your work."


def test_a_new_draft_of_the_llm_keeps_the_conditions_of_the_user(db, draft, owner):
    condition = {"eq": ["is_angry", True]}
    rule = {**rule_data(**ANGER, condition_expr=condition), "rule_type": "CONDITIONAL"}
    service.edit_draft(db, draft, owner, rule=rule)
    service.draft_rule(db, draft, owner, FakeLlm([{"do": llm_line("Wait.")}]))
    assert (draft.rule["rule_type"], draft.rule["condition_expr"]) == ("CONDITIONAL", condition)
    assert draft.rule["do"]["text"] == "Wait."


def llm_steps(*steps):
    return {"label": "Wash a bowl", "purpose": llm_line("A clean bowl."), "steps": list(steps)}


def test_the_llm_drafts_a_procedure(db, draft, owner, passage):
    reply = {
        **llm_steps(
            {"action": llm_line("Take the bowl.", 1, "TEXT"), "why": llm_line("It is near.")},
            {
                "action": llm_line("Fill it.", 9, "TEXT"),
                "how": llm_line("Go slowly.", None, "TEXT"),
            },
        ),
        "materials": [llm_line("A bowl.", 1, "TEXT"), llm_line(" ")],
        "do": llm_line("Work slowly."),
    }
    llm = FakeLlm([reply])
    service.draft_rule(db, draft, owner, llm, procedure=True)
    rule = draft.rule
    assert (rule["rule_type"], draft.label) == ("PROCEDURE", "Wash a bowl")
    assert (rule["purpose"]["text"], rule["do"]["text"]) == ("A clean bowl.", "Work slowly.")
    assert rule["materials"] == [text_line(passage.item_id, "A bowl.")]
    first, second = rule["steps"]
    assert (first["id"], second["id"]) == ("step-1", "step-2")
    assert first["action"] == text_line(passage.item_id, "Take the bowl.")
    # The LLM names no passage of the draft for these lines. So they are a conclusion.
    for line in (second["action"], second["how"]):
        assert (line["label"], line["passage_item_id"]) == ("INFERENCE", None)
    lost = {change["line"] for change in draft.line_changes}
    assert {"steps.step-2.action", "steps.step-2.how"} <= lost
    assert "steps" in llm.calls[0][0]["content"] and draft.doubts == []


def test_a_step_that_the_application_removes_gives_a_doubt(db, draft, owner):
    """The reader must know that the sequence has a gap."""
    dose = llm_line("Take 5 mg of the medicine each day.")
    reply = llm_steps(
        {"action": llm_line("Wash your hands.")},
        {"action": dose},
        {"action": llm_line("Rest."), "caution": dose},
    )
    reply["doubts"] = ["Is it for all persons?"]
    service.draft_rule(db, draft, owner, FakeLlm([reply]), procedure=True)
    assert [step["id"] for step in draft.rule["steps"]] == ["step-1", "step-3"]
    assert draft.rule["steps"][1]["caution"]["text"] == "Not stated"
    gap, line, own = draft.doubts
    assert "step 2" in gap and "'caution' of the step 3" in line
    assert own == "Is it for all persons?"


def test_the_llm_does_not_change_the_steps_of_a_person(db, draft, owner):
    step = {"id": "heat", "action": {"text": "Heat it."}}
    rule = {"rule_type": "PROCEDURE", "steps": [step], "materials": [{"text": "A bowl."}]}
    service.edit_draft(db, draft, owner, rule=rule)
    before = {name: draft.rule[name] for name in ("steps", "materials", "purpose")}
    reply = {**llm_steps({"action": llm_line("Break it.")}), "do": llm_line("Wait.")}
    service.draft_rule(db, draft, owner, FakeLlm([reply]), procedure=True)
    assert {name: draft.rule[name] for name in before} == before
    assert (draft.rule["rule_type"], draft.rule["do"]["text"]) == ("PROCEDURE", "Wait.")


def test_a_procedure_of_the_llm_with_no_step_keeps_the_rule(db, draft, owner):
    before = dict(draft.rule)
    reply = {**llm_steps({"action": llm_line(" ")}), "do": llm_line("Wait.")}
    call = lambda: service.draft_rule(  # noqa: E731
        db, draft, owner, FakeLlm([reply]), procedure=True
    )
    assert error_code(call) == (503, "llm_unavailable")
    db.expire_all()
    assert draft.rule == before


def test_the_route_drafts_a_procedure(client, db, draft, owner):
    llm = FakeLlm([llm_steps({"action": llm_line("Take the bowl.")})])
    client.app.dependency_overrides[get_llm] = lambda: llm
    headers = login_as(client, owner)
    url = f"/api/v1/forge/drafts/{draft.id}/rule?rule_type="
    assert client.post(f"{url}CONDITIONAL", headers=headers).status_code == 422
    answer = client.post(f"{url}PROCEDURE", headers=headers)
    assert answer.status_code == 200, answer.text
    assert answer.json()["rule"]["steps"][0]["action"]["text"] == "Take the bowl."


class DuringTheCall(FakeLlm):
    """Do an action while the LLM writes."""

    def __init__(self, replies, action):
        super().__init__(replies)
        self.action = action

    def _chat(self, messages, schema):
        self.action()
        return super()._chat(messages, schema)


LLM_STEPS = [
    (service.draft_claims, {"claims": [llm_line("Act.")]}),
    (service.draft_rule, {"do": llm_line("Act.")}),
]


@pytest.mark.parametrize(("step", "reply"), LLM_STEPS)
def test_the_llm_step_holds_no_transaction_during_the_call(db, draft, owner, step, reply):
    """Ruling K57: the LLM can need minutes. A transaction keeps a lock and a connection."""
    open_transactions = []
    llm = DuringTheCall([reply], lambda: open_transactions.append(db.in_transaction()))
    step(db, draft, owner, llm)
    assert open_transactions == [False]
    assert "Act." in (draft.rule["do"]["text"], *(claim["text"] for claim in draft.claims))


@pytest.mark.parametrize(("step", "reply"), LLM_STEPS)
@pytest.mark.parametrize("change", ["edit", "ask_expert", "reject"])
def test_the_llm_does_not_write_in_a_draft_that_changed(db, draft, owner, step, reply, change):
    draft_id = draft.id

    def action():
        if change == "edit":
            service.edit_draft(db, draft, owner, doubts=["My doubt."])
        elif change == "ask_expert":
            asked(db, draft, owner)
        else:
            service.decide(db, draft, owner, "reject")
        db.commit()

    before = (draft.rule["do"]["text"], list(draft.claims))
    call = lambda: step(db, draft, owner, DuringTheCall([reply], action))  # noqa: E731
    gone = change == "reject"
    assert error_code(call) == ((404, "not_found") if gone else (409, "stale_version"))
    left = db.execute(select(ForgeDraft).where(ForgeDraft.id == draft_id)).scalar_one_or_none()
    assert gone if left is None else (left.rule["do"]["text"], left.claims) == before


def test_unsafe_llm_text_is_removed(db, draft, owner):
    """Ruling K60: the user must not see a text with a blocked topic."""
    dose, death = "Take 5 mg of the medicine each day.", "You will die in two years."
    reply = {
        "label": death,
        "what": llm_line("Anger comes from desire."),
        "do": llm_line(dose),
        "why": llm_line(death, 1, "TEXT"),
        "doubts": [dose, "Is a fast included?"],
        "counter_cases": [death, "A person who is ill."],
    }
    service.draft_rule(db, draft, owner, FakeLlm([reply]))
    assert draft.rule["what"]["text"] == "Anger comes from desire."
    for name in ("do", "why"):
        assert draft.rule[name]["text"] == "Not stated"
    assert (draft.label, draft.doubts, draft.counter_cases) == (
        "Anger",
        ["Is a fast included?"],
        ["A person who is ill."],
    )
    reply = {"claims": [llm_line(dose, 1, "TEXT"), llm_line("Do your work.", 1, "TEXT")]}
    service.draft_claims(db, draft, owner, FakeLlm([reply]))
    assert [claim["text"] for claim in draft.claims] == ["Do your work."]


@pytest.mark.parametrize(
    ("step", "reply"),
    [
        (service.draft_rule, {}),
        (service.draft_rule, {"do": llm_line(" "), "doubts": ["Is it for all persons?"]}),
        (service.draft_rule, {"do": llm_line("Take 5 mg of the medicine each day.")}),
        (service.draft_claims, {"claims": []}),
        (service.draft_claims, {"claims": [llm_line("")]}),
    ],
)
def test_an_empty_llm_reply_keeps_the_rule(db, draft, owner, passage, step, reply):
    service.edit_draft(db, draft, owner, claims=[text_line(passage.item_id)], doubts=["My doubt."])
    before = (dict(draft.rule), list(draft.claims), draft.doubts, draft.label, draft.revision)
    call = lambda: step(db, draft, owner, FakeLlm([reply]))  # noqa: E731
    assert error_code(call) == (503, "llm_unavailable")
    db.expire_all()
    assert (draft.rule, draft.claims, draft.doubts, draft.label, draft.revision) == before


@pytest.mark.parametrize(("step", "reply"), LLM_STEPS)
def test_the_llm_gets_no_empty_list_of_passages(db, draft, owner, passage, step, reply):
    passage.status = "stale"
    db.flush()
    llm = FakeLlm([reply])
    call = lambda: step(db, draft, owner, llm)  # noqa: E731
    assert error_code(call) == (409, "passage_not_released")
    assert llm.calls == []


def test_the_record_of_a_change_stays_without_new_support(db, draft, owner, passage):
    lost = text_line(uuid.uuid4())
    service.edit_draft(db, draft, owner, rule=rule_data(what=lost, why=lost), claims=[lost])
    first = draft.line_changes
    assert changed_lines(draft) == {"what", "why", "claims.1"}
    # The browser sends the rule again, with the label that it got.
    sent = {name: draft.rule[name] for name in ("what", "why")}
    service.edit_draft(db, draft, owner, rule=rule_data(**sent), claims=draft.claims)
    assert draft.line_changes == first
    sent["why"] = text_line(passage.item_id)
    service.edit_draft(db, draft, owner, rule=rule_data(**sent))
    assert changed_lines(draft) == {"what", "claims.1"}
    service.edit_draft(db, draft, owner, rule=rule_data(), claims=[text_line(passage.item_id)])
    assert draft.line_changes == []


def test_the_record_of_a_group_stays_until_its_passage_comes_back(db, two_groups, owner, other):
    draft, before = two_groups, dict(two_groups.rule)
    other.status = "stale"
    db.flush()
    service.decide(db, draft, owner, "keep")
    service.edit_draft(db, draft, owner, rule=draft.rule)
    assert changed_lines(draft) == {"why", "evidence_groups"}
    other.status = "released"
    db.flush()
    service.edit_draft(db, draft, owner, rule=before)
    assert draft.line_changes == []


def test_a_change_of_the_content_removes_the_old_note(db, draft, owner, expert):
    asked(db, draft, owner)
    service.expert_decision(db, draft, expert, False, "Add a limit.", draft.revision)
    assert draft.expert_note == "Add a limit."
    service.edit_draft(db, draft, owner, doubts=["Is it for all persons?"])
    assert draft.expert_note is None


def test_llm_down_keeps_manual_editing(client, db, owner, passage):
    down = LlmUnavailable("The service is stopped.")
    client.app.dependency_overrides[get_llm] = lambda: FakeLlm([down])
    headers = login_as(client, owner)

    def post(path, **body):
        return client.post(f"/api/v1/forge/{path}", json=body, headers=headers)

    started = post("drafts", passage_item_ids=[str(passage.item_id)], area=AREA)
    assert started.status_code == 201, started.text
    url = f"drafts/{started.json()['id']}"
    for step in ("claims", "rule"):
        refused = post(f"{url}/{step}")
        assert (refused.status_code, refused.json()["error"]["code"]) == (503, "llm_unavailable")
    body = {
        "revision": started.json()["revision"],
        "label": "Anger",
        "connection": "citation",
        "claims": [text_line(passage.item_id)],
        "rule": rule_data(**ANGER),
        "doubts": ["Is it for all persons?"],
        "counter_cases": [],
    }
    saved = client.put(f"/api/v1/forge/{url}", json=body, headers=headers)
    assert saved.status_code == 200, saved.text
    shown = saved.json()
    assert (shown["connection"], shown["claims"]) == ("citation", [text_line(passage.item_id)])
    assert shown["rule"]["do"]["text"] == ANGER["do"]["text"]
    asked = post(f"{url}/ask-expert", questions=QUESTIONS)
    assert (asked.status_code, asked.json()["state"]) == (200, "expert_review")


# The conflicts


class Down:
    def embed(self, texts):
        raise EmbedError("The service is stopped.")


def test_the_conflicts_are_only_candidates(db, draft, owner, author, people, passage, expert):
    evidence = {"evidence_groups": [[str(passage.item_id)]]}
    near = published(db, author, *people, label="Anger", data=rule_data(**ANGER, **evidence))
    against = published(
        db,
        author,
        *people,
        label="Speech",
        data=rule_data(do={"text": "Talk immediately."}, **evidence),
    )
    far = published(db, author, *people, label="Food", data=rule_data(**evidence))
    draft.rule = {**draft.rule, "what": {"text": "Anger."}}
    publish(db, [link(db, author, against, near, type="contradicts")], people)
    before = dict(draft.rule)
    found = {c.code: c for c in service.find_conflicts(db, draft, owner, Down())}
    assert found.keys() >= {near.code, against.code}
    assert found[near.code].contradicts == [against.code]
    assert found[against.code].contradicts == [near.code]
    assert "text" in found[near.code].reasons
    assert found[near.code].do == ANGER["do"]["text"]
    assert far.code not in found or found[far.code].contradicts == []
    # A person decides. The search changes nothing.
    assert (draft.rule, draft.state) == (before, "temp")
    empty = service.start_draft(db, owner, [passage.item_id], AREA)
    call = lambda: service.find_conflicts(db, empty, owner, Down())  # noqa: E731
    assert error_code(call) == (409, "no_rule")


def test_a_rule_with_a_blocked_topic_is_not_in_the_conflicts(
    db, draft, owner, author, people, passage
):
    evidence = {"evidence_groups": [[str(passage.item_id)]]}
    good = published(db, author, *people, label="Anger", data=rule_data(**ANGER, **evidence))
    unsafe = {**ANGER, "do": {"text": "Take 5 mg of the medicine each day."}}
    bad = published(db, author, *people, label="Anger", data=rule_data(**unsafe, **evidence))
    publish(db, [link(db, author, bad, good, type="contradicts")], people)
    [found] = service.find_conflicts(db, draft, owner, Down())
    assert (found.code, found.contradicts) == (good.code, [])


def test_an_expert_does_not_see_the_personal_rules_of_the_owner(db, draft, owner, expert):
    expert_approved(db, draft, owner, expert)
    second = service.start_draft(db, owner, draft.passage_item_ids, AREA)
    service.edit_draft(db, second, owner, rule=rule_data(**ANGER))
    service.decide(db, draft, owner, "store", "personal")
    asked(db, second, owner)
    assert [c.code for c in service.find_conflicts(db, second, owner, Down())] == [draft.node_code]
    assert service.find_conflicts(db, second, expert, Down()) == []


# The routes


def test_the_routes_from_the_passages_to_a_personal_rule(client, db, owner, expert, passage):
    llm = FakeLlm([{"claims": [llm_line("Act.", 1, "TEXT")]}, {"do": llm_line("Act today.")}])
    client.app.dependency_overrides[get_llm] = lambda: llm
    headers = login_as(client, owner)

    def post(path, **body):
        return client.post(f"/api/v1/forge/drafts{path}", json=body, headers=headers)

    ids = [str(passage.item_id)]
    draft = post("", passage_item_ids=[*ids, *ids], area=AREA).json()
    assert (draft["state"], draft["label"]) == ("temp", f"Rule from {passage.ref}")
    assert draft["passage_item_ids"] == ids
    assert [(p["ref"], p["text"]) for p in draft["passages"]] == [(passage.ref, passage.text_dev)]
    url = f"/{draft['id']}"
    assert post(f"{url}/claims").json()["claims"][0]["label"] == "TEXT"
    assert post(f"{url}/rule").json()["rule"]["do"]["text"] == "Act today."
    assert client.get(f"/api/v1/forge/drafts{url}/conflicts").json() == []
    revision = post(f"{url}/ask-expert", questions=QUESTIONS).json()["revision"]
    headers = login_as(client, expert)
    assert post(f"{url}/judgement", judgement=JUDGEMENT).status_code == 200
    assert post(f"{url}/expert-decision", approve=True, revision=revision).status_code == 200
    headers = login_as(client, owner)
    stored = post(f"{url}/decision", choice="store", library="personal").json()
    assert stored["state"] == "stored"
    node = client.get(f"/api/v1/knowledge/{stored['node_code']}").json()
    [version] = node["versions"]
    assert (version["library"], version["status"]) == ("personal", "approved")


def test_the_owner_stops_a_personal_rule(client, db, draft, owner, expert, releaser, author):
    """Ruling K62: after the stop, the engine uses no version, also no older approved one."""
    expert_approved(db, draft, owner, expert)
    service.decide(db, draft, owner, "store", "personal")
    [node] = nodes(db)
    # A second approved version. No service makes it now, but the engine must not go back to it.
    values = {c.name: getattr(node, c.name) for c in Node.__table__.columns if c.name != "id"}
    db.add(Node(**{**values, "version": 2}))
    db.flush()
    assert candidates(db, owner) == [node.item_id]
    url = f"/api/v1/knowledge/{node.code}/stop"
    for user in (make_user(db, "reader"), expert, author, releaser):
        headers = login_as(client, user)
        assert client.post(url, headers=headers).status_code == 404
    assert candidates(db, owner) == [node.item_id]
    headers = login_as(client, owner)
    stopped = client.post(url, headers=headers)
    assert stopped.status_code == 200, stopped.text
    assert [row["status"] for row in stopped.json()] == ["suspended", "suspended"]
    assert candidates(db, owner) == []
    query = select(AuditEntry).where(AuditEntry.action == "knowledge.stop")
    [entry] = db.execute(query).scalars()
    assert (entry.actor_id, entry.target_id, entry.reason) == (owner.id, str(node.item_id), None)


def test_the_stop_route_does_not_stop_a_shared_rule(client, db, author, people, passage):
    node = published(db, author, *people, data=rule_data(**ANGER))
    headers = login_as(client, author)
    assert client.post(f"/api/v1/knowledge/{node.code}/stop", headers=headers).status_code == 404
    assert node.status == "released"


def test_a_personal_rule_from_the_forge_cannot_change(client, db, author, expert, passage):
    draft = service.start_draft(db, author, [passage.item_id], AREA)
    service.edit_draft(db, draft, author, rule=rule_data(**ANGER))
    expert_approved(db, draft, author, expert)
    service.decide(db, draft, author, "store", "personal")
    headers = login_as(client, author)
    url = f"/api/v1/knowledge/{draft.node_code}"
    body = {"base_version": 1, "data": rule_data(do={"text": "Shout."})}
    for _ in range(2):
        refused = client.put(url, json=body, headers=headers)
        assert (refused.status_code, refused.json()["error"]["code"]) == (409, "forge_rule")
        assert len(nodes(db)) == 1
        # Also after the stop.
        assert client.post(f"{url}/stop", headers=headers).status_code == 200


def test_the_routes_refuse_wrong_input(client, db, owner, passage, draft):
    headers = login_as(client, owner)
    ids = [str(passage.item_id)]
    for body in (
        {"passage_item_ids": [], "area": AREA},
        {"passage_item_ids": ids, "area": "cooking"},
        {"passage_item_ids": ids},
        {"passage_item_ids": ids * 51, "area": AREA},
    ):
        made = client.post("/api/v1/forge/drafts", json=body, headers=headers)
        assert made.status_code == 422
    url = f"/api/v1/forge/drafts/{draft.id}"
    before = dict(draft.rule)
    for body in (
        {"connection": "love"},
        {"state": "stored"},
        {"label": " "},
        {"doubts": ["a\x00"]},
        {"claims": [{"text": "a", "label": "GUESS"}]},
        {"rule": {"rule_type": "MAGIC"}},
        {"rule": rule_data(condition_expr={"run": "code"})},
        {"rule": rule_data(what={"text": "a\ud800"})},
        {"rule": rule_data(what=5)},
        {"rule": rule_data(evidence_groups=5)},
        {"rule": rule_data(evidence_groups=[5])},
        {"rule": rule_data(evidence_groups=[[{}]])},
    ):
        content = json.dumps({"revision": draft.revision, **body})
        sent = {**headers, "Content-Type": "application/json"}
        changed = client.put(url, content=content, headers=sent)
        assert changed.status_code == 422, (body, changed.text)
    assert draft.rule == before
    for questions in ([], [" "], ["a"] * 21):
        body = {"questions": questions}
        assert client.post(f"{url}/ask-expert", json=body, headers=headers).status_code == 422
    body = {"choice": "store"}
    assert client.post(f"{url}/decision", json=body, headers=headers).status_code == 422


def test_the_llm_steps_have_the_limit_of_the_questions(client, db, owner, draft, fixed_window):
    client.app.dependency_overrides[get_llm] = lambda: FakeLlm([LlmUnavailable("Down.")])
    headers = login_as(client, owner)
    url = f"/api/v1/forge/drafts/{draft.id}/claims"
    codes = [client.post(url, headers=headers).status_code for _ in range(11)]
    assert codes == [503] * 10 + [429]


def test_an_old_page_does_not_replace_a_newer_text(client, db, draft, owner):
    """Two tabs of one owner: the page sends the revision that it read (Ruling K81)."""
    headers = login_as(client, owner)
    url = f"/api/v1/forge/drafts/{draft.id}"
    read = client.get(url).json()["revision"]
    first = client.put(url, json={"revision": read, "label": "New"}, headers=headers)
    assert (first.status_code, first.json()["revision"]) == (200, read + 1)
    old = client.put(url, json={"revision": read, "label": "Old"}, headers=headers)
    assert (old.status_code, old.json()["error"]["code"]) == (409, "stale_version")
    assert client.get(url).json()["label"] == "New"
    # A page that does not tell its revision could replace a newer text.
    assert client.put(url, json={"label": "Old"}, headers=headers).status_code == 422


def test_a_draft_tells_which_lines_have_a_safety_flag(client, db, draft, owner):
    login_as(client, owner)
    url = f"/api/v1/forge/drafts/{draft.id}"
    assert client.get(url).json()["safety_flags"] == []
    unsafe = {**ANGER, "do": {"text": "Take 5 mg of the medicine each day."}}
    service.edit_draft(db, draft, owner, rule=rule_data(**unsafe))
    [flag] = client.get(url).json()["safety_flags"]
    assert (flag["line"], flag["topics"]) == ("do", ["dose"])


def test_a_reader_finds_a_released_verse_by_its_reference(client, db, owner, passage):
    login_as(client, owner)

    def find(ref):
        return client.get("/api/v1/forge/passages", params={"ref": ref})

    for ref in (passage.ref, passage.ref.replace("BG", "Gita")):
        [found] = find(ref).json()
        assert (found["item_id"], found["ref"]) == (str(passage.item_id), passage.ref)
        assert (found["text"], found["edition_code"]) == (passage.text_dev, "BG-SAMPLE")
        assert found["translation"]
    assert find("BG 18.99").json() == []
    wrong = find("anger")
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (422, "invalid_reference")
    passage.status = "stale"
    db.flush()
    assert find(passage.ref).json() == []
    client.cookies.clear()
    assert find(passage.ref).status_code == 401


# The judgement of the expert (R5)


def test_an_expert_judges_the_verses_before_the_text_shows(client, db, draft, owner, expert):
    asked(db, draft, owner)
    url = f"/api/v1/forge/drafts/{draft.id}"
    headers = login_as(client, expert)
    words = ("Anger", ANGER["do"]["text"], QUESTIONS[0])
    for page in (url, "/api/v1/forge/reviews"):
        shown = client.get(page).text
        assert not [text for text in words if text in shown], page
    hidden = client.get(url).json()
    assert (hidden["judgement_needed"], hidden["no_source"], hidden["judgement"]) == (
        True,
        False,
        None,
    )
    assert (hidden["label"], hidden["rule"], hidden["claims"]) == (None, None, [])
    assert hidden["passages"][0]["text"] and hidden["revision"] == draft.revision
    body = {"approve": True, "revision": draft.revision}
    early = client.post(f"{url}/expert-decision", json=body, headers=headers)
    assert (early.status_code, early.json()["error"]["code"]) == (409, "judgement_required")
    assert client.get(f"{url}/conflicts").json()["error"]["code"] == "judgement_required"

    shown = judged(client, draft, headers).json()
    assert (shown["judgement_needed"], shown["judgement"]) == (False, JUDGEMENT)
    assert (shown["label"], shown["questions"]) == ("Anger", QUESTIONS)
    again = judged(client, draft, headers, "The rule is right.")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "already_judged")
    assert client.get(url).json()["judgement"] == JUDGEMENT
    body = {"approve": False, "note": "Add a limit.", "revision": draft.revision}
    assert client.post(f"{url}/expert-decision", json=body, headers=headers).status_code == 200
    # The owner gets the judgement and the note in their own fields.
    login_as(client, owner)
    back = client.get(url).json()
    assert (back["judgement"], back["expert_note"]) == (JUDGEMENT, "Add a limit.")


def test_the_owner_sees_the_judgement_only_after_the_review(client, db, draft, owner, expert):
    asked(db, draft, owner)
    judged(client, draft, login_as(client, expert))
    headers = login_as(client, owner)
    shown = client.get(f"/api/v1/forge/drafts/{draft.id}").json()
    assert (shown["label"], shown["judgement_needed"], shown["judgement"]) == ("Anger", False, None)
    assert judged(client, draft, headers).status_code == 403


def test_a_draft_with_no_released_verse_tells_this(client, db, draft, owner, expert, passage):
    asked(db, draft, owner)
    passage.status = "stale"
    db.flush()
    headers = login_as(client, expert)
    for shown in (
        client.get(f"/api/v1/forge/drafts/{draft.id}").json(),
        client.get("/api/v1/forge/reviews").json()[0],
    ):
        assert (shown["no_source"], shown["judgement_needed"]) == (True, False)
        assert shown["label"] == "Anger"
    refused = judged(client, draft, headers)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "judgement_not_needed")


def test_the_delete_of_a_draft_deletes_the_judgement(client, db, draft, owner, expert):
    asked(db, draft, owner)
    assert judged(client, draft, login_as(client, expert)).status_code == 200
    count = select(func.count()).select_from(ForgeJudgement)
    assert db.execute(count).scalar_one() == 1
    service.decide(db, draft, owner, "reject")
    assert db.execute(count).scalar_one() == 0


# The state of an LLM step

DO_ACT = {"claims": [llm_line("Act.")]}


def state_of(client, draft):
    shown = client.get(f"/api/v1/forge/drafts/{draft.id}").json()
    return shown["llm_step"], shown["llm_error"]


def test_a_draft_tells_that_an_llm_step_runs_and_since_when(client, db, draft, owner):
    login_as(client, owner)
    assert state_of(client, draft) == (None, None)
    before, seen = datetime.now(UTC), []
    llm = DuringTheCall([DO_ACT], lambda: seen.append(state_of(client, draft)))
    service.draft_claims(db, draft, owner, llm)
    [(step, error)] = seen
    assert (step["step"], error) == ("claims", None)
    assert before <= datetime.fromisoformat(step["since"]) <= datetime.now(UTC)
    assert state_of(client, draft) == (None, None)
    [row] = client.get("/api/v1/forge/drafts").json()
    assert row["llm_step"] is None


@pytest.mark.parametrize("reply", [LlmUnavailable("Down."), {"claims": []}])
def test_a_page_that_is_loaded_again_shows_the_error_of_the_step(client, db, draft, owner, reply):
    login_as(client, owner)
    call = lambda: service.draft_claims(db, draft, owner, FakeLlm([reply]))  # noqa: E731
    assert error_code(call) == (503, "llm_unavailable")
    assert state_of(client, draft) == (None, "llm_unavailable")
    service.edit_draft(db, draft, owner, doubts=["My doubt."])
    assert state_of(client, draft) == (None, None)


def test_only_one_llm_step_runs_on_a_draft(db, draft, owner):
    codes = []

    def second():
        codes.append(error_code(lambda: service.draft_rule(db, draft, owner, FakeLlm([]))))
        db.rollback()

    service.draft_claims(db, draft, owner, DuringTheCall([DO_ACT], second))
    assert codes == [(409, "llm_step_runs")]
    assert draft.claims[0]["text"] == "Act."


@pytest.mark.parametrize("change", ["edit", "ask_expert"])
def test_a_change_of_the_draft_ends_the_llm_step(client, db, draft, owner, change):
    login_as(client, owner)
    seen = []

    def action():
        if change == "edit":
            service.edit_draft(db, draft, owner, doubts=["My doubt."])
        else:
            asked(db, draft, owner)
        db.commit()
        seen.append(state_of(client, draft))

    call = lambda: service.draft_claims(db, draft, owner, DuringTheCall([DO_ACT], action))  # noqa: E731
    assert error_code(call) == (409, "stale_version")
    # The late answer of the LLM also changes nothing.
    assert [*seen, state_of(client, draft)] == [(None, None)] * 2


def test_a_step_of_a_stopped_process_does_not_block_the_draft(client, db, draft, owner):
    login_as(client, owner)
    draft.llm_step, draft.llm_started_at = "claims", datetime.now(UTC) - service.llm_step_limit()
    db.flush()
    assert state_of(client, draft) == (None, "llm_unavailable")
    service.draft_claims(db, draft, owner, FakeLlm([DO_ACT]))
    assert (state_of(client, draft), draft.claims[0]["text"]) == ((None, None), "Act.")


def test_a_step_gives_its_result_after_the_web_server_stops_the_request(client, db, draft, owner):
    """nginx ends a request after 120 s. The api continues, and the page reads the draft again."""
    release = threading.Event()
    llm = DuringTheCall([DO_ACT], lambda: release.wait(60))
    client.app.dependency_overrides[get_llm] = lambda: llm
    headers = login_as(client, owner)
    server = uvicorn.Server(
        uvicorn.Config(client.app, host="127.0.0.1", port=0, lifespan="off", log_level="error")
    )
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        with pytest.raises(httpx.ReadTimeout):
            httpx.post(
                f"http://127.0.0.1:{port}/api/v1/forge/drafts/{draft.id}/claims",
                headers=headers,
                cookies=dict(client.cookies),
                timeout=httpx.Timeout(30, read=1),
            )
    finally:
        release.set()
        # The server waits for its open requests before it stops.
        server.should_exit = True
        thread.join(60)
    db.expire_all()
    assert (draft.claims[0]["text"], draft.llm_step) == ("Act.", None)
