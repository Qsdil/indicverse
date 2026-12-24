# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""New information about the active rules, the suspension, and the rollback."""

import pytest
from sqlalchemy import select

from app.modules.audit.models import AuditEntry
from app.modules.engine.answers import get_answer
from app.modules.engine.run import Problem, run_engine
from app.modules.engine.situation import Facts
from app.modules.knowledge import updates
from app.modules.knowledge.models import Node, RuleUpdate
from app.modules.knowledge.service import new_version, stop_personal_rule
from app.modules.releases.service import create_release, list_candidates, verify_all_releases
from app.modules.review.models import ReviewItem
from app.modules.review.service import decide
from app.modules.search.embed import FakeEmbedder
from app.modules.testing.models import CaseResult, CaseSet, SetCase, SetRun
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
    make_approved,
    passage,
    published,
    release,
    releaser,
    review_of,
    reviewer,
    rule_data,
)
from tests.knowledge.test_links import people

NEW = "The commentary limits this rule to a calm mind."


def cites(passage, **lines):
    said = {"what": {"text": "Control your anger."}, **lines}
    return rule_data(**said, evidence_groups=[[str(passage.item_id)]])


@pytest.fixture
def rule(db, author, people, passage):
    return published(db, author, *people, data=cites(passage), label="Anger")


def draft_text(db, passage, author, reviewer, words="नया पाठः"):
    """Approve a new version of the passage."""
    row = edit_passage(db, passage.item_id, [words], author, "developer")
    query = select(ReviewItem).where(
        ReviewItem.item_id == row.item_id, ReviewItem.version == row.version
    )
    decide(db, db.execute(query).scalar_one().id, reviewer, "approve", None)
    return ("passage", row.item_id, row.version)


def new_text(db, passage, author, people, words="नया पाठः"):
    """Release a new version of the passage."""
    create_release(db, [draft_text(db, passage, author, people[0], words)], people[2], None)


def marks(db, user=None, query="I have anger"):
    """Give the marks of each rule in a new answer, by its code and version."""
    problem = Problem(query, "en", Facts())
    answer = run_engine(db, problem, user, llm=None, embedder=FakeEmbedder())
    return {(r.code, r.version): r.marks for group in answer.groups for r in group.results}


def versions(db, row):
    query = select(Node).where(Node.item_id == row.item_id).order_by(Node.version)
    return list(db.execute(query).scalars())


def updates_of(db, row):
    query = select(RuleUpdate).where(RuleUpdate.rule_item_id == row.item_id)
    return list(db.execute(query.order_by(RuleUpdate.at)).scalars())


def propose(db, rule, actor, evidence=NEW, **fields):
    options = {"trigger": "expert_note", "kind": "adds_condition", **fields}
    return updates.propose_update(db, rule.item_id, evidence=evidence, actor=actor, **options)


# A new text of a source


def test_source_change_marks_rules_stale(db, author, people, passage, rule):
    other = published(db, author, *people, data=rule_data(), label="Other")
    new_text(db, passage, author, people)
    assert (rule.status, other.status) == ("stale", "released")
    [update] = updates_of(db, rule)
    assert (update.trigger, update.kind) == ("source_changed", "replaces_source_text")
    assert (update.rule_version, update.draft_version, update.decision) == (1, 2, None)
    assert (update.evidence["passage_item_id"], update.evidence["version"]) == (
        str(passage.item_id),
        2,
    )
    # The rule gets an open review for the new text.
    old, draft = versions(db, rule)
    review = review_of(db, draft)
    assert (review.status, review.risk, review.required_approvals) == ("open", "high", 2)
    assert (draft.data, draft.status, review.author_id) == (old.data, "draft", author.id)
    query = select(AuditEntry.action).where(AuditEntry.target_id == str(rule.item_id))
    assert "knowledge.stale" in db.execute(query).scalars().all()
    assert verify_all_releases(db) == []


def test_the_first_release_of_a_passage_marks_no_rule(db, rule):
    assert (rule.status, updates_of(db, rule)) == ("released", [])


