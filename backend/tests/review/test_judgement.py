# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""A reviewer reads the sources of an item with a high risk, and judges them first (R5)."""

import pytest
from sqlalchemy import event, select

from app.modules.audit.models import AuditEntry
from app.modules.knowledge.links import new_link_version
from app.modules.knowledge.models import Node
from app.modules.knowledge.service import new_version
from app.modules.knowledge.updates import propose_update
from app.modules.review.service import decide
from tests.conftest import login_as, make_user
from tests.knowledge.test_items import (  # pytest fixtures
    AREA,
    approve,
    author,
    expert,
    make,
    passage,
    release,
    releaser,
    review_of,
    reviewer,
    rule_data,
)
from tests.knowledge.test_links import link, people, publish

SECRET = "Wait before you speak."
NAME = "Rule of anger"
JUDGEMENT = "The verse tells that anger comes from desire."


def cited(passage, **fields):
    evidence = [[str(passage.item_id)]]
    return rule_data(do={"text": SECRET}, evidence_groups=evidence, **fields)


@pytest.fixture
def draft(db, author, passage):
    """A shared rule in review. The rule cites a verse."""
    return make(db, author, data=cited(passage), label=NAME)


def url_of(db, row):
    return f"/api/v1/review/{review_of(db, row).id}"


def judge(client, url, headers, text=JUDGEMENT):
    return client.post(f"{url}/judgement", json={"judgement": text}, headers=headers)


def refused(response):
    return response.status_code, response.json()["error"]["code"]


def test_a_reviewer_judges_the_verse_before_the_text_shows(client, db, draft, reviewer, passage):
    headers, url = login_as(client, reviewer), url_of(db, draft)
    pages = (url, "/api/v1/review", "/api/v1/knowledge", f"/api/v1/knowledge/{draft.code}")
    for page in pages:
        shown = client.get(page).text
        assert SECRET not in shown and NAME not in shown, page
    item = client.get(url).json()
    assert (item["judgement_needed"], item["no_source"], item["judgements"]) == (True, False, [])
    assert item["text"] == {
        "ref": draft.code,
        "type": "rule",
        "label": None,
        "text": None,
        "data": None,
        "reason": None,
        "passage": None,
    }
    [source] = item["sources"]
    assert (source["item_id"], source["ref"]) == (str(passage.item_id), passage.ref)
    assert (source["text_dev"], source["status"]) == (passage.text_dev, "released")
    [version] = client.get(f"/api/v1/knowledge/{draft.code}").json()["versions"]
    assert (version["judgement_needed"], version["review_item_id"]) == (True, item["id"])
    assert version["source_passage_ids"] == [str(passage.item_id)]
    assert (version["label"], version["data"], version["reason"]) == (None, None, None)

    decision = {"decision": "approve"}
    early = client.post(f"{url}/decision", json=decision, headers=headers)
    assert refused(early) == (409, "judgement_required")
    judged = judge(client, url, headers)
    assert judged.status_code == 200, judged.text
    shown = judged.json()
    assert (shown["judgement_needed"], shown["text"]["label"]) == (False, NAME)
    assert shown["text"]["data"]["do"]["text"] == SECRET
    assert [(j["approver_id"], j["text"]) for j in shown["judgements"]] == [
        (str(reviewer.id), JUDGEMENT)
    ]
    # A judgement is not a decision.
    assert (shown["approvals"], shown["status"]) == ([], "open")
    for page in pages:
        assert SECRET in client.get(page).text, page
    assert client.post(f"{url}/decision", json=decision, headers=headers).status_code == 200


def test_an_older_draft_of_the_item_also_waits(client, db, draft, author, reviewer):
    """The replaced draft has almost the same text as the draft in the review."""
    row = new_version(db, draft.item_id, 1, {**draft.data, "school": "Yoga"}, author, None)
    headers, page = login_as(client, reviewer), f"/api/v1/knowledge/{draft.code}"
    assert SECRET not in client.get(page).text
    judge(client, url_of(db, row), headers)
    versions = client.get(page).json()["versions"]
    assert [version["data"]["do"]["text"] for version in versions] == [SECRET, SECRET]


READ_ROUTES = [
    "/api/v1/review",
    "/api/v1/review?status=replaced",
    "/api/v1/review?status=open",
    "/api/v1/review?item_type=node",
    "/api/v1/review/{old}",
    "/api/v1/review/{new}",
    "/api/v1/knowledge",
    "/api/v1/knowledge?type=rule",
    "/api/v1/knowledge/{code}",
    "/api/v1/rule-updates",
]


