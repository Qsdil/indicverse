import hashlib
import json
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.db import get_session
from app.errors import AppError
from app.main import create_app
from app.modules.audit.models import AuditEntry
from app.modules.audit.service import canonical_json
from app.modules.engine import run as engine_run
from app.modules.jobs.models import Job
from app.modules.knowledge.service import create_item, get_released, new_version, public_nodes
from app.modules.releases.service import create_release, list_candidates, verify_all_releases
from app.modules.review.models import ReviewItem
from app.modules.review.service import REVIEWABLE, decide, list_items
from app.modules.search.embed import FakeEmbedder, embed_items
from app.modules.texts.models import Commentary, Passage, Translation
from tests.conftest import login_as, make_user, publish_fixture

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "bg_sample.json"
AREA = "gita_yoga"


@pytest.fixture
def author(db):
    return make_user(db, "developer", totp=True)


@pytest.fixture
def reviewer(db):
    return make_user(db, "reviewer", area=AREA, totp=True)


@pytest.fixture
def expert(db):
    return make_user(db, "expert", area=AREA, totp=True)


@pytest.fixture
def releaser(db):
    return make_user(db, "superadmin", totp=True)


@pytest.fixture
def passage(db):
    """One released passage."""
    publish_fixture(db, FIXTURE)
    return db.execute(select(Passage).where(Passage.status == "released").limit(1)).scalar_one()


def rule_data(**fields):
    return {"rule_type": "INTERPRETIVE", **fields}


def make(db, actor, type="rule", data=None, **fields):
    if data is None:
        data = rule_data() if type == "rule" else {}
    fields = {"label": "A label", "area": AREA, **fields}
    return create_item(db, type=type, data=data, actor=actor, **fields)


def make_approved(db, actor, **fields):
    """Make a personal rule with the approval that the Rule Forge gives."""
    node = make(db, actor, library="personal", **fields)
    node.status = "approved"
    db.flush()
    return node


def review_of(db, node):
    return db.execute(
        select(ReviewItem).where(
            ReviewItem.item_type == "node",
            ReviewItem.item_id == node.item_id,
            ReviewItem.version == node.version,
        )
    ).scalar_one()


def approve(db, node, *approvers):
    item = review_of(db, node)
    for approver in approvers:
        decide(db, item.id, approver, "approve", None)
    return item


def release(db, node, releaser):
    return create_release(db, [("node", node.item_id, node.version)], releaser, None)


def published(db, author, reviewer, expert, releaser, **fields):
    node = make(db, author, **fields)
    approve(db, node, reviewer, expert)
    release(db, node, releaser)
    return node


def public_ids(db):
    return [row.id for row in db.execute(public_nodes(db)).scalars()]


def error_code(call):
    with pytest.raises(AppError) as error:
        call()
    return error.value.status, error.value.code


def test_an_item_gets_a_code_the_default_fields_and_an_audit_row(db, author):
    first, second = make(db, author), make(db, author)
    assert first.code.startswith("RULE-") and second.code.startswith("RULE-")
    assert len(first.code.removeprefix("RULE-")) >= 4
    assert first.code != second.code
    assert make(db, author, type="claim").code.startswith("CLAIM-")
    assert (first.version, first.status, first.library) == (1, "draft", "shared")
    assert first.data["why"] == {
        "text": "Not stated",
        "label": "INFERENCE",
        "passage_item_id": None,
    }
    assert first.data["school"] == "Not stated"
    query = select(AuditEntry.action).where(AuditEntry.target_id == str(first.item_id))
    assert list(db.execute(query).scalars()) == ["knowledge.create"]


@pytest.mark.parametrize(
    "data",
    [
        rule_data(what={"text": "A", "label": "TEXT"}),
        rule_data(what={"text": "A", "label": "GUESS"}),
        rule_data(unknown_field=1),
        rule_data(school="a\x00b"),
        rule_data(condition_expr={"eq": ["fact", "a\x00b"]}),
        {},
    ],
)
def test_wrong_data_is_refused(db, author, data):
    assert error_code(lambda: make(db, author, data=data)) == (422, "invalid_data")