def test_old_version_stays_active_with_pending_mark(db, author, people, passage, rule):
    assert marks(db) == {(rule.code, 1): []}
    new_text(db, passage, author, people)
    assert marks(db) == {(rule.code, 1): ["update pending"]}
    _, draft = versions(db, rule)
    approve(db, draft, *people[:2])
    release(db, draft, people[2])
    assert marks(db) == {(rule.code, 2): []}
    assert (rule.status, draft.status) == ("replaced", "released")


def test_a_rule_of_the_same_release_gets_no_mark(db, author, people, passage, rule):
    second = new_version(db, rule.item_id, 1, cites(passage), author, None)
    approve(db, second, *people[:2])
    refs = [draft_text(db, passage, author, people[0]), ("node", rule.item_id, 2)]
    create_release(db, refs, people[2], None)
    assert (second.status, updates_of(db, rule)) == ("released", [])


@pytest.mark.parametrize("approved", [False, True])
def test_an_approval_from_before_the_change_is_not_sufficient(
    db, author, people, passage, rule, approved
):
    data = cites(passage, do={"text": "Wait."})
    second = new_version(db, rule.item_id, 1, data, author, None)
    approve(db, second, *people[: 2 if approved else 1])
    new_text(db, passage, author, people)
    _, second, third = versions(db, rule)
    assert (second.status, review_of(db, second).status) == ("replaced", "replaced")
    # The work of the author stays in the new draft.
    assert (third.data["do"]["text"], third.status) == ("Wait.", "draft")
    assert updates_of(db, rule)[0].draft_version == 3
    assert error_code(lambda: release(db, second, people[2])) == (409, "not_approved")


def test_two_changes_leave_one_open_draft(db, author, people, passage, rule):
    new_text(db, passage, author, people)
    new_text(db, passage, author, people, "अन्यः पाठः")
    assert [row.status for row in versions(db, rule)] == ["stale", "replaced", "draft"]
    assert [update.draft_version for update in updates_of(db, rule)] == [3, 3]


def test_a_claim_and_a_personal_rule_get_the_mark(db, author, people, passage):
    groups = {"evidence_groups": [[str(passage.item_id)]]}
    claim = published(db, author, *people, type="claim", data=groups)
    personal = make_approved(db, author, data=cites(passage))
    new_text(db, passage, author, people)
    assert (claim.status, personal.status) == ("stale", "stale")
    assert marks(db, author) == {(personal.code, 1): ["update pending"]}
    # A personal rule is private: no draft, no review, and no place in the list.
    assert len(versions(db, personal)) == 1
    assert [row["code"] for row in updates.list_updates(db, 0)] == [claim.code]
    query = select(AuditEntry).where(AuditEntry.target_id == str(personal.item_id))
    [entry] = [e for e in db.execute(query).scalars() if e.action == "knowledge.stale"]
    assert (entry.reason, entry.after_hash) == (None, None)
    stop_personal_rule(db, personal.code, author)
    assert marks(db, author) == {}


# The decisions


def test_a_proposal_waits_with_the_mark_until_the_decision(db, author, reviewer, passage, rule):
    data = cites(passage, condition={"text": "Only with a calm mind."})
    update = propose(db, rule, author, data=data)
    assert (rule.status, update.draft_version) == ("stale", 2)
    updates.decide_update(db, update.id, "reject", reviewer, "Not correct.")
    assert (update.decision, update.decided_by, update.reason) == (
        "reject",
        reviewer.id,
        "Not correct.",
    )
    old, draft = versions(db, rule)
    assert (old.status, draft.status) == ("released", "rejected")
    assert review_of(db, draft).status == "rejected"
    again = lambda: updates.decide_update(db, update.id, "accept", reviewer)  # noqa: E731
    assert error_code(again) == (409, "already_decided")


def test_rejected_evidence_is_not_proposed_again(db, author, reviewer, rule):
    updates.decide_update(db, propose(db, rule, author).id, "reject", reviewer)
    assert propose(db, rule, author) is None
    # A different kind or trigger does not change the evidence.
    assert propose(db, rule, author, kind="narrows", trigger="feedback") is None
    assert (rule.status, len(updates_of(db, rule))) == ("released", 1)