@pytest.fixture
def waiting_update(db, author, people, passage):
    """A released rule with an update. The first draft of the update is replaced by a second one."""
    old = make(db, author, data={**cited(passage), "do": {"text": "Speak."}}, label="Speech")
    approve(db, old, *people[:2])
    release(db, old, people[2])
    update = propose_update(
        db,
        old.item_id,
        trigger="expert_note",
        kind="narrows",
        evidence=f"Add: {SECRET}",
        actor=author,
        data=cited(passage),
    )
    first = db.execute(
        select(Node).where(Node.item_id == old.item_id, Node.version == 2)
    ).scalar_one()
    decide(db, review_of(db, first).id, people[1], "add_detail", f"I like: {SECRET}")
    second = new_version(db, old.item_id, 2, {**first.data, "school": "Yoga"}, author, None)
    names = {
        "code": old.code,
        "old": review_of(db, first).id,
        "new": review_of(db, second).id,
    }
    return update, second, names


@pytest.mark.parametrize("route", READ_ROUTES)
def test_no_read_route_gives_the_text_before_the_judgement(
    client, db, waiting_update, people, route
):
    headers, url = login_as(client, people[0]), route.format(**waiting_update[2])
    assert client.get(url).status_code == 200
    assert SECRET not in client.get(url).text
    judge(client, f"/api/v1/review/{waiting_update[2]['new']}", headers)
    assert SECRET in client.get(url).text


def test_a_replaced_item_tells_which_item_to_judge(client, db, waiting_update, people):
    names = waiting_update[2]
    headers = login_as(client, people[0])
    # The new item is not in this list, and the old item waits for it.
    [old] = client.get("/api/v1/review?status=replaced").json()
    assert (old["id"], old["judgement_needed"]) == (str(names["old"]), True)
    assert old["judgement_item_id"] == str(names["new"])
    assert old["approvals"][0]["note"] is None
    # A closed item takes no judgement and no decision.
    url = f"/api/v1/review/{names['old']}"
    assert refused(judge(client, url, headers)) == (409, "not_open")
    late = client.post(f"{url}/decision", json={"decision": "approve"}, headers=headers)
    assert refused(late) == (409, "not_open")
    judge(client, f"/api/v1/review/{names['new']}", headers)
    assert client.get(url).json()["judgement_item_id"] is None


@pytest.mark.parametrize("choice", ["approve", "reject", "add_detail", "ask_expert"])
def test_no_review_decision_comes_before_the_judgement(client, db, draft, reviewer, choice):
    headers, url = login_as(client, reviewer), url_of(db, draft)
    early = client.post(f"{url}/decision", json={"decision": choice}, headers=headers)
    assert refused(early) == (409, "judgement_required")
    assert SECRET not in early.text and SECRET not in client.get(url).text


@pytest.mark.parametrize("choice", ["accept", "edit", "reject", "keep_both", "ask_expert"])
def test_no_update_decision_comes_before_the_judgement(
    client, db, waiting_update, people, passage, choice
):
    update, second, names = waiting_update
    headers = login_as(client, people[0])
    url = f"/api/v1/rule-updates/{update.id}/decision"
    body = {"decision": choice, "draft_version": 3}
    if choice in ("edit", "keep_both"):
        body["data"] = cited(passage)
    early = client.post(url, json=body, headers=headers)
    assert refused(early) == (409, "judgement_required")
    assert SECRET not in early.text
    assert SECRET not in client.get("/api/v1/rule-updates").text
    db.refresh(update)
    assert (update.decision, second.status) == (None, "draft")
    judge(client, f"/api/v1/review/{names['new']}", headers)
    done = client.post(url, json=body, headers=headers)
    assert (done.status_code, done.json()["decision"]) == (200, choice)


def test_a_question_to_an_expert_is_not_a_judgement(client, db, draft, reviewer):
    url = url_of(db, draft)
    decide(db, review_of(db, draft).id, reviewer, "ask_expert", None)
    headers = login_as(client, reviewer)
    assert SECRET not in client.get(url).text
    early = client.post(f"{url}/decision", json={"decision": "approve"}, headers=headers)
    assert refused(early) == (409, "judgement_required")