@pytest.mark.parametrize("field", ["condition_expr", "exception_expr"])
def test_an_invalid_condition_is_refused(db, author, field):
    data = rule_data(**{field: {"run": "code"}})
    assert error_code(lambda: make(db, author, data=data)) == (422, "invalid_condition")
    node = make(db, author)
    call = lambda: new_version(db, node.item_id, 1, data, author, None)  # noqa: E731
    assert error_code(call) == (422, "invalid_condition")


def test_text_line_needs_released_passage(db, author, passage):
    def data(item_id):
        return rule_data(what={"text": "A", "label": "TEXT", "passage_item_id": str(item_id)})

    assert make(db, author, data=data(passage.item_id)).data["what"]["label"] == "TEXT"
    draft = Passage(
        edition_id=passage.edition_id,
        ref="X 1.1",
        padas=["क"],
        text_dev="क",
        iast="ka",
        key_slp1="ka",
        status="draft",
    )
    db.add(draft)
    db.flush()
    for item_id in (draft.item_id, uuid.uuid4()):
        assert error_code(lambda: make(db, author, data=data(item_id))) == (
            422,
            "passage_not_released",
        )
    node = make(db, author)
    call = lambda: new_version(db, node.item_id, 1, data(draft.item_id), author, None)  # noqa: E731
    assert error_code(call) == (422, "passage_not_released")


@pytest.mark.parametrize(
    ("type", "area", "risk"),
    [
        ("rule", "mathematics", "high"),
        ("claim", "mathematics", "normal"),
        ("claim", "gita_yoga", "high"),
        ("principle", "mantra_tantra", "high"),
        ("problem", "jyotisha", "high"),
        ("idea", "gita_yoga", "high"),
        # Ruling K19: these types have a normal risk in each area.
        ("source", "gita_yoga", "normal"),
        ("passage", "jyotisha", "normal"),
        ("word", "jyotisha", "normal"),
        ("sense", "gita_yoga", "normal"),
        ("entity", "mantra_tantra", "normal"),
        ("question", "gita_yoga", "normal"),
        ("shelf", "jyotisha", "normal"),
    ],
)
def test_the_risk_comes_from_the_type_and_the_area(db, author, type, area, risk):
    node = make(db, author, type=type, area=area)
    item = review_of(db, node)
    assert (item.risk, item.required_approvals) == (risk, 2 if risk == "high" else 1)


def test_rule_is_high_risk_with_two_approvals(db, author, reviewer, expert, releaser):
    node = make(db, author)
    other = make_user(db, "reviewer", area=AREA, totp=True)
    item = approve(db, node, reviewer)
    assert (item.status, item.required_approvals, node.status) == ("open", 2, "draft")
    # Two reviewers are not sufficient. One approver must be an expert.
    decide(db, item.id, other, "approve", None)
    assert item.status == "open"
    assert error_code(lambda: release(db, node, releaser)) == (409, "not_approved")
    decide(db, item.id, expert, "approve", None)
    assert (item.status, node.status) == ("approved", "approved")
    candidate = {"type": "node", "item_id": node.item_id, "version": 1, "ref": node.code}
    assert candidate in list_candidates(db)
    release(db, node, releaser)
    assert node.status == "released"
    assert candidate not in list_candidates(db)
    assert public_ids(db) == [node.id]
    assert get_released(db, node.item_id).id == node.id
    assert verify_all_releases(db) == []


def test_the_signature_covers_the_content_of_a_node(db, author, reviewer, expert, releaser):
    node = published(db, author, reviewer, expert, releaser)
    manifest = db.execute(text("SELECT manifest FROM releases")).scalar_one()
    content = {
        "type": "rule",
        "code": node.code,
        "label": node.label,
        "area": AREA,
        "library": "shared",
        "data": node.data,
    }
    digest = hashlib.sha256(canonical_json(content).encode()).hexdigest()
    assert manifest["items"][0]["content_sha256"] == digest


def test_a_release_of_a_node_queues_its_embedding_and_the_job_does_not_fail(
    db, author, reviewer, expert, releaser
):
    node = published(db, author, reviewer, expert, releaser)
    job = db.execute(select(Job).where(Job.type == "embed_items")).scalar_one()
    assert job.payload == {"items": [["node", str(node.item_id), 1]]}
    embed_items(db, job.payload, FakeEmbedder())
    # An item that is not found does not stop the job.
    embed_items(db, {"items": [["node", str(node.item_id), 9]]}, FakeEmbedder())