def test_changed_evidence_is_proposed_again(db, author, people, passage, rule):
    first = propose(db, rule, author, passage_item_id=passage.item_id)
    updates.decide_update(db, first.id, "reject", people[0])
    assert propose(db, rule, author, passage_item_id=passage.item_id) is None
    assert propose(db, rule, author, evidence=f"{NEW} See verse 3.") is not None
    # A new text of the passage is also different evidence.
    new_text(db, passage, author, people)
    second = propose(db, rule, author, passage_item_id=passage.item_id)
    assert second.evidence_hash != first.evidence_hash


def test_the_same_open_evidence_is_refused(db, author, rule):
    propose(db, rule, author)
    assert error_code(lambda: propose(db, rule, author)) == (409, "update_exists")


def test_a_rejected_draft_rejects_its_update(db, author, reviewer, passage, rule):
    update = propose(db, rule, author, data=cites(passage))
    updates.decide_update(db, update.id, "accept", reviewer)
    decide(db, review_of(db, versions(db, rule)[1]).id, reviewer, "reject", "No.")
    assert (update.decision, update.reason, rule.status) == ("reject", "No.", "released")
    assert propose(db, rule, author, data=cites(passage)) is None


def test_a_rejection_does_not_answer_a_new_source_text(db, author, people, passage, rule):
    new_text(db, passage, author, people)
    updates.decide_update(db, updates_of(db, rule)[0].id, "reject", people[0])
    assert (rule.status, versions(db, rule)[1].status) == ("stale", "rejected")


def test_accept_needs_the_usual_review_and_release(db, author, people, passage, rule):
    update = propose(db, rule, author, data=cites(passage))
    updates.decide_update(db, update.id, "accept", people[0])
    _, draft = versions(db, rule)
    assert (rule.status, draft.status) == ("stale", "draft")
    assert error_code(lambda: release(db, draft, people[2])) == (409, "not_approved")
    approve(db, draft, *people[:2])
    release(db, draft, people[2])
    assert (rule.status, draft.status) == ("replaced", "released")


def test_edit_replaces_the_draft(db, author, expert, passage, rule):
    update = propose(db, rule, author, data=cites(passage))
    assert error_code(lambda: updates.decide_update(db, update.id, "edit", expert)) == (
        422,
        "invalid_data",
    )
    data = cites(passage, do={"text": "Wait."})
    updates.decide_update(db, update.id, "edit", expert, None, data)
    assert [row.status for row in versions(db, rule)] == ["stale", "replaced", "draft"]
    third = versions(db, rule)[2]
    assert (update.draft_version, third.data["do"]["text"]) == (3, "Wait.")
    # The expert is an author now.
    call = lambda: decide(db, review_of(db, third).id, expert, "approve", None)  # noqa: E731
    assert error_code(call) == (403, "author_cannot_approve")


def test_keep_both_makes_two_rules(db, author, expert, passage, rule):
    data = cites(passage, do={"text": "Speak."})
    update = propose(db, rule, author, kind="contradicts", data=data)
    updates.decide_update(db, update.id, "keep_both", expert, "Two schools.")
    old, draft = versions(db, rule)
    assert (old.status, draft.status) == ("released", "replaced")
    query = select(Node).where(Node.type == "rule", Node.item_id != rule.item_id)
    other = db.execute(query).scalar_one()
    assert (other.version, other.status, other.data) == (1, "draft", draft.data)
    assert other.code != rule.code
    assert review_of(db, other).status == "open"


def test_ask_expert_keeps_the_update_open(db, author, reviewer, expert, passage, rule):
    update = propose(db, rule, author, data=cites(passage))
    updates.decide_update(db, update.id, "ask_expert", reviewer, "Which school?")
    assert [row["id"] for row in updates.list_updates(db, 0)] == [update.id]
    updates.decide_update(db, update.id, "accept", expert)
    assert (update.decision, updates.list_updates(db, 0)) == ("accept", [])


def test_no_change_gives_no_mark(db, author, reviewer, rule):
    update = propose(db, rule, author, kind="no_change")
    assert rule.status == "released"
    updates.decide_update(db, update.id, "accept", reviewer)
    assert (rule.status, update.decision) == ("released", "accept")


