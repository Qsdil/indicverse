# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""Delete a wrong reference, restore it, and remove its content for all time."""

import json
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text

from app.modules.audit.models import AuditEntry
from app.modules.audit.service import verify_chain
from app.modules.auth.models import User
from app.modules.bin import service
from app.modules.bin.models import BinItem, Notification
from app.modules.engine import run as engine_run
from app.modules.engine.answers import get_answer
from app.modules.engine.models import Situation, StoredAnswer
from app.modules.engine.run import Problem, run_engine
from app.modules.engine.situation import Facts
from app.modules.forge import service as forge
from app.modules.forge.models import ForgeDraft, ForgeJudgement
from app.modules.intake.models import Page
from app.modules.knowledge import updates
from app.modules.knowledge.links import evidence_states, new_link_version
from app.modules.knowledge.models import Link, Node, NodeEmbedding, RuleUpdate
from app.modules.knowledge.service import new_version, stop_personal_rule
from app.modules.ocr.models import OcrRun
from app.modules.quote.models import ConsentedAnswer
from app.modules.quote.service import check_quote
from app.modules.register.models import Edition, SourceFile
from app.modules.releases.service import create_release, verify_all_releases
from app.modules.review.models import Approval, ReviewItem
from app.modules.review.service import decide, judge, list_items
from app.modules.search.embed import FakeEmbedder, embed_items
from app.modules.testing import runner
from app.modules.testing.models import CaseResult, CaseSet, SetCase, SetRun
from app.modules.texts.importer import import_texts
from app.modules.texts.models import (
    Commentary,
    Passage,
    PassagePage,
    TextVersion,
    Translation,
)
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
from tests.knowledge.test_links import link, people, publish
from tests.knowledge.test_updates import marks, new_text, updates_of, versions

WHY = "The number of the verse is wrong."
SAID = {"what": {"text": "Control your anger."}, "do": {"text": "Wait before you speak."}}


@pytest.fixture
def other(db, passage):
    """A second released passage."""
    query = select(Passage).where(Passage.status == "released", Passage.item_id != passage.item_id)
    return db.execute(query.limit(1)).scalar_one()


def groups(*passages):
    """Each argument is a passage, or a list of passages that are necessary together."""
    lists = [item if isinstance(item, list) else [item] for item in passages]
    return [[str(row.item_id) for row in group] for group in lists]


def rule_of(db, author, people, *passages, label="Anger", **data):
    data = rule_data(**{**SAID, **data}, evidence_groups=groups(*passages))
    return published(db, author, *people, data=data, label=label)


def delete(db, row, actor, item_type="passage", reason=WHY):
    token = service.impact(db, item_type, row.item_id).token
    return service.delete_item(db, item_type, row.item_id, reason, token, actor)


def purge(db, bin_id, code, actor):
    """Read the lines of the pages, and then purge."""
    token = service.purge_lines(db, bin_id, actor).token
    return service.purge(db, bin_id, code, token, actor)


def quote(db, words):
    return check_quote(db, words, FakeEmbedder()).verdict


def notes_of(db, model, passage):
    query = select(model).where(model.passage_item_id == passage.item_id)
    return list(db.execute(query.order_by(model.item_id)).scalars())


def file_of(db, passage, author, words, code="DEL-2"):
    """The import data of a passage in a second edition of the same source."""
    source_id = db.get(Edition, passage.edition_id).source_id
    if db.execute(select(Edition).where(Edition.code == code)).scalar_one_or_none() is None:
        db.add(Edition(source_id=source_id, code=code, title="Second"))
        db.flush()
    passages = [{"ref": passage.ref, "padas": words}]
    return {"edition_code": code, "area": AREA, "passages": passages}


# The delete


def test_delete_removes_from_quote_and_engine(db, author, people, passage):
    rule = rule_of(db, author, people, passage)
    words = passage.text_dev
    assert (quote(db, words), marks(db)) == ("found", {(rule.code, 1): []})
    row = delete(db, passage, people[2])
    assert (row.item_id, row.ref, row.reason, row.area) == (
        passage.item_id,
        passage.ref,
        WHY,
        AREA,
    )
    assert (quote(db, words), marks(db)) == ("not_found", {})
    # The translations of the passage go with it.
    translations = notes_of(db, Translation, passage)
    assert translations and {row.status for row in translations} == {"deleted"}
    query = select(AuditEntry).where(AuditEntry.action == "bin.delete")
    entry = db.execute(query).scalar_one()
    assert (entry.actor_id, entry.target_id, entry.reason) == (
        people[2].id,
        str(passage.item_id),
        WHY,
    )
    assert verify_all_releases(db) == []


def test_a_deleted_translation_keeps_its_passage(db, author, people, passage):
    rule = rule_of(db, author, people, passage)
    row = notes_of(db, Translation, passage)[0]
    assert service.impact(db, "translation", row.item_id).rules == []
    delete(db, row, author, "translation")
    assert (row.status, passage.status, rule.status) == ("deleted", "released", "released")
    assert quote(db, passage.text_dev) == "found"


def test_rule_with_no_support_is_suspended(db, author, people, passage, other):
    alone = rule_of(db, author, people, passage)
    together = rule_of(db, author, people, [passage, other], label="Together")
    claim = published(db, author, *people, type="claim", data={"evidence_groups": groups(passage)})
    found = service.impact(db, "passage", passage.item_id)
    assert {entry["code"]: entry["effect"] for entry in found.rules} == {
        alone.code: "suspended",
        together.code: "suspended",
    }
    assert {"type": "claim", "code": claim.code, "version": 1, "effect": "suspended"} in (
        found.summaries
    )
    delete(db, passage, author)
    assert [row.status for row in (alone, together, claim)] == ["suspended"] * 3