@pytest.mark.parametrize("change", ["data", "label", "code", "area", "type", "library"])
def test_tampered_rule_is_not_public(db, author, reviewer, expert, releaser, change):
    node = published(db, author, reviewer, expert, releaser)
    values = {
        "data": "jsonb_set(data, '{school}', '\"X\"')",
        "label": "'X'",
        "code": "'RULE-X'",
        "area": "'mathematics'",
        "type": "'claim'",
        "library": "'personal', owner_id = created_by",
    }
    db.execute(
        text(f"UPDATE nodes SET {change} = {values[change]} WHERE id = :id"), {"id": node.id}
    )
    assert len(verify_all_releases(db)) == 1
    assert public_ids(db) == []
    assert get_released(db, node.item_id) is None


def test_a_stale_rule_stays_public_and_a_new_release_replaces_it(
    db, author, reviewer, expert, releaser
):
    node = published(db, author, reviewer, expert, releaser)
    node.status = "stale"
    db.flush()
    assert public_ids(db) == [node.id]
    assert get_released(db, node.item_id).id == node.id
    assert verify_all_releases(db) == []
    second = new_version(db, node.item_id, 1, rule_data(school="B"), author, None)
    approve(db, second, reviewer, expert)
    release(db, second, releaser)
    assert (node.status, second.status) == ("replaced", "released")
    assert public_ids(db) == [second.id]
    assert verify_all_releases(db) == []


def test_old_version_stays(db, author, reviewer, expert, releaser):
    node = published(db, author, reviewer, expert, releaser)
    second = new_version(db, node.item_id, 1, rule_data(school="B"), author, "A correction.")
    assert (second.version, second.status, second.code) == (2, "draft", node.code)
    assert (second.label, second.area, second.reason) == (node.label, AREA, "A correction.")
    assert (node.status, node.data["school"]) == ("released", "Not stated")
    assert public_ids(db) == [node.id]
    call = lambda: new_version(db, node.item_id, 1, rule_data(), author, None)  # noqa: E731
    assert error_code(call) == (409, "stale_version")
    query = select(AuditEntry.action).where(AuditEntry.target_id == str(node.item_id))
    assert "knowledge.new_version" in db.execute(query).scalars().all()


def test_a_new_version_replaces_an_open_draft(db, author, reviewer):
    node = make(db, author, type="claim", area="mathematics")
    first = review_of(db, node)
    decide(db, first.id, reviewer_in(db, "mathematics"), "ask_expert", None)
    second = new_version(db, node.item_id, 1, {}, author, None)
    assert (node.status, first.status) == ("replaced", "replaced")
    # A new version does not remove the request for an expert.
    assert review_of(db, second).risk == "high"


def reviewer_in(db, area):
    return make_user(db, "reviewer", area=area, totp=True)


def test_an_author_of_an_unreleased_version_cannot_approve_or_release(
    db, reviewer, expert, releaser
):
    first_author = make_user(db, "superadmin", totp=True)
    second_author = make_user(db, "developer", totp=True)
    node = make(db, first_author)
    second = new_version(db, node.item_id, 1, rule_data(school="B"), second_author, None)
    item = review_of(db, second)
    assert error_code(lambda: decide(db, item.id, first_author, "approve", None)) == (
        403,
        "author_cannot_approve",
    )
    approve(db, second, reviewer, expert)
    assert error_code(lambda: release(db, second, first_author)) == (
        403,
        "releaser_not_independent",
    )
    release(db, second, releaser)


def test_word_sense_entity_stay_separate(db, author):
    nodes = [make(db, author, type=kind, label="agni") for kind in ("word", "sense", "entity")]
    assert len({node.item_id for node in nodes}) == 3
    assert [node.code.split("-")[0] for node in nodes] == ["WORD", "SENSE", "ENT"]


def test_the_review_list_shows_a_node_with_one_query_for_the_nodes(db, author):
    nodes = [make(db, author), make(db, author)]
    shown = {row["item_id"]: row["text"] for row in list_items(db, "open", None, "node")}
    for node in nodes:
        assert shown[node.item_id]["ref"] == node.code
        assert shown[node.item_id]["data"] == node.data