@pytest.mark.parametrize("choice", ["accept", "edit", "reject", "keep_both", "ask_expert"])
def test_an_approved_draft_with_a_newer_draft_also_waits(
    client, db, author, people, passage, choice
):
    """The update stays on the approved draft. Its text shows only after the judgement."""
    old = make(db, author, data={**cited(passage), "do": {"text": "Speak."}}, label="Speech")
    approve(db, old, *people[:2])
    release(db, old, people[2])
    update = propose_update(
        db,
        old.item_id,
        trigger="expert_note",
        kind="adds_condition",
        evidence="A note.",
        actor=author,
        data=cited(passage),
    )
    query = select(Node).where(Node.item_id == old.item_id, Node.version == 2)
    second = db.execute(query).scalar_one()
    approve(db, second, *people[:2])
    third = new_version(db, old.item_id, 2, cited(passage), author, None)
    assert (update.draft_version, second.status, third.status) == (2, "approved", "draft")

    headers = login_as(client, make_user(db, "reviewer", area=AREA, totp=True))
    url = f"/api/v1/rule-updates/{update.id}/decision"
    body = {"decision": choice, "draft_version": 2}
    if choice == "edit":
        body["data"] = cited(passage)
    early = client.post(url, json=body, headers=headers)
    assert SECRET not in early.text
    assert refused(early) == (409, "judgement_required")
    db.refresh(update)
    assert (update.decision, second.status, third.status) == (None, "approved", "draft")
    judge(client, url_of(db, third), headers)
    done = client.post(url, json=body, headers=headers)
    assert (done.status_code, done.json()["decision"]) == (200, choice)


def test_the_evidence_of_an_update_waits_too(client, db, waiting_update, people):
    """The text of the evidence is also the reason of the draft, and it can tell the content."""
    update, _, names = waiting_update
    update.reason = f"Ask: {SECRET}"
    db.flush()
    headers = login_as(client, people[0])
    [shown] = client.get("/api/v1/rule-updates").json()
    assert (shown["evidence"]["text"], shown["reason"]) == (None, None)
    judge(client, f"/api/v1/review/{names['new']}", headers)
    [shown] = client.get("/api/v1/rule-updates").json()
    assert (shown["evidence"]["text"], shown["reason"]) == (f"Add: {SECRET}", update.reason)
    # The view did not change the stored evidence.
    assert update.evidence["text"] == f"Add: {SECRET}"


def test_a_judgement_cannot_change(client, db, draft, reviewer):
    headers, url = login_as(client, reviewer), url_of(db, draft)
    judge(client, url, headers)
    assert refused(judge(client, url, headers, "The rule is right.")) == (409, "already_judged")
    [kept] = client.get(url).json()["judgements"]
    assert kept["text"] == JUDGEMENT
    # The audit log is permanent. A judgement can quote a verse that a person purges later.
    query = select(AuditEntry).where(AuditEntry.action == "review.judgement")
    [entry] = db.execute(query).scalars()
    assert (entry.actor_id, entry.reason, entry.after_hash) == (reviewer.id, None, None)


def test_the_words_of_a_different_reviewer_wait_too(client, db, draft, reviewer, expert):
    url = url_of(db, draft)
    headers = login_as(client, reviewer)
    judge(client, url, headers)
    body = {"decision": "approve", "note": "I agree with the wait."}
    client.post(f"{url}/decision", json=body, headers=headers)
    headers = login_as(client, expert)
    shown = client.get(url)
    assert JUDGEMENT not in shown.text and body["note"] not in shown.text
    assert [a["decision"] for a in shown.json()["approvals"]] == ["approve"]
    after = judge(client, url, headers, "Desire is the cause.").json()
    assert [j["text"] for j in after["judgements"]] == [JUDGEMENT, "Desire is the cause."]
    assert after["approvals"][0]["note"] == body["note"]


def test_only_a_person_who_can_decide_must_judge(client, db, draft, author, reviewer):
    url = url_of(db, draft)
    other_area = make_user(db, "expert", area="jyotisha", totp=True)
    for user in (author, make_user(db, "developer", totp=True), other_area):
        headers = login_as(client, user)
        shown = client.get(url).json()
        assert (shown["judgement_needed"], shown["text"]["label"]) == (False, NAME)
        assert judge(client, url, headers).status_code == 403
    word = make(db, author, type="word", label="kama")
    headers = login_as(client, reviewer)
    normal = client.get(url_of(db, word)).json()
    assert (normal["judgement_needed"], normal["text"]["label"]) == (False, "kama")
    assert refused(judge(client, url_of(db, word), headers)) == (409, "judgement_not_needed")
    # A closed review has no decision that a text can change.
    decide(db, review_of(db, draft).id, reviewer, "reject", None)
    login_as(client, make_user(db, "reviewer", area=AREA, totp=True))
    assert client.get(url).json()["text"]["label"] == NAME