def test_rule_with_other_support_is_stale(db, author, people, passage, other):
    line = {"text": "Anger is an enemy.", "label": "TEXT", "passage_item_id": str(passage.item_id)}
    rule = rule_of(db, author, people, passage, other, why=line)
    delete(db, passage, author)
    assert rule.status == "stale"
    assert marks(db) == {(rule.code, 1): ["update pending", "reference removed"]}
    # The draft of the review does not depend on the deleted passage.
    draft = versions(db, rule)[1]
    assert draft.data["evidence_groups"] == groups(other)
    assert (draft.data["why"]["text"], draft.data["do"]) == ("Not stated", rule.data["do"])
    assert (draft.status, review_of(db, draft).status) == ("draft", "open")
    [update] = updates_of(db, rule)
    assert (update.trigger, update.draft_version) == ("reference_removed", 2)
    approve(db, draft, *people[:2])
    release(db, draft, people[2])
    assert marks(db) == {(rule.code, 2): []}


def test_a_link_and_a_personal_rule_lose_their_evidence(db, author, people, passage, other):
    ends = [make(db, author, type="word") for _ in range(2)]
    row = link(db, author, *ends, evidence_passage_id=passage.item_id)
    publish(db, [*ends, row], people)
    data = {**SAID, "evidence_groups": groups(passage)}
    alone = make_approved(db, author, data=rule_data(**data))
    both = make_approved(
        db, author, data=rule_data(**{**data, "evidence_groups": groups(passage, other)})
    )
    found = service.impact(db, "passage", passage.item_id)
    # A personal rule is private: only the number is there.
    assert (found.links, found.rules, found.personal_rules) == ([str(row.item_id)], [], 2)
    removed = delete(db, passage, people[2])
    assert (row.status, alone.status, both.status) == ("suspended", "suspended", "stale")
    assert alone.code not in json.dumps(removed.impact)
    service.restore(db, removed.id, "Correct.", people[2])
    assert (row.status, alone.status, both.status) == ("released", "approved", "approved")


def test_old_answer_shows_removed_reference(db, author, people, passage, other):
    rule = rule_of(db, author, people, passage, other)
    alone = rule_of(db, author, people, passage, label="Anger alone")
    reader = make_user(db, "reader")
    problem = Problem("I have anger", "en", Facts())
    answer = run_engine(db, problem, reader, llm=None, embedder=FakeEmbedder(), store=True)
    assert service.impact(db, "passage", passage.item_id).answers == 1
    delete(db, passage, author)
    old = get_answer(db, answer.id, user_id=reader.id)
    shown = {row.code: row for group in old.groups for row in group.results}
    assert shown[rule.code].marks == ["update pending", "reference removed"]
    assert [row.ref for row in shown[rule.code].passages] == [other.ref]
    assert shown[alone.code].marks == ["rule removed"]


def test_developer_delete_notifies(client, db, author, people, passage):
    stranger = make_user(db, "expert", area="mathematics", totp=True)
    row = delete(db, passage, author)
    found = {n.user_id: n.data for n in db.execute(select(Notification)).scalars()}
    assert {people[1].id, people[2].id} <= found.keys()
    assert found.keys().isdisjoint({stranger.id, author.id, people[0].id})
    assert found[people[1].id]["bin_id"] == str(row.id)
    login_as(client, people[1])
    [shown] = client.get("/api/v1/notifications").json()
    assert (shown["kind"], shown["data"]["ref"]) == ("reference_deleted", passage.ref)
    login_as(client, stranger)
    assert client.get("/api/v1/notifications").json() == []


def test_a_superadmin_delete_does_not_notify(db, people, passage):
    delete(db, passage, people[2])
    assert db.execute(select(Notification)).first() is None


def test_reviewer_cannot_delete(client, db, author, people, passage):
    for user in (*people[:2], make_user(db, "reader")):
        assert error_code(lambda user=user: delete(db, passage, user)) == (403, "forbidden")
    row = delete(db, passage, author)
    for user in people[:2]:
        call = lambda user=user: service.restore(db, row.id, "R", user)  # noqa: E731
        assert error_code(call) == (403, "forbidden")
        headers = login_as(client, user)
        body = {
            "item_type": "passage",
            "item_id": str(passage.item_id),
            "reason": "R",
            "impact_token": "x",
        }
        assert client.post("/api/v1/bin", json=body, headers=headers).status_code == 403
        assert client.get("/api/v1/bin").status_code == 403


def test_changed_impact_stops_delete(client, db, author, people, passage):
    headers = login_as(client, author)
    url = f"/api/v1/bin/impact/passage/{passage.item_id}"
    token = client.get(url).json()["token"]
    rule = rule_of(db, author, people, passage)
    body = {
        "item_type": "passage",
        "item_id": str(passage.item_id),
        "reason": WHY,
        "impact_token": token,
    }
    refused = client.post("/api/v1/bin", json=body, headers=headers)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "impact_changed")
    db.expire_all()
    assert (passage.status, rule.status) == ("released", "released")
    body["impact_token"] = client.get(url).json()["token"]
    done = client.post("/api/v1/bin", json=body, headers=headers)
    assert done.status_code == 201, done.text
    assert [row["id"] for row in client.get("/api/v1/bin").json()] == [done.json()["id"]]
    assert client.get(url).status_code == 409