def test_personal_rule_is_private(client, db, author, releaser):
    node = make(db, author, library="personal")
    assert node.owner_id == author.id
    # No other person sees a personal item: not in the review queue and not in the candidates.
    assert list_items(db, None, None) == []
    url = f"/api/v1/knowledge/{node.code}"
    headers = login_as(client, author)
    assert client.get(url).status_code == 200
    assert [row["code"] for row in client.get("/api/v1/knowledge").json()] == [node.code]
    for other in (make_user(db, "reader"), releaser):
        headers = login_as(client, other)
        assert client.get(url).status_code == 404
        assert client.get("/api/v1/knowledge").json() == []
    body = {"base_version": 1, "data": rule_data()}
    assert client.put(url, json=body, headers=headers).status_code == 404
    call = lambda: new_version(db, node.item_id, 1, rule_data(), releaser, None)  # noqa: E731
    assert error_code(call) == (404, "not_found")
    assert public_ids(db) == []


def test_the_routes_create_change_and_show_an_item(client, db, author, reviewer):
    headers = login_as(client, author)
    body = {"type": "rule", "label": "L", "area": AREA, "data": rule_data()}
    created = client.post("/api/v1/knowledge", json=body, headers=headers)
    assert created.status_code == 201, created.text
    code = created.json()["code"]
    url = f"/api/v1/knowledge/{code}"
    change = {"base_version": 1, "data": rule_data(school="B"), "reason": "R"}
    assert client.put(url, json=change, headers=headers).json()["version"] == 2
    assert client.put(url, json=change, headers=headers).status_code == 409
    listed = client.get("/api/v1/knowledge").json()
    assert [(row["code"], row["version"]) for row in listed] == [(code, 2)]
    headers = login_as(client, reviewer)
    assert [v["version"] for v in client.get(url).json()["versions"]] == [1, 2]
    assert client.post("/api/v1/knowledge", json=body, headers=headers).status_code == 403
    assert client.put(url, json=change, headers=headers).status_code == 403
    login_as(client, make_user(db, "reader"))
    assert client.get(url).status_code == 403
    assert client.get("/api/v1/knowledge").json() == []
    assert client.get("/api/v1/knowledge/RULE-999999").status_code == 404


def test_each_releasable_type_of_the_registry_has_signed_content():
    releasable = {name for name, kind in REVIEWABLE.items() if kind.content is not None}
    assert releasable == {"passage", "translation", "commentary", "node", "link"}
    assert set(REVIEWABLE) == releasable | {"page_text", "questions"}


def test_the_signed_content_of_a_commentary_did_not_change():
    row = Commentary(
        passage_item_id=uuid.uuid4(), commentator="C", school="S", language="sa", text="T"
    )
    content = REVIEWABLE["commentary"].content(row, {row.passage_item_id: "BG 1.1"})
    assert content == {
        "ref": "BG 1.1",
        "commentator": "C",
        "school": "S",
        "language": "sa",
        "text": "T",
    }


def test_the_database_allows_one_active_version(db, author, reviewer, expert, releaser):
    node = published(db, author, reviewer, expert, releaser)
    second = new_version(db, node.item_id, 1, rule_data(), author, None)
    with pytest.raises(Exception, match="nodes_one_active_idx"), db.begin_nested():
        second.status = "stale"
        db.flush()


def test_the_signed_content_of_the_texts_did_not_change(db, releaser):
    """A release from before the registry must stay valid. So the signed form is exact."""
    publish_fixture(db, FIXTURE)
    manifest = db.execute(text("SELECT manifest FROM releases")).scalar_one()
    signed = {
        (i["type"], i["item_id"], i["version"]): i["content_sha256"] for i in manifest["items"]
    }
    refs = {row.item_id: row.ref for row in db.execute(select(Passage)).scalars()}
    expected = {}
    for row in db.execute(select(Passage)).scalars():
        content = {"ref": row.ref, "padas": row.padas, "text_dev": row.text_dev}
        expected["passage", str(row.item_id), row.version] = content
    for row in db.execute(select(Translation)).scalars():
        expected["translation", str(row.item_id), row.version] = {
            "ref": refs[row.passage_item_id],
            "language": row.language,
            "translator": row.translator,
            "text": row.text,
        }
    for row in db.execute(select(Commentary)).scalars():
        expected["commentary", str(row.item_id), row.version] = {
            "ref": refs[row.passage_item_id],
            "commentator": row.commentator,
            "school": row.school,
            "language": row.language,
            "text": row.text,
        }
    assert signed == {
        key: hashlib.sha256(canonical_json(content).encode()).hexdigest()
        for key, content in expected.items()
    }
    assert {key[0] for key in signed} >= {"passage", "translation"}
    assert verify_all_releases(db) == []


