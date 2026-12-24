# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""Ruling K102: an SME edits a study proposal, and different persons approve it."""

import uuid

import pytest
from sqlalchemy import select

from app.modules.audit.models import AuditEntry
from app.modules.auth.models import UserRole
from app.modules.knowledge.models import Node
from app.modules.knowledge.service import new_version
from app.modules.releases.service import create_release
from app.modules.review.models import Approval
from app.modules.review.service import decide, judge
from app.modules.study import service
from app.modules.study.models import StudyProposal
from tests.conftest import login_as, make_user
from tests.knowledge.test_items import (  # pytest fixtures
    AREA,
    approve,
    author,
    error_code,
    expert,
    make,
    passage,
    release,
    releaser,
    review_of,
    reviewer,
    rule_data,
)
from tests.study.test_study import (  # pytest fixtures
    JUDGEMENT,
    chapter,
    judged,
    proposed,
    replies,
    rule,
    run,
    studied,
    study,
)

BETTER = "Protect the good order of the family."
NOT_AUTHOR = (403, "author_cannot_approve")


@pytest.fixture
def proposal(db, studied):
    return db.execute(select(StudyProposal)).scalar_one()


def person(db, role="expert", area=AREA):
    return make_user(db, role, area=None if role in ("developer", "superadmin") else area)


def newest(db, proposal):
    query = select(Node).where(Node.item_id == proposal.node_item_id)
    return db.execute(query.order_by(Node.version.desc()).limit(1)).scalar_one()


def changed(node, words=BETTER, **line):
    return {**node.data, "do": {**node.data["do"], "text": words, **line}}


def edit(db, proposal, actor, version=None, data=None):
    """Judge the verse if it is necessary, and then edit."""
    node = newest(db, proposal)
    if review_of(db, node).author_id != actor.id and node.version == 1:
        judge(db, review_of(db, node).id, actor, JUDGEMENT)
    return service.edit_proposal(
        db, proposal.id, version or node.version, data or changed(node), actor, "Clearer."
    )


def url(proposal):
    return f"/api/v1/study-proposals/{proposal.id}"


# The edit


@pytest.mark.parametrize("role", ["reviewer", "expert"])
def test_an_sme_of_the_area_edits_a_proposal(db, author, proposal, role):
    sme = person(db, role)
    old = newest(db, proposal)
    new = edit(db, proposal, sme)
    assert (new.version, new.status, new.created_by, new.reason) == (2, "draft", sme.id, "Clearer.")
    assert new.data["do"]["text"] == BETTER
    assert (old.status, review_of(db, old).status) == ("replaced", "replaced")
    assert (review_of(db, new).status, review_of(db, new).required_approvals) == ("open", 2)
    query = select(AuditEntry).where(
        AuditEntry.action == "knowledge.new_version", AuditEntry.target_id == str(new.item_id)
    )
    assert db.execute(query).scalar_one().actor_id == sme.id


def test_who_cannot_edit(client, db, proposal):
    data = changed(newest(db, proposal))
    body = {"base_version": 1, "data": data}
    assert client.put(url(proposal), json=body).status_code == 401
    for role, area in (("expert", "ayurveda"), ("reviewer", "ayurveda"), ("developer", None)):
        actor = person(db, role, area)
        answer = client.put(url(proposal), json=body, headers=login_as(client, actor))
        assert (answer.status_code, answer.json()["error"]["code"]) == (403, "forbidden")
    headers = login_as(client, person(db, "reader"))
    assert client.put(url(proposal), json=body, headers=headers).status_code == 403
    assert newest(db, proposal).version == 1


def test_an_item_that_is_not_from_a_study_has_no_edit_for_an_sme(client, db, author, proposal):
    other = make(db, author)
    headers = login_as(client, person(db))
    body = {"base_version": 1, "data": rule_data()}
    for path in (
        f"/api/v1/knowledge/{other.code}",
        f"/api/v1/knowledge/{newest(db, proposal).code}",
    ):
        assert client.put(path, json=body, headers=headers).status_code == 403
    for key in (other.item_id, proposal.node_item_id):
        answer = client.put(f"/api/v1/study-proposals/{key}", json=body, headers=headers)
        assert (answer.status_code, answer.json()["error"]["code"]) == (404, "not_found")


def test_the_sme_judges_the_verse_before_the_edit(client, db, proposal):
    """R5 stays: the text of the LLM and the edit come after the judgement."""
    sme, node = person(db), newest(db, proposal)
    headers = login_as(client, sme)
    body = {"base_version": 1, "data": changed(node), "reason": "Clearer."}
    answer = client.put(url(proposal), json=body, headers=headers)
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "judgement_required")
    assert node.data["do"]["text"] not in answer.text
    judge(db, review_of(db, node).id, sme, JUDGEMENT)
    answer = client.put(url(proposal), json=body, headers=headers)
    assert answer.status_code == 200, answer.text
    [shown] = answer.json()["proposals"]
    assert (shown["id"], shown["version"], shown["status"]) == (str(proposal.id), 2, "draft")
    assert (shown["judgement_needed"], shown["data"]["do"]["text"]) == (False, BETTER)