def test_the_reason_must_not_have_the_text(db, author, passage):
    call = lambda: delete(db, passage, author, reason=f"Wrong: {passage.text_dev}")  # noqa: E731
    assert error_code(call) == (422, "reason_has_content")
    assert passage.status == "released"


def test_a_deleted_passage_gets_no_new_version_and_no_new_rule(db, author, people, passage, other):
    waiting = make(db, author, data=rule_data(evidence_groups=groups(passage)))
    approve(db, waiting, *people[:2])
    ends = [make(db, author, type="word") for _ in range(2)]
    row = link(db, author, *ends, evidence_passage_id=passage.item_id)
    delete(db, passage, author)
    call = lambda: edit_passage(db, passage.item_id, ["नया"], author, "developer")  # noqa: E731
    assert error_code(call) == (404, "not_found")
    data = rule_data(evidence_groups=groups(passage))
    assert error_code(lambda: make(db, author, data=data)) == (422, "unknown_passage")
    # An approval from before the delete does not help.
    assert error_code(lambda: release(db, waiting, people[2])) == (409, "reference_removed")
    assert error_code(lambda: publish(db, [*ends, row], people)) == (409, "reference_removed")


def test_an_open_review_closes_and_opens_again(db, author, people, passage):
    draft = edit_passage(db, passage.item_id, ["नया पाठः"], author, "developer")
    query = select(ReviewItem).where(
        ReviewItem.item_id == passage.item_id, ReviewItem.version == draft.version
    )
    review = db.execute(query).scalar_one()
    row = delete(db, passage, people[2])
    assert (draft.status, review.status) == ("deleted", "replaced")
    service.restore(db, row.id, "Correct.", people[2])
    assert (draft.status, review.status, passage.status) == ("draft", "open", "released")


# The import


def test_deleted_reference_cannot_be_imported(db, author, passage):
    row = delete(db, passage, author)
    right, wrong = ["शुद्धः पाठः"], passage.padas
    for words in (right, wrong):
        data = file_of(db, passage, author, words)
        call = lambda data=data: import_texts(db, data, author, "developer")  # noqa: E731
        assert error_code(call) == (409, "reference_blocked")
    # The same reference of a different source is not blocked.
    service.allow_import(db, row.id, "The correct text comes.", author)
    data = file_of(db, passage, author, wrong)
    assert error_code(lambda: import_texts(db, data, author, "developer")) == (
        409,
        "reference_blocked",
    )
    # The corrected text goes into the first edition too.
    data = {**file_of(db, passage, author, right)}
    data["edition_code"] = db.get(Edition, passage.edition_id).code
    assert import_texts(db, data, author, "developer").passages == 1
    # Now a restore would give two passages with one reference.
    call = lambda: service.restore(db, row.id, "R", author)  # noqa: E731
    assert error_code(call) == (409, "ref_exists")


def test_a_deleted_translation_cannot_be_imported(db, author, passage):
    row = notes_of(db, Translation, passage)[0]
    words = row.text
    delete(db, row, author, "translation")
    entry = {"ref": passage.ref, "language": "en", "translator": "A", "text": words}
    data = {
        "edition_code": db.get(Edition, passage.edition_id).code,
        "area": AREA,
        "translations": [entry],
    }
    call = lambda: import_texts(db, data, author, "developer")  # noqa: E731
    assert error_code(call) == (409, "reference_blocked")
    entry["text"] = "A corrected translation."
    assert import_texts(db, data, author, "developer").translations == 1


# The restore


def test_restore_brings_back_item(db, author, people, passage, other):
    alone = rule_of(db, author, people, passage)
    both = rule_of(db, author, people, passage, other, label="Anger 2")
    words = passage.text_dev
    row = delete(db, passage, author)
    # Another release makes a new search index without the passage.
    publish(db, [make(db, author, type="word")], people)
    assert quote(db, words) == "not_found"
    service.restore(db, row.id, "The number is correct.", author)
    assert quote(db, words) == "found"
    assert marks(db) == {(alone.code, 1): [], (both.code, 1): []}
    assert [v.status for v in versions(db, both)] == ["released", "replaced"]
    assert {n.status for n in notes_of(db, Translation, passage)} == {"released"}
    assert (row.restored_by, row.restore_reason) == (author.id, "The number is correct.")
    assert error_code(lambda: service.restore(db, row.id, "R", author)) == (409, "not_in_bin")
    # The block is away, and a second delete is possible.
    delete(db, passage, author)
    assert (passage.status, alone.status) == ("deleted", "suspended")


def test_the_draft_of_a_person_stays_after_a_restore(db, author, people, passage, other):
    rule = rule_of(db, author, people, passage, other)
    row = delete(db, passage, people[2])
    data = rule_data(do={"text": "Wait."}, evidence_groups=groups(other))
    new_version(db, rule.item_id, 2, data, author, None)
    service.restore(db, row.id, "Correct.", people[2])
    assert [v.status for v in versions(db, rule)] == ["released", "replaced", "draft"]


def test_two_deletes_and_two_restores(db, author, people, passage, other):
    """The evidence decides, not the sequence of the restores."""
    needs_both = rule_of(db, author, people, [passage, other])
    needs_one = rule_of(db, author, people, passage, other, label="Anger 2")
    first = delete(db, passage, author)
    second = delete(db, other, author)
    assert (needs_both.status, needs_one.status) == ("suspended", "suspended")
    service.restore(db, first.id, "R", author)
    # One passage is sufficient for the second rule, but its other passage is still away.
    assert (needs_both.status, needs_one.status) == ("suspended", "stale")
    service.restore(db, second.id, "R", author)
    assert (needs_both.status, needs_one.status) == ("released", "released")