def test_an_update_needs_a_draft_and_an_approver_of_the_area(db, author, reviewer, rule):
    update = propose(db, rule, author)
    for decision in ("accept", "keep_both"):
        call = lambda: updates.decide_update(db, update.id, decision, reviewer)  # noqa: B023, E731
        assert error_code(call) == (409, "no_draft")
    stranger = make_user(db, "expert", area="mathematics", totp=True)
    for actor in (author, stranger):
        call = lambda: updates.decide_update(db, update.id, "reject", actor)  # noqa: B023, E731
        assert error_code(call) == (403, "forbidden")


def test_an_update_of_an_old_version_is_closed(db, author, people, passage, rule):
    update = propose(db, rule, author)
    second = new_version(db, rule.item_id, 1, cites(passage), author, None)
    approve(db, second, *people[:2])
    release(db, second, people[2])
    call = lambda: updates.decide_update(db, update.id, "reject", people[0])  # noqa: E731
    assert error_code(call) == (409, "stale_version")
    assert updates.list_updates(db, 0) == []


def test_a_personal_or_an_unreleased_rule_gets_no_proposal(db, author, passage):
    personal = make_approved(db, author, data=cites(passage))
    assert error_code(lambda: propose(db, personal, author)) == (404, "not_found")
    draft = make(db, author)
    assert error_code(lambda: propose(db, draft, author)) == (409, "not_active")


# The suspension and the rollback


def test_suspend_works_on_next_request(db, author, people, passage, rule):
    second = new_version(db, rule.item_id, 1, cites(passage), author, None)
    approve(db, second, *people[:2])
    release(db, second, people[2])
    reader = make_user(db, "reader")
    problem = Problem("I have anger", "en", Facts())
    answer = run_engine(db, problem, reader, llm=None, embedder=FakeEmbedder(), store=True)
    assert marks(db) == {(rule.code, 2): []}
    updates.suspend(db, rule.code, "Possibly unsafe.", people[2])
    assert marks(db) == {}
    old = get_answer(db, answer.id, user_id=reader.id)
    assert old.groups[0].results[0].marks == ["rule removed"]
    # As with a personal rule, no version stays in use.
    assert [row.status for row in versions(db, rule)] == ["suspended", "suspended"]
    call = lambda: updates.suspend(db, rule.code, "Again.", people[2])  # noqa: E731
    assert error_code(call) == (409, "not_active")


def test_an_older_version_cannot_come_after_a_suspended_one(db, author, people, passage, rule):
    second = new_version(db, rule.item_id, 1, cites(passage), author, None)
    approve(db, second, *people[:2])
    third = new_version(db, rule.item_id, 2, cites(passage), author, None)
    approve(db, third, *people[:2])
    release(db, third, people[2])
    updates.suspend(db, rule.code, "Possibly unsafe.", people[2])
    assert second.status == "approved"
    assert error_code(lambda: release(db, second, people[2])) == (409, "older_version")
    assert rule.item_id not in [row["item_id"] for row in list_candidates(db)]


def test_rollback_keeps_history(db, author, people, passage, rule):
    second = new_version(db, rule.item_id, 1, cites(passage, do={"text": "X."}), author, None)
    approve(db, second, *people[:2])
    release(db, second, people[2])
    updates.suspend(db, rule.code, "Wrong.", people[2])
    first_data = dict(rule.data)
    third = updates.rollback(db, rule.code, 1, "Version 2 is wrong.", people[2])
    assert (third.version, third.status, third.data) == (3, "draft", first_data)
    assert [row.version for row in versions(db, rule)] == [1, 2, 3]
    assert marks(db) == {}
    # The usual review and release. The author of the rollback cannot release it.
    approve(db, third, *people[:2])
    assert error_code(lambda: release(db, third, people[2])) == (403, "releaser_not_independent")
    release(db, third, make_user(db, "superadmin", totp=True))
    assert marks(db) == {(rule.code, 3): []}
    assert [row.status for row in versions(db, rule)] == ["suspended", "suspended", "released"]


def test_a_rollback_needs_an_old_released_version(db, author, releaser, passage, rule):
    new_version(db, rule.item_id, 1, cites(passage), author, None)
    for version, expected in ((1, (409, "already_active")), (2, (404, "not_found"))):
        call = lambda: updates.rollback(db, rule.code, version, "R", releaser)  # noqa: B023, E731
        assert error_code(call) == expected