def test_an_edit_needs_the_newest_version(client, db, proposal):
    first, second = person(db), person(db)
    judged(db, second)
    edit(db, proposal, first)
    body = {"base_version": 1, "data": changed(newest(db, proposal), "Late.")}
    judge(db, review_of(db, newest(db, proposal)).id, second, JUDGEMENT)
    answer = client.put(url(proposal), json=body, headers=login_as(client, second))
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "stale_version")
    assert newest(db, proposal).version == 2


def test_only_an_open_draft_has_an_edit(db, proposal, releaser):
    a, b, c = person(db, "reviewer"), person(db), person(db)
    node = newest(db, proposal)
    judged(db, a, b, c)
    approve(db, node, a, b)
    call = lambda: service.edit_proposal(db, proposal.id, 1, changed(node), c, None)  # noqa: E731
    assert error_code(call) == (409, "not_open")
    release(db, node, releaser)
    assert error_code(call) == (409, "not_open")
    # A draft after a release is a change of a rule, not a proposal of the study.
    new_version(db, node.item_id, 1, changed(node), person(db, "developer"), None)
    call = lambda: service.edit_proposal(db, proposal.id, 2, changed(node), a, None)  # noqa: E731
    judge(db, review_of(db, newest(db, proposal)).id, a, JUDGEMENT)
    assert error_code(call) == (409, "not_open")
    assert newest(db, proposal).version == 2


def test_a_rejected_proposal_has_no_edit(db, proposal, reviewer):
    node = newest(db, proposal)
    judged(db, reviewer)
    decide(db, review_of(db, node).id, reviewer, "reject", "No.")
    call = lambda: service.edit_proposal(db, proposal.id, 1, changed(node), reviewer, None)  # noqa: E731
    assert error_code(call) == (409, "not_open")


def test_the_edited_lines_get_a_true_label(db, proposal, chapter):
    node = newest(db, proposal)
    other = str(uuid.uuid4())
    data = {
        **changed(node),
        "why": {"text": "My reason.", "label": "TEXT", "passage_item_id": other},
        "evidence_groups": [[str(chapter.item_id)], [other]],
    }
    new = edit(db, proposal, person(db), data=data)
    assert (new.data["do"]["label"], new.data["do"]["passage_item_id"]) == (
        "TEXT",
        str(chapter.item_id),
    )
    assert (new.data["why"]["label"], new.data["why"]["passage_item_id"]) == ("INFERENCE", None)
    assert new.data["evidence_groups"] == [[str(chapter.item_id)]]


def test_an_edit_keeps_a_verse_that_has_no_release_as_evidence(db, author, chapter):
    chapter.status, chapter.release_id = "approved", None
    db.flush()
    service.start_run(db, author, chapter.edition_id, 4)
    study(db, replies(proposals={"rules": [rule("Protect the good order.")]}))
    row = db.execute(select(StudyProposal)).scalar_one()
    new = edit(db, row, person(db))
    assert new.data["do"]["label"] == "INFERENCE"
    assert new.data["evidence_groups"] == [[str(chapter.item_id)]]


@pytest.mark.parametrize("data", [{}, {"evidence_groups": [5]}, {"do": 5}, {"evidence_groups": 5}])
def test_wrong_data_is_refused(client, db, proposal, data):
    sme = person(db)
    judged(db, sme)
    body = {"base_version": 1, "data": {**data, "risk": "low"}}
    answer = client.put(url(proposal), json=body, headers=login_as(client, sme))
    assert (answer.status_code, answer.json()["error"]["code"]) == (422, "invalid_data")


# The second person


def test_no_editor_and_no_starter_can_approve(db, author, proposal):
    """A edits version 2, and B edits version 3. A, B, and the starter cannot decide."""
    a, b, c, d = (person(db) for _ in range(4))
    db.add(UserRole(user_id=author.id, role="expert", area=AREA))
    db.flush()
    edit(db, proposal, a)
    judge(db, review_of(db, newest(db, proposal)).id, b, JUDGEMENT)
    node = edit(db, proposal, b)
    assert node.version == 3
    for actor in (a, b, author):
        assert (
            error_code(
                lambda actor=actor: decide(db, review_of(db, node).id, actor, "approve", None)
            )
            == NOT_AUTHOR
        )
    approve(db, node, c)
    assert node.status == "draft"
    approve(db, node, d)
    assert node.status == "approved"


def test_a_superadmin_cannot_approve_the_own_edit(db, proposal, releaser):
    node = edit(db, proposal, releaser)
    call = lambda: decide(db, review_of(db, node).id, releaser, "approve", None)  # noqa: E731
    assert error_code(call) == NOT_AUTHOR
    assert node.status == "draft"