def test_a_restore_does_not_replace_a_newer_version(db, author, people, passage, other):
    rule = rule_of(db, author, people, passage)
    row = delete(db, passage, author)
    data = rule_data(**SAID, evidence_groups=groups(other))
    second = new_version(db, rule.item_id, 1, data, author, None)
    approve(db, second, *people[:2])
    release(db, second, people[2])
    service.restore(db, row.id, "R", author)
    assert (rule.status, second.status) == ("replaced", "released")


def test_a_restore_does_not_start_a_stopped_rule(db, author, people, passage, other):
    personal = make_approved(db, author, data=rule_data(**SAID, evidence_groups=groups(passage)))
    shared = rule_of(db, author, people, passage, other)
    row = delete(db, passage, author)
    stop_personal_rule(db, personal.code, author)
    updates.suspend(db, shared.code, "Unsafe.", people[2])
    service.restore(db, row.id, "R", author)
    assert (personal.status, shared.status) == ("suspended", "suspended")


def second_version(db, author, people, rule, *passages):
    """Release a new version of the rule with other evidence."""
    data = rule_data(**SAID, evidence_groups=groups(*passages))
    row = new_version(db, rule.item_id, versions(db, rule)[-1].version, data, author, None)
    approve(db, row, *people[:2])
    release(db, row, people[2])
    return row


def test_a_restore_does_not_start_a_rule_that_a_superadmin_suspended_later(
    db, author, people, passage, other
):
    """The delete suspends version 1, and the superadmin suspends version 2 (K67)."""
    rule = rule_of(db, author, people, passage)
    row = delete(db, passage, author)
    second = second_version(db, author, people, rule, other)
    updates.suspend(db, rule.code, "Unsafe.", people[2])
    service.restore(db, row.id, "R", author)
    assert (rule.status, second.status, marks(db)) == ("suspended", "suspended", {})
    # Only a new release starts the rule.
    third = second_version(db, author, people, rule, passage)
    assert marks(db) == {(rule.code, third.version): []}


def test_a_superadmin_suspends_a_rule_that_a_delete_suspended(db, author, people, passage):
    rule = rule_of(db, author, people, passage)
    row = delete(db, passage, author)
    assert updates.suspend(db, rule.code, "Unsafe.", people[2]) is rule
    query = select(AuditEntry).where(AuditEntry.action == "knowledge.suspend")
    assert db.execute(query).scalar_one().reason == "Unsafe."
    # The second call has nothing to stop.
    call = lambda: updates.suspend(db, rule.code, "Unsafe.", people[2])  # noqa: E731
    assert error_code(call) == (409, "not_active")
    service.restore(db, row.id, "R", author)
    assert (rule.status, marks(db)) == ("suspended", {})


def test_a_restore_does_not_replace_a_newer_version_of_a_link(db, author, people, passage, other):
    ends = [make(db, author, type="word") for _ in range(2)]
    first = link(db, author, *ends, evidence_passage_id=passage.item_id)
    publish(db, [*ends, first], people)
    row = delete(db, passage, author)
    second = new_link_version(
        db,
        first.item_id,
        1,
        author,
        "The old source is deleted.",
        from_item_id=ends[0].item_id,
        to_item_id=ends[1].item_id,
        type=first.type,
        evidence_passage_id=other.item_id,
    )
    review = select(ReviewItem).where(
        ReviewItem.item_id == second.item_id, ReviewItem.version == second.version
    )
    review = db.execute(review).scalar_one()
    for person in people[: review.required_approvals]:
        decide(db, review.id, person, "approve", None)
    create_release(db, [("link", second.item_id, second.version)], people[2], None)
    service.restore(db, row.id, "R", author)
    assert (passage.status, first.status, second.status) == ("released", "replaced", "released")


# The purge


def columns_with(db, words):
    """Search each text and JSON column of the catalog. A new table is also in this search."""
    columns = db.execute(
        text(
            "SELECT c.table_schema, c.table_name, c.column_name"
            " FROM information_schema.columns c JOIN information_schema.tables t"
            " USING (table_schema, table_name)"
            " WHERE c.table_schema NOT IN ('pg_catalog', 'information_schema')"
            " AND t.table_type = 'BASE TABLE' AND (c.data_type IN"
            " ('text', 'character varying', 'character', 'json', 'jsonb')"
            " OR c.udt_name IN ('_text', '_varchar', '_bpchar', '_jsonb'))"
        )
    ).all()
    assert len(columns) > 100
    found = set()
    for schema, table, column in columns:
        for word in words:
            query = text(
                f'SELECT count(*) FROM "{schema}"."{table}"'
                f' WHERE strpos(lower("{column}"::text), lower(:word)) > 0'
            )
            if db.execute(query, {"word": word}).scalar_one():
                found.add(f"{schema}.{table}.{column}")
    return found


PADAS = ["क्रोधाद्भवति परीक्षावाक्यम्", "सम्मोहात्स्मृतिपरीक्षणम्"]
MEANING = "From anger comes the unusual test delusion of the mind."
NOTE = "Shankara explains this unusual test verse with a long note."
KEPT = "अन्यः श्लोकः तिष्ठति"