def test_only_a_superadmin_suspends_a_shared_rule(client, db, author, releaser, passage, rule):
    personal = make_approved(db, author, data=cites(passage))
    headers = login_as(client, author)
    url = f"/api/v1/knowledge/{rule.code}/suspend"
    assert client.post(url, json={"reason": "R"}, headers=headers).status_code == 403
    assert error_code(lambda: updates.suspend(db, rule.code, "R", author)) == (403, "forbidden")
    headers = login_as(client, releaser)
    assert client.post(url, json={"reason": " "}, headers=headers).status_code == 422
    other = f"/api/v1/knowledge/{personal.code}/suspend"
    assert client.post(other, json={"reason": "R"}, headers=headers).status_code == 404
    shown = client.post(url, json={"reason": "R"}, headers=headers)
    assert (shown.status_code, shown.json()["status"]) == (200, "suspended")
    body = {"reason": "R", "to_version": 1}
    url = f"/api/v1/knowledge/{rule.code}/rollback"
    assert client.post(url, json=body, headers=headers).json()["version"] == 2


def test_the_update_routes(client, db, author, reviewer, passage, rule):
    url = "/api/v1/rule-updates"
    body = {
        "rule_item_id": str(rule.item_id),
        "trigger": "new_text",
        "kind": "adds_exception",
        "evidence": NEW,
        "passage_item_id": str(passage.item_id),
        "data": cites(passage, exception={"text": "In danger, speak."}),
    }
    headers = login_as(client, reviewer)
    assert client.post(url, json=body, headers=headers).status_code == 403
    headers = login_as(client, author)
    # Only the system gives the trigger of a changed source.
    wrong = {**body, "trigger": "source_changed"}
    assert client.post(url, json=wrong, headers=headers).status_code == 422
    made = client.post(url, json=body, headers=headers)
    assert made.status_code == 201, made.text
    [shown] = client.get(url).json()
    assert shown == made.json()
    assert (shown["code"], shown["old"]["version"], shown["new"]["version"]) == (rule.code, 1, 2)
    assert shown["new"]["data"]["exception"]["text"] == "In danger, speak."
    headers = login_as(client, reviewer)
    # The reviewer judges the verse first (R5).
    [hidden] = client.get(url).json()
    assert hidden["old"] == shown["old"]
    assert (hidden["new"]["label"], hidden["new"]["data"]) == (None, None)
    assert (hidden["new"]["version"], hidden["new"]["judgement_needed"]) == (2, True)
    assert hidden["new"]["source_passage_ids"] == [str(passage.item_id)]
    judgement = f"/api/v1/review/{hidden['new']['review_item_id']}/judgement"
    client.post(judgement, json={"judgement": "It is about anger."}, headers=headers)
    assert client.get(url).json() == [shown]
    decision = f"{url}/{shown['id']}/decision"
    done = client.post(decision, json={"decision": "reject", "draft_version": 2}, headers=headers)
    assert (done.status_code, done.json()["decision"]) == (200, "reject")
    headers = login_as(client, author)
    again = client.post(url, json=body, headers=headers)
    assert (again.status_code, again.json()["error"]["code"]) == (409, "evidence_rejected")
    assert client.get(url).json() == []


@pytest.mark.parametrize("choice", ["accept", "edit", "reject", "keep_both", "ask_expert"])
def test_a_decision_is_about_the_draft_that_the_page_read(
    client, db, author, reviewer, passage, rule, choice
):
    update = propose(db, rule, author, data=cites(passage))
    second = new_version(db, rule.item_id, 2, cites(passage), author, None)
    headers = login_as(client, reviewer)
    [shown] = client.get("/api/v1/rule-updates").json()
    judgement = f"/api/v1/review/{shown['new']['review_item_id']}/judgement"
    client.post(judgement, json={"judgement": "It is about anger."}, headers=headers)
    url = f"/api/v1/rule-updates/{update.id}/decision"
    body = {"decision": choice, **({"data": cites(passage)} if choice == "edit" else {})}
    for old in (2, None):
        wrong = client.post(url, json={**body, "draft_version": old}, headers=headers)
        assert (wrong.status_code, wrong.json()["error"]["code"]) == (409, "stale_version")
    # A page that does not tell what it read is also wrong.
    assert client.post(url, json=body, headers=headers).status_code == 422
    db.refresh(update)
    assert (update.decision, update.draft_version, second.status) == (None, 3, "draft")
    done = client.post(url, json={**body, "draft_version": 3}, headers=headers)
    assert (done.status_code, done.json()["decision"]) == (200, choice)