def test_a_release_request_for_a_personal_item_of_another_user_gives_404(db, author, releaser):
    node = make(db, author, library="personal")
    assert error_code(lambda: release(db, node, releaser)) == (404, "not_found")
    own = make(db, releaser, library="personal")
    assert error_code(lambda: release(db, own, releaser)) == (409, "not_approved")


def test_the_audit_row_of_a_personal_item_has_no_reason_and_no_code(db, author):
    node = make(db, author, library="personal", reason="A private note.")
    new_version(db, node.item_id, 1, rule_data(), author, "A second private note.")
    query = select(AuditEntry).where(AuditEntry.target_id == str(node.item_id))
    rows = db.execute(query.order_by(AuditEntry.id)).scalars().all()
    assert [row.action for row in rows] == ["knowledge.create", "knowledge.new_version"]
    for row in rows:
        assert row.actor_id == author.id
        assert (row.reason, row.before_hash, row.after_hash) == (None, None, None)


@pytest.fixture
def server(db):
    """Give an error of the server as an answer 500, as in production."""
    app = create_app()
    app.dependency_overrides[get_session] = lambda: db
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.mark.parametrize("char", ["\x00", "\ud800"])
@pytest.mark.parametrize(
    "place",
    [
        lambda bad: rule_data(school=bad),
        lambda bad: rule_data(what={"text": bad}),
        lambda bad: rule_data(needed_facts=[bad]),
        lambda bad: rule_data(condition_expr={"eq": [{"fact": "a"}, bad]}),
        lambda bad: rule_data(**{bad: 1}),
    ],
)
def test_a_character_that_the_database_cannot_store_gives_422(server, db, author, char, place):
    headers = {**login_as(server, author), "Content-Type": "application/json"}
    body = {"type": "rule", "label": "L", "area": AREA, "data": place(f"a{char}b")}
    # json.dumps writes the character with an escape, as an attacker can do it.
    response = server.post("/api/v1/knowledge", content=json.dumps(body), headers=headers)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("field", ["label", "reason"])
def test_a_half_pair_in_the_label_or_the_reason_gives_422(server, db, author, field):
    headers = {**login_as(server, author), "Content-Type": "application/json"}
    body = {"type": "rule", "label": "L", "area": AREA, "data": rule_data(), field: "a\ud800b"}
    response = server.post("/api/v1/knowledge", content=json.dumps(body), headers=headers)
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("data", [rule_data(what={"text": "   "}), rule_data(school=" \t")])
def test_a_text_of_only_spaces_is_refused(db, author, data):
    assert error_code(lambda: make(db, author, data=data)) == (422, "invalid_data")


def test_the_review_answer_of_a_node_has_its_data(client, db, author, reviewer):
    node = make(db, author, data=rule_data(school="B"))
    item = review_of(db, node)
    login_as(client, reviewer)
    shown = client.get(f"/api/v1/review/{item.id}").json()["text"]
    assert shown["data"] == node.data


def needs(*facts, **fields):
    return rule_data(needed_facts=list(facts), **fields)


AGE = {"name": "age", "kind": "number"}


@pytest.mark.parametrize(
    "data",
    [
        needs({"name": "age", "kind": "text"}),
        needs({"name": "age", "kind": "bool"}),
        # The condition gives the kind.
        rule_data(condition_expr={"eq": ["age", "old"]}),
        rule_data(exception_expr={"not": {"in": ["age", [True]]}}),
    ],
)
def test_two_rules_cannot_give_one_fact_two_kinds(db, author, data):
    first = make(db, author, data=needs(AGE))
    with pytest.raises(AppError) as error:
        make(db, author, data=data)
    assert (error.value.status, error.value.code) == (422, "fact_kind_conflict")
    assert "'age'" in error.value.message and first.code in error.value.message
    other = make(db, author, data=needs("height"))
    assert error_code(lambda: new_version(db, other.item_id, 1, data, author, None)) == (
        422,
        "fact_kind_conflict",
    )
    # The same kind, and a name with no kind, are good. A new version can change its own kind.
    make(db, author, data=needs(AGE, "height"))
    make(db, author, data=needs("age"))