@pytest.fixture
def spread(db, author, people, passage, other):
    """Release a passage with unusual words, and put its content in each place that can hold it."""
    reviewer, expert, superadmin = people
    edition = db.get(Edition, passage.edition_id)
    data = {
        "edition_code": edition.code,
        "area": AREA,
        "passages": [{"ref": "BG 90.1", "padas": PADAS}],
        "translations": [{"ref": "BG 90.1", "language": "en", "translator": "T", "text": MEANING}],
        "commentaries": [
            {
                "ref": "BG 90.1",
                "commentator": "S",
                "school": "Advaita",
                "language": "en",
                "text": NOTE,
            }
        ],
    }
    item_id = import_texts(db, data, author, "developer").item_ids["BG 90.1"]
    refs = []
    for item in db.execute(select(ReviewItem).where(ReviewItem.status == "open")).scalars().all():
        decide(db, item.id, reviewer, "approve", None)
        refs.append((item.item_type, item.item_id, item.version))
        note = select(Approval).where(Approval.review_item_id == item.id)
        db.execute(note).scalar_one().note = f"I read: {PADAS[0]}"
    create_release(db, refs, superadmin, None)
    embed_items(db, {"items": [list(map(str, r[:2])) + [r[2]] for r in refs]}, FakeEmbedder())
    row = db.execute(select(Passage).where(Passage.item_id == item_id)).scalar_one()
    verse = {"text": PADAS[0], "label": "TEXT", "passage_item_id": str(item_id)}
    said = {
        "text": "Anger takes the memory away.",
        "label": "COMMENTATOR",
        "passage_item_id": str(item_id),
    }

    # The knowledge items: active, old, draft, and personal.
    rule = rule_of(db, author, people, row, other, why=verse, how=said, voice={"text": MEANING})
    plain = rule_of(db, author, people, row, other, label="Plain")
    named = rule_of(db, author, people, row, label=f"Rule: {row.iast}")
    embed_items(db, {"items": [["node", str(rule.item_id), 1]]}, FakeEmbedder())
    draft_node = make(db, author, data=rule_data(what=verse, evidence_groups=groups(row)))
    draft_node.reason = MEANING
    own = rule_data(what=verse, do={"text": "Wait."}, evidence_groups=groups(row, other))
    personal = make_approved(db, author, data=own)
    update = updates.propose_update(
        db,
        plain.item_id,
        trigger="expert_note",
        kind="supports",
        evidence=f"The verse says: {MEANING}",
        actor=author,
        passage_item_id=item_id,
    )
    update.reason = NOTE

    # A reviewer judges the evidence of a link, and quotes it. An older version has a quote too.
    for number in (1, 2):
        fields = {"type": "contradicts", "evidence_passage_id": item_id}
        if number == 1:
            bond = link(db, author, plain, named, **fields)
        else:
            ends = {"from_item_id": plain.item_id, "to_item_id": named.item_id}
            bond = new_link_version(db, bond.item_id, 1, author, None, **ends, **fields)
        item = db.execute(
            select(ReviewItem).where(
                ReviewItem.item_id == bond.item_id, ReviewItem.version == number
            )
        ).scalar_one()
        judge(db, item.id, expert, f"The link {number} is about {NOTE}")

    # The drafts of two users. In one, the line lost its passage before.
    reader = make_user(db, "reader")
    for owner in (reader, author):
        draft = forge.start_draft(db, owner, [item_id], AREA, label=f"{PADAS[1]}")
        forge.edit_draft(
            db,
            draft,
            owner,
            rule=rule_data(what=verse, why=said),
            claims=[said, {"text": MEANING}],
            doubts=[NOTE],
            counter_cases=[MEANING],
        )
        draft.questions, draft.expert_note = [f"Is it {PADAS[0]}?"], NOTE
        db.add(ForgeJudgement(draft_id=draft.id, expert_id=people[1].id, text=f"I read {NOTE}"))
    lost = {"text": "The memory goes.", "label": "INFERENCE", "passage_item_id": None}
    draft.claims = [lost]
    draft.rule = {**draft.rule, "how": lost}
    change = {"old_label": "TEXT", "passage_item_id": str(item_id)}
    draft.line_changes = [{"line": "claims.1", **change}, {"line": "how", **change}]

    # The answers of users.
    problem = Problem("I have anger", "en", Facts())
    answer = run_engine(db, problem, reader, llm=None, embedder=FakeEmbedder(), store=True)
    stored = db.get(StoredAnswer, answer.id)
    words = {"text": "The memory goes away.", "label": "INFERENCE", "sources": [], "origin": "llm"}
    stored.body = {**stored.body, "explanation": [words, {**words, "text": MEANING}]}
    stored.situation_id = uuid.uuid4()
    db.add(
        Situation(
            id=stored.situation_id,
            user_id=reader.id,
            query=f"What is {PADAS[0]}?",
            language="en",
            facts={"values": {"verse": MEANING}},
        )
    )
    db.add(ConsentedAnswer(query=PADAS[0], ui_language="en", verdict="found", refs=["BG 90.1"]))

    # The test results.
    case_set = CaseSet(name="purge", version=1, kind="engine", label="Purge")
    db.add(case_set)
    db.flush()
    case = SetCase(set_id=case_set.id, position=1, key="one", data={})
    test_run = SetRun(set_id=case_set.id, path="rag", git_version="x", status="passed", metrics={})
    db.add_all([case, test_run])
    db.flush()
    actual = {"answer": f"The memory goes. {MEANING}", "refs": ["BG 90.1"], "reasons": []}
    result = CaseResult(run_id=test_run.id, case_id=case.id, expected={}, actual=actual)
    db.add(result)

    # A page with the verse, with an OCR error, and with a different verse.
    file = SourceFile(
        edition_id=edition.id,
        file_name="a.pdf",
        sha256=uuid.uuid4().hex * 2,
        mime="application/pdf",
        size=1,
        storage_path="a.pdf",
    )
    db.add(file)
    db.flush()
    page = Page(
        file_id=file.id,
        number=1,
        image_path="a.png",
        width=1,
        height=1,
        text_layer=f"{KEPT}\n{' '.join(PADAS)}",
        text_source="text_layer",
    )
    db.add(page)
    db.flush()
    error = PADAS[0].replace("परीक्षा", "परिक्षा")
    printed = [KEPT, f"{error} ।", f"{PADAS[1]} ॥९०॥", NOTE]
    db.add_all(
        [
            PassagePage(passage_item_id=item_id, page_id=page.id, position=1),
            OcrRun(
                page_id=page.id,
                slot="a",
                engine="e",
                engine_version="1",
                text="\n".join(printed),
                confidence=1,
                lines=[{"text": line, "confidence": 1, "box": [0, 0, 1, 1]} for line in printed],
            ),
            TextVersion(
                item_id=uuid.uuid4(),
                page_id=page.id,
                text="\r\n".join(printed),
                origin="ocr_a",
                version=1,
                created_by=author.id,
                reason=f"I corrected {PADAS[0]}",
            ),
        ]
    )
    db.flush()
    return {
        "row": row,
        "rule": rule,
        "plain": plain,
        "named": named,
        "draft": draft_node,
        "personal": personal,
        "answer": answer.id,
        "reader": reader,
        "page": page,
        "error": error,
    }