def test_no_editor_no_starter_and_no_approver_can_release(db, author, proposal):
    editors = [person(db, "superadmin"), person(db, "superadmin")]
    approvers = [person(db, "superadmin"), person(db)]
    db.add(UserRole(user_id=author.id, role="superadmin"))
    db.flush()
    edit(db, proposal, editors[0])
    judge(db, review_of(db, newest(db, proposal)).id, editors[1], JUDGEMENT)
    node = edit(db, proposal, editors[1])
    approve(db, node, *approvers)
    for actor in (*editors, author, approvers[0]):
        assert error_code(lambda actor=actor: release(db, node, actor)) == (
            403,
            "releaser_not_independent",
        )
    assert node.status == "approved"
    release(db, node, person(db, "superadmin"))
    assert node.status == "released"


def test_one_approval_is_not_sufficient_and_nothing_releases_alone(db, proposal):
    c = person(db)
    node = edit(db, proposal, person(db))
    approve(db, node, c)
    call = lambda: decide(db, review_of(db, node).id, c, "approve", None)  # noqa: E731
    assert error_code(call) == (409, "already_decided")
    assert (node.status, node.release_id, review_of(db, node).status) == ("draft", None, "open")


def test_an_edit_removes_the_approval_of_the_old_version(db, proposal):
    a, b, c = person(db), person(db), person(db)
    old = newest(db, proposal)
    judged(db, a, b)
    approve(db, old, a)
    new = service.edit_proposal(db, proposal.id, 1, changed(old), b, None)
    query = select(Approval.decision).where(Approval.review_item_id == review_of(db, new).id)
    assert db.execute(query).scalars().all() == []
    # A decision on the old version does not count, and one new approval does not complete it.
    call = lambda: decide(db, review_of(db, old).id, c, "approve", None)  # noqa: E731
    assert error_code(call) == (409, "not_open")
    approve(db, new, a)
    assert new.status == "draft"
    approve(db, new, c)
    assert new.status == "approved"


def test_a_later_edit_stops_the_release_of_an_approved_proposal(db, proposal, releaser):
    """A developer can change an approved proposal. The old approvals then have no effect."""
    a, b = person(db), person(db)
    old = newest(db, proposal)
    approve(db, old, a, b)
    new = new_version(db, old.item_id, 1, changed(old), person(db, "developer"), None)
    assert error_code(lambda: release(db, old, releaser)) == (409, "not_approved")
    assert (old.status, new.status) == ("replaced", "draft")


def test_an_approved_item_that_is_not_from_a_study_keeps_its_release(
    db, author, reviewer, expert, releaser
):
    old = make(db, author)
    approve(db, old, reviewer, expert)
    new_version(db, old.item_id, 1, rule_data(), author, None)
    release(db, old, releaser)
    assert old.status == "released"


def test_a_release_does_not_remove_the_old_editors(db, author, proposal, releaser):
    """An editor of any version of the proposal cannot approve or release a later version."""
    a, c, d = person(db), person(db), person(db)
    node = edit(db, proposal, a)
    approve(db, node, c, d)
    release(db, node, releaser)
    new = new_version(db, node.item_id, 2, changed(node, "New."), person(db, "developer"), None)
    db.add(UserRole(user_id=author.id, role="expert", area=AREA))
    db.flush()
    for actor in (a, author):
        assert (
            error_code(
                lambda actor=actor: decide(db, review_of(db, new).id, actor, "approve", None)
            )
            == NOT_AUTHOR
        )
        # They read the text before, so the page does not ask for a judgement that they cannot give.
        shown = service.show_section(db, proposal.section_id, actor)
        assert shown["proposals"][0]["data"]["do"]["text"] == "New."
    approve(db, new, c, d)
    assert new.status == "approved"


def test_the_second_person_through_the_api(client, db, author, proposal):
    a, b, c, d = (person(db) for _ in range(4))
    body = {"base_version": 1, "data": changed(newest(db, proposal)), "reason": "Clearer."}
    judged(db, a)
    headers = login_as(client, a)
    answer = client.put(url(proposal), json=body, headers=headers)
    assert answer.status_code == 200, answer.text
    decision = f"/api/v1/review/{answer.json()['proposals'][0]['review_item_id']}"
    approval = {"decision": "approve"}
    answer = client.post(f"{decision}/decision", json=approval, headers=headers)
    assert (answer.status_code, answer.json()["error"]["code"]) == NOT_AUTHOR
    for actor, status in ((c, "open"), (d, "approved")):
        headers = login_as(client, actor)
        note = {"judgement": JUDGEMENT}
        done = client.post(f"{decision}/judgement", json=note, headers=headers)
        assert done.status_code == 200, done.text
        answer = client.post(f"{decision}/decision", json=approval, headers=headers)
        assert (answer.status_code, answer.json()["status"]) == (200, status)
    node = newest(db, proposal)
    assert (node.version, node.status) == (2, "approved")
    db.add(UserRole(user_id=a.id, role="superadmin"))
    db.flush()
    items = [{"type": "node", "item_id": str(node.item_id), "version": 2}]
    answer = client.post("/api/v1/releases", json={"items": items}, headers=login_as(client, a))
    assert (answer.status_code, answer.json()["error"]["code"]) == (403, "releaser_not_independent")