def test_a_decision_on_an_update_with_no_draft_has_a_null_version(
    client, db, author, reviewer, rule
):
    update = propose(db, rule, author)
    headers = login_as(client, reviewer)
    url = f"/api/v1/rule-updates/{update.id}/decision"
    body = {"decision": "reject", "draft_version": 2}
    assert client.post(url, json=body, headers=headers).status_code == 409
    body["draft_version"] = None
    assert client.post(url, json=body, headers=headers).status_code == 200


def test_a_review_decision_cannot_approve_a_newer_version(
    client, db, author, reviewer, passage, rule
):
    """Each version has its own review item. A new version closes the item of the old one."""
    propose(db, rule, author, data=cites(passage))
    review = db.execute(
        select(ReviewItem.id).where(ReviewItem.item_id == rule.item_id, ReviewItem.version == 2)
    ).scalar_one()
    second = new_version(db, rule.item_id, 2, cites(passage), author, None)
    headers = login_as(client, reviewer)
    url = f"/api/v1/review/{review}/decision"
    refused = client.post(url, json={"decision": "approve"}, headers=headers)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "not_open")
    assert second.status == "draft"


# What the update page needs


def add_run(db, author, results, name="Gita", version=1):
    """Store a run of an engine set. Each result has the rule versions of one case."""
    row = CaseSet(name=name, version=version, kind="engine", label="L")
    db.add(row)
    db.flush()
    run = SetRun(set_id=row.id, path="engine", git_version="g", status="failed", metrics={})
    db.add(run)
    db.flush()
    for number, (passed, used) in enumerate(results, start=1):
        case = SetCase(set_id=row.id, position=number, key=f"case-{number}", data={})
        db.add(case)
        db.flush()
        actual = {"rule_versions": {str(rule.item_id): v for rule, v in used}}
        db.add(
            CaseResult(run_id=run.id, case_id=case.id, passed=passed, expected={}, actual=actual)
        )
    db.flush()
    return run


def test_an_update_has_the_test_results_of_the_two_versions(db, author, people, passage, rule):
    other = published(db, author, *people, data=rule_data(), label="Other")
    propose(db, rule, author, data=cites(passage))
    [shown] = updates.list_updates(db, 0)
    assert (shown["old"]["tests"], shown["new"]["tests"]) == ([], [])
    add_run(db, author, [(False, [(rule, 1)])])
    new = add_run(
        db,
        author,
        [(True, [(rule, 1), (other, 1)]), (False, [(rule, 1)]), (False, [(other, 1)])],
        version=2,
    )
    second = add_run(db, author, [(True, [(rule, 2)])], name="Food")
    [shown] = updates.list_updates(db, 0)
    # Only the newest run of each set, and only the cases in which the engine examined the version.
    assert shown["old"]["tests"] == [
        {
            "run_id": new.id,
            "set": "Gita",
            "set_version": 2,
            "status": "failed",
            "at": new.created_at,
            "cases": 2,
            "passed": 1,
            "failed": ["case-2"],
        }
    ]
    assert [test["run_id"] for test in shown["new"]["tests"]] == [second.id]


def test_the_versions_tell_which_ones_had_a_release(client, db, author, people, passage, rule):
    second = new_version(db, rule.item_id, 1, cites(passage), author, None)
    approve(db, second, *people[:2])
    release(db, second, people[2])
    updates.suspend(db, rule.code, "Possibly unsafe.", people[2])
    new_version(db, rule.item_id, 2, cites(passage), author, None)
    login_as(client, author)
    shown = client.get(f"/api/v1/knowledge/{rule.code}").json()["versions"]
    assert [row["had_release"] for row in shown] == [True, True, False]