def test_purge_leaves_no_content(db, author, people, spread):
    row, rule, plain = spread["row"], spread["rule"], spread["plain"]
    content = [
        *PADAS,
        row.text_dev,
        row.iast,
        row.key_slp1,
        # The search key of a text has no full stop.
        MEANING.rstrip("."),
        NOTE.rstrip("."),
        spread["error"],
        "takes the memory away",
        "the memory goes",
    ]
    before = columns_with(db, content)
    # The test is only useful if the content is in many places.
    assert {
        "public.passages.padas",
        "public.passages.key_slp1",
        "public.translations.text",
        "public.commentaries.key_norm",
        "public.nodes.data",
        "public.nodes.label",
        "public.nodes.reason",
        "public.nodes.search_key",
        "public.rule_updates.evidence",
        "public.rule_updates.reason",
        "public.approvals.note",
        "public.ocr_runs.text",
        "public.ocr_runs.lines",
        "public.pages.text_layer",
        "public.text_versions.text",
        "public.text_versions.reason",
        "public.test_results.actual",
        "personal.forge_drafts.claims",
        "personal.forge_drafts.rule",
        "personal.forge_drafts.expert_note",
        "personal.forge_judgements.text",
        "personal.answers.body",
        "personal.situations.query",
        "personal.situations.facts",
        "personal.consented_answers.query",
    } <= before
    removed = delete(db, row, author)
    code = "BG 90.1"
    done = purge(db, removed.id, code, people[2])
    assert columns_with(db, content) == set()
    assert done.remaining == []
    judged = select(Approval.note).where(Approval.decision == "judgement")
    assert db.execute(judged).scalars().all() == ["reference removed"] * 2
    # The active items with the content left the answers. The other items stay.
    assert done.lost == [rule.code]
    assert (rule.status, plain.status, spread["named"].status) == ("purged", "stale", "purged")
    assert spread["personal"].status == "stale"
    for model in (Passage, Translation, Commentary):
        key = Passage.item_id if model is Passage else model.passage_item_id
        found = select(model.status, model.embedding).where(key == row.item_id)
        assert db.execute(found).all() == [("purged", None)]
    embeddings = select(NodeEmbedding).where(NodeEmbedding.node_item_id == rule.item_id)
    assert db.execute(embeddings).first() is None
    # Each verse of the page that is not removed stays.
    assert spread["page"].text_layer == KEPT
    ocr = db.execute(select(OcrRun).where(OcrRun.page_id == spread["page"].id)).scalar_one()
    assert (ocr.text, [line["text"] for line in ocr.lines]) == (KEPT, [KEPT])
    # The signatures and the audit log are correct, and the audit row has no content.
    assert verify_all_releases(db) == []
    assert verify_chain(db)
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "bin.purge")).scalar_one()
    assert (entry.target_id, entry.reason) == (str(row.item_id), None)
    # An old answer opens.
    answer = get_answer(db, spread["answer"], user_id=spread["reader"].id)
    assert "rule removed" in str(answer)
    # The draft without the passage can replace the purged version.
    draft = versions(db, rule)[-1]
    assert (draft.status, draft.data["evidence_groups"][0]) == (
        "draft",
        rule.data["evidence_groups"][1],
    )
    approve(db, draft, *people[:2])
    release(db, draft, people[2])
    assert marks(db)[(rule.code, 2)] == []


def test_the_purge_of_a_translation_keeps_the_passage(db, author, people, spread):
    row = notes_of(db, Translation, spread["row"])[0]
    removed = delete(db, row, author, "translation")
    purge(db, removed.id, "BG 90.1", people[2])
    assert columns_with(db, [MEANING.rstrip(".")]) == set()
    assert (spread["row"].status, spread["row"].padas) == ("released", PADAS)
    assert (row.status, row.text) == ("purged", "")
    assert verify_all_releases(db) == []