def test_a_rule_can_change_the_kind_that_only_it_uses(db, author):
    rule = make(db, author, data=needs(AGE))
    changed = new_version(db, rule.item_id, 1, needs({"name": "age"}), author, None)
    assert changed.version == 2


def test_one_rule_cannot_give_one_fact_two_kinds(db, author):
    data = needs(AGE, condition_expr={"eq": ["age", "old"]})
    assert error_code(lambda: make(db, author, data=data)) == (422, "fact_kind_conflict")


def test_a_personal_rule_of_another_user_does_not_give_a_conflict(db, author):
    other = make_user(db, "developer", totp=True)
    make(db, other, data=needs(AGE), library="personal")
    text_age = needs({"name": "age", "kind": "text"})
    make(db, author, data=text_age, library="personal")
    make(db, author, data=text_age)


@pytest.mark.parametrize("computable_id", [None, "lilavati.unknown", "lilavati.triangle_area@9"])
def test_a_computable_rule_needs_a_known_function(db, author, computable_id):
    data = rule_data(computable_id=computable_id) | {"rule_type": "COMPUTABLE"}
    assert error_code(lambda: make(db, author, data=data)) == (422, "unknown_computable")
    data["computable_id"] = "lilavati.triangle_area@1"
    assert make(db, author, data=data).data["computable_id"] == "lilavati.triangle_area@1"


@pytest.mark.parametrize(
    "expr",
    [
        {"any": [{"eq": ["x", 1]}, {"eq": ["x", "one"]}]},
        {"all": [{"gt": ["x", 1]}, {"not": {"eq": ["x", True]}}]},
        {"in": ["x", [1, "one"]]},
    ],
)
def test_one_expression_cannot_give_one_fact_two_kinds(db, author, expr):
    # The engine permits one kind for a fact. It would refuse a good value and ask with no end.
    for field in ("condition_expr", "exception_expr"):
        data = rule_data(**{field: expr})
        assert error_code(lambda data=data: make(db, author, data=data)) == (
            422,
            "fact_kind_conflict",
        )


def test_a_fact_name_in_a_condition_has_the_limit_of_a_needed_fact(db, author):
    data = rule_data(condition_expr={"eq": ["a" * 201, 1]})
    assert error_code(lambda: make(db, author, data=data)) == (422, "invalid_condition")
    make(db, author, data=rule_data(condition_expr={"eq": ["a" * 200, 1]}))


def test_a_rule_tells_which_lines_have_a_safety_flag(client, db, author):
    """Ruling K44: the engine does not use the rule. So the author must see the line."""
    question = "Which dose of the medicine do you take: 5 mg or 10 mg?"
    data = rule_data(
        do={"text": "Take 5 mg of the medicine each day."},
        why={"text": "Anger comes from desire."},
        needed_facts=[{"name": "dose", "question_en": question}],
    )
    node = make(db, author, data=data)
    new_version(db, node.item_id, 1, rule_data(), author, None)
    login_as(client, author)
    old, new = client.get(f"/api/v1/knowledge/{node.code}").json()["versions"]
    assert [flag["line"] for flag in old["safety_flags"]] == ["do", "needed_facts.dose"]
    assert old["safety_flags"][0]["topics"] == ["dose"]
    assert new["safety_flags"] == []


def test_a_flag_that_comes_from_two_lines_together_is_not_lost(db, author, monkeypatch):
    """The engine examines the joined lines. So a flag of the joined text must show."""
    real = engine_run.check_texts

    def check(session, texts, *rest):
        found = real(session, texts, *rest)
        joined = len(texts) > 1
        return replace(found, allowed=not joined, topics=["illness_prediction"] if joined else [])

    monkeypatch.setattr(engine_run, "check_texts", check)
    node = make(db, author, data=rule_data(do={"text": "Wait."}))
    [flag] = engine_run.safety_flags(db, node.type, node.label, node.data)
    assert (flag.line, flag.topics) == ("rule", ["illness_prediction"])