def test_an_author_of_an_older_draft_is_not_asked(client, db, draft, author, releaser):
    """The person wrote a part of the content, so the person cannot decide."""
    second = make_user(db, "developer", totp=True)
    row = new_version(db, draft.item_id, 1, {**draft.data, "school": "Yoga"}, second, None)
    login_as(client, make_user(db, "superadmin", totp=True))
    assert client.get(url_of(db, row)).json()["judgement_needed"] is True
    draft.created_by = releaser.id
    db.flush()
    login_as(client, releaser)
    assert client.get(url_of(db, row)).json()["judgement_needed"] is False


def test_an_item_with_no_verse_tells_this(client, db, author, reviewer, passage):
    node = make(db, author, label=NAME)
    headers, url = login_as(client, reviewer), url_of(db, node)
    shown = client.get(url).json()
    assert (shown["no_source"], shown["sources"], shown["judgement_needed"]) == (True, [], False)
    assert shown["text"]["label"] == NAME
    assert refused(judge(client, url, headers)) == (409, "judgement_not_needed")
    # A deleted verse is not a source.
    gone = make(db, author, data=cited(passage))
    passage.status = "deleted"
    db.flush()
    shown = client.get(url_of(db, gone)).json()
    assert (shown["no_source"], shown["judgement_needed"]) == (True, False)


@pytest.mark.parametrize("text", ["", "  ", "a\x00", "a" * 2001])
def test_a_judgement_needs_a_text(client, db, draft, reviewer, text):
    headers = login_as(client, reviewer)
    assert judge(client, url_of(db, draft), headers, text).status_code == 422
    assert client.get(url_of(db, draft)).json()["judgement_needed"] is True


def test_a_link_also_waits_for_the_judgement(client, db, author, people, passage):
    reviewer = people[0]
    rules = [make(db, author, data=cited(passage), label=NAME) for _ in range(2)]
    for row in rules:
        approve(db, row, *people[:2])
        release(db, row, people[2])
    row = link(db, author, *rules, type="contradicts", evidence_passage_id=passage.item_id)
    headers, url = login_as(client, reviewer), url_of_link(client, row)
    item = client.get(url).json()
    assert (item["risk"], item["judgement_needed"]) == ("high", True)
    assert {name for name, value in item["text"].items() if value is not None} == {
        "evidence_passage_id"
    }
    assert [source["ref"] for source in item["sources"]] == [passage.ref]
    [shown] = client.get(f"/api/v1/knowledge/{rules[0].code}").json()["links"]
    assert (shown["type"], shown["to_item_id"], shown["judgement_needed"]) == (None, None, True)
    assert shown["review_item_id"] == item["id"]
    second = new_link_version(
        db,
        row.item_id,
        1,
        author,
        None,
        from_item_id=row.from_item_id,
        to_item_id=row.to_item_id,
        type="contradicts",
        evidence_passage_id=passage.item_id,
    )
    assert client.get(url).json()["text"]["type"] is None
    url = f"/api/v1/review/{client.get(url).json()['judgement_item_id']}"
    assert client.get(url).json()["version"] == second.version
    assert judge(client, url, headers).json()["text"]["type"] == "contradicts"
    shown = client.get(f"/api/v1/knowledge/{rules[0].code}").json()["links"]
    assert [(s["type"], s["judgement_needed"]) for s in shown] == [("contradicts", False)] * 2


def url_of_link(client, row):
    items = client.get("/api/v1/review", params={"item_type": "link"}).json()
    return f"/api/v1/review/{next(i['id'] for i in items if i['item_id'] == str(row.item_id))}"


def test_the_list_needs_no_query_for_each_item(client, db, author, reviewer, passage):
    login_as(client, reviewer)
    statements = []

    def count(url):
        db.expire_all()
        statements.clear()
        assert client.get(url).status_code == 200
        return len(statements)

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", lambda *args: statements.append(args[2]))
    make(db, author, data=cited(passage))
    few = [count(url) for url in ("/api/v1/review", "/api/v1/knowledge")]
    for _ in range(4):
        make(db, author, data=cited(passage))
    assert [count(url) for url in ("/api/v1/review", "/api/v1/knowledge")] == few