def test_the_purge_keeps_a_rule_with_the_same_speaker_line(db, author, people, passage, other):
    """Many verses start with the same speaker. The line does not identify a verse."""
    speaker = "श्रीभगवानुवाच"
    data = {
        "edition_code": db.get(Edition, passage.edition_id).code,
        "area": AREA,
        "passages": [{"ref": "BG 90.2", "padas": [speaker, *PADAS]}],
    }
    import_texts(db, data, author, "developer")
    row = db.execute(select(Passage).where(Passage.ref == "BG 90.2")).scalar_one()
    [review] = db.execute(select(ReviewItem).where(ReviewItem.item_id == row.item_id)).scalars()
    decide(db, review.id, people[0], "approve", None)
    create_release(db, [("passage", row.item_id, 1)], people[2], None)
    words = {"text": f"{speaker} अन्यः श्लोकः तिष्ठति"}
    rule = rule_of(db, author, people, row, other, voice=words)
    removed = delete(db, row, author)
    done = purge(db, removed.id, "BG 90.2", people[2])
    db.refresh(rule)
    assert (rule.data["voice"]["text"], rule.status, done.lost) == (words["text"], "stale", [])


def test_only_a_superadmin_purges_and_only_with_the_code(client, db, author, people, passage):
    row = delete(db, passage, author)
    words = passage.text_dev
    assert error_code(lambda: service.purge(db, row.id, passage.ref, "", author)) == (
        403,
        "forbidden",
    )
    headers = login_as(client, author)
    url, body = f"/api/v1/bin/{row.id}/purge", {"confirm_code": passage.ref, "lines_token": ""}
    assert client.post(url, json=body, headers=headers).status_code == 403
    headers = login_as(client, people[2])
    body["lines_token"] = client.get(f"{url}-lines").json()["token"]
    wrong = client.post(url, json={**body, "confirm_code": "yes"}, headers=headers)
    assert (wrong.status_code, wrong.json()["error"]["code"]) == (422, "wrong_code")
    db.expire_all()
    assert (passage.status, passage.text_dev) == ("deleted", words)
    done = client.post(url, json=body, headers=headers)
    assert done.status_code == 200, done.text
    assert client.post(url, json=body, headers=headers).status_code == 409
    restore = client.post(f"/api/v1/bin/{row.id}/restore", json={"reason": "R"}, headers=headers)
    assert (restore.status_code, restore.json()["error"]["code"]) == (409, "not_in_bin")


def test_the_database_function_refuses_a_text_that_is_not_in_the_bin(db, author, passage):
    query = text("SELECT purge_reference('passage', :id, '{}', '{}')")

    def refused():
        with pytest.raises(Exception, match="not in the bin"), db.begin_nested():
            db.execute(query, {"id": passage.item_id})

    refused()
    row = delete(db, passage, author)
    service.restore(db, row.id, "R", author)
    refused()
    assert passage.status == "released"
    grants = "SELECT has_function_privilege('public', oid, 'EXECUTE'), prosecdef, proconfig"
    found = db.execute(text(f"{grants} FROM pg_proc WHERE proname = 'purge_reference'")).one()
    assert (found[0], found[1]) == (False, True)
    assert found[2] == ["search_path=public, personal, pg_temp"]


def test_the_purge_tells_where_the_content_stays(db, author, people, passage):
    """The audit log cannot change. So the superadmin must know about it."""
    edit_passage(
        db, passage.item_id, ["नया"], author, "developer", reason=f"Not {passage.text_dev}"
    )
    row = delete(db, passage, author)
    done = purge(db, row.id, passage.ref, people[2])
    assert done.remaining == ["public.audit_log.reason"]


def test_a_purged_reference_stays_blocked(db, author, people, passage):
    words = list(passage.padas)
    row = delete(db, passage, author)
    data = file_of(db, passage, author, words)
    purge(db, row.id, passage.ref, people[2])
    service.allow_import(db, row.id, "The correct text comes.", author)
    assert error_code(lambda: import_texts(db, data, author, "developer")) == (
        409,
        "reference_blocked",
    )


def test_a_suspension_does_not_change_a_purged_version(db, author, people, spread):
    rule = spread["rule"]
    row = delete(db, spread["row"], author)
    purge(db, row.id, "BG 90.1", people[2])
    draft = versions(db, rule)[-1]
    approve(db, draft, *people[:2])
    release(db, draft, people[2])
    updates.suspend(db, rule.code, "Unsafe.", people[2])
    assert [v.status for v in versions(db, rule)] == ["purged", "suspended"]
    call = lambda: updates.rollback(db, rule.code, 1, "R", people[2])  # noqa: E731
    assert error_code(call) == (404, "not_found")
    assert verify_all_releases(db) == []


# Work that runs during a delete or a purge


def test_an_embedding_job_writes_nothing_for_a_purged_text(db, author, people, passage):
    rule = rule_of(db, author, people, passage, label=f"Rule: {passage.text_dev}")
    row = delete(db, passage, author)

    class SlowEmbedder(FakeEmbedder):
        """The purge occurs while the service makes the vectors."""

        def embed(self, texts):
            if db.get(BinItem, row.id).purged_at is None:
                purge(db, row.id, passage.ref, people[2])
            return super().embed(texts)

    items = [["passage", str(passage.item_id), 1], ["node", str(rule.item_id), 1]]
    for item in items:
        embed_items(db, {"items": [item]}, SlowEmbedder())
    assert (passage.status, passage.embedding, rule.status) == ("purged", None, "purged")
    query = select(NodeEmbedding).where(NodeEmbedding.node_item_id == rule.item_id)
    assert db.execute(query).first() is None


def test_an_answer_does_not_keep_the_words_of_the_llm_after_a_delete(
    db, author, people, passage, monkeypatch
):
    rule_of(db, author, people, passage)
    reader = make_user(db, "reader")
    save = engine_run.save_answer
    seen = []

    def late_save(session, decision, **options):
        said = {"text": "Words.", "label": "INFERENCE", "origin": "llm"}
        decision = type(decision).model_validate({**decision.model_dump(), "explanation": [said]})
        for deleted in (False, True):
            if deleted:
                delete(db, passage, author)
            answer_id = save(session, decision, **options)
            seen.append(len(session.get(StoredAnswer, answer_id).body["explanation"]))
        return answer_id

    monkeypatch.setattr(engine_run, "save_answer", late_save)
    problem = Problem("I have anger", "en", Facts())
    run_engine(db, problem, reader, llm=None, embedder=FakeEmbedder(), store=True)
    assert seen == [1, 0]


# The delete of a user (Ruling K58)


def test_each_function_of_the_bin_has_a_fixed_search_path(db):
    names = "delete_personal_nodes purge_key purge_match purge_json purge_lines purge_reference"
    query = text("SELECT proname, proconfig FROM pg_proc WHERE proname = ANY (:names)")
    found = dict(db.execute(query, {"names": names.split()}).all())
    assert set(found) == set(names.split())
    for name, config in found.items():
        assert config and config[0].startswith("search_path="), name


def test_the_personal_items_go_away_with_the_user(db, author, people, passage):
    reader = make_user(db, "reader")
    data = rule_data(**SAID, evidence_groups=groups(passage))
    personal = make_approved(db, reader, data=data)
    db.add(NodeEmbedding(node_item_id=personal.item_id, version=1, embedding=[1.0] * 1024))
    shared = rule_of(db, author, people, passage)
    new_text(db, passage, author, people)
    assert len(updates_of(db, personal)) == 1
    item_id, user_id = personal.item_id, reader.id
    db.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
    db.expire_all()
    assert db.get(User, user_id) is None
    for model, key in (
        (Node, Node.item_id),
        (NodeEmbedding, NodeEmbedding.node_item_id),
        (RuleUpdate, RuleUpdate.rule_item_id),
    ):
        assert db.execute(select(model).where(key == item_id)).first() is None
    assert shared.status == "stale"
    query = select(AuditEntry).where(AuditEntry.target_id == str(item_id))
    assert db.execute(query).first() is not None


def test_a_test_run_with_a_purge_keeps_no_answers(db, author, people, passage, monkeypatch):
    row = delete(db, passage, author)
    db.add(CaseSet(name="purge", version=1, kind="quote", label="Purge", locked=True))
    db.flush()

    def slow_run(*args):
        purge(db, row.id, passage.ref, people[2])
        return [], {}, "passed"

    monkeypatch.setattr(runner, "_run_quotes", slow_run)
    call = lambda: runner.run_test_set(db, "purge", "engine", llm=None, embedder=None)  # noqa: E731
    assert error_code(call) == (409, "purge_during_run")
    assert db.execute(select(SetRun)).first() is None


def test_an_update_tells_the_reason_and_the_date_of_the_delete(db, author, people, passage, other):
    rule = rule_of(db, author, people, passage, other)
    row = delete(db, passage, author)
    [shown] = updates.list_updates(db, 0)
    assert (shown["code"], shown["old"]["status"]) == (rule.code, "stale")
    assert shown["removal"] == {
        "bin_id": row.id,
        "ref": passage.ref,
        "reason": WHY,
        "at": row.deleted_at,
    }
    updates.propose_update(
        db, rule.item_id, trigger="expert_note", kind="narrows", evidence="A limit.", actor=author
    )
    assert [each["removal"] is None for each in updates.list_updates(db, 0)] == [True, False]


def test_the_updates_have_the_rules_that_only_a_delete_suspended(
    db, author, people, passage, other
):
    rule = rule_of(db, author, people, passage)
    by_person = rule_of(db, author, people, passage, label="Speech")
    delete(db, passage, author)
    updates.suspend(db, by_person.code, "Unsafe.", people[2])
    [shown] = updates.list_updates(db, 0)
    assert (shown["code"], shown["old"]["status"], shown["new"]) == (rule.code, "suspended", None)
    assert shown["removal"]["reason"] == WHY
    # A newer version with other evidence answers the delete.
    data = rule_data(**SAID, evidence_groups=groups(other))
    second = new_version(db, rule.item_id, 1, data, author, None)
    approve(db, second, *people[:2])
    release(db, second, people[2])
    assert updates.list_updates(db, 0) == []


def test_each_user_has_a_read_state_for_a_notification(client, db, author, people, passage):
    delete(db, passage, author)
    url = "/api/v1/notifications"
    login_as(client, people[2])
    [foreign] = client.get(url).json()
    headers = login_as(client, people[1])
    [note] = client.get(url).json()
    assert note["read_at"] is None
    ids = {"ids": [note["id"], foreign["id"], str(uuid.uuid4())]}
    [read] = client.post(f"{url}/read", json=ids, headers=headers).json()
    assert (read["id"], read["read_at"] is None) == (note["id"], False)
    # A second read keeps the first time.
    assert client.post(f"{url}/read", json=ids, headers=headers).json() == [read]
    assert client.get(url).json() == [read]
    assert client.post(f"{url}/read", json={"ids": []}, headers=headers).status_code == 422
    login_as(client, people[2])
    assert client.get(url).json()[0]["read_at"] is None


def test_a_purged_rule_is_not_in_the_updates(db, author, people, spread):
    """Only a delete suspended the rule, and a purge then removed its text."""
    named = spread["named"]
    removed = delete(db, spread["row"], author)
    assert named.code in [row["code"] for row in updates.list_updates(db, 0)]
    purge(db, removed.id, "BG 90.1", people[2])
    assert named.status == "purged"
    assert named.code not in [row["code"] for row in updates.list_updates(db, 0)]
