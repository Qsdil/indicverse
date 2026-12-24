# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""A procedure is a rule with ordered steps. Each check of a line is also for the lines of steps."""

import json
import uuid

import pytest
from sqlalchemy import select, text

from app.errors import AppError
from app.modules.engine.models import AreaSetting
from app.modules.engine.run import safety_flags
from app.modules.forge import service as forge
from app.modules.graph import neo4j_sync
from app.modules.knowledge.models import Node
from app.modules.knowledge.service import create_item, new_version
from app.modules.knowledge.types import NOT_STATED, rule_facts
from app.modules.releases.models import Release
from app.modules.search.embed import node_text
from tests.bin.test_bin import columns_with, delete, groups, other, purge
from tests.conftest import login_as, make_user
from tests.graph.test_sync import empty_outbox, graph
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
from tests.knowledge.test_links import people
from tests.knowledge.test_updates import marks, versions

HOT = {"eq": ["water", "hot"]}
SECRET = "Warm the copper bowl slowly."


def step(id="one", action="Take the bowl.", **fields):
    return {"id": id, "action": {"text": action}, **fields}


def procedure(*passages, steps=None, **fields):
    """The data of a procedure with two steps."""
    steps = [step(), step("two", "Fill the bowl.")] if steps is None else steps
    return {
        "rule_type": "PROCEDURE",
        "steps": steps,
        "evidence_groups": groups(*passages),
        **fields,
    }


def cited(passage, words=SECRET, label="TEXT"):
    return {"text": words, "label": label, "passage_item_id": str(passage.item_id)}


def refused(db, author, data):
    with pytest.raises(AppError) as error:
        make(db, author, data=data)
    return error.value


# The form of the data


def test_a_procedure_needs_a_step_and_each_step_an_action(db, author):
    assert error_code(lambda: make(db, author, data=procedure(steps=[]))) == (422, "invalid_data")
    for action in ({}, {"text": NOT_STATED}):
        error = refused(db, author, procedure(steps=[step(), {"id": "two", "action": action}]))
        assert (error.status, error.code) == (422, "invalid_data")
        assert "'two'" in error.message
        assert error.extra["detail"][0]["loc"] == ["steps", 1, "action"]
    # The page finds the step also if the field is not there.
    error = refused(db, author, procedure(steps=[step(), {"id": "two"}]))
    assert tuple(error.extra["detail"][0]["loc"]) == ("steps", 1, "action")
    data = make(db, author, data=procedure()).data
    assert [row["id"] for row in data["steps"]] == ["one", "two"]
    assert data["steps"][0]["why"]["text"] == NOT_STATED
    assert (data["steps"][0]["computable_id"], data["steps"][0]["next"]) == (None, [])


def test_step_ids_are_unique_and_go_to_names_a_step(client, db, author):
    twice = refused(db, author, procedure(steps=[step(), step()]))
    assert (twice.status, twice.code) == (422, "invalid_data")
    assert "'one'" in twice.message
    assert twice.extra["detail"][0]["loc"] == ["steps", 1, "id"]
    lost = procedure(steps=[step(next=[{"condition_expr": HOT, "go_to": "three"}]), step("two")])
    headers = login_as(client, author)
    body = {"type": "rule", "label": "A", "area": AREA, "data": lost}
    answer = client.post("/api/v1/knowledge", json=body, headers=headers)
    error = answer.json()["error"]
    assert (answer.status_code, error["code"]) == (422, "invalid_data")
    assert "'one'" in error["message"] and "'three'" in error["message"]
    assert answer.json()["detail"][0]["loc"] == ["steps", 0, "next", 0, "go_to"]
    # A step can go back, and an id is a short name.
    back = [step(), step("two", next=[{"condition_expr": HOT, "go_to": "one"}])]
    assert make(db, author, data=procedure(steps=back)).data["steps"][1]["next"]
    for name in ("", "a.b", "a b", "x" * 51):
        assert refused(db, author, procedure(steps=[step(name)])).code == "invalid_data"


def test_a_wrong_decision_or_calculation_of_a_step_is_refused(db, author):
    wrong = refused(
        db,
        author,
        procedure(steps=[step(next=[{"condition_expr": {"run": 1}, "go_to": "one"}])]),
    )
    assert (wrong.status, wrong.code) == (422, "invalid_condition")
    assert "'one'" in wrong.message
    assert wrong.extra["detail"][0]["loc"] == ["steps", 0, "next", 0, "condition_expr"]
    unknown = refused(db, author, procedure(steps=[step(computable_id="lilavati.magic")]))
    assert (unknown.status, unknown.code) == (422, "unknown_computable")
    assert "'one'" in unknown.message
    assert unknown.extra["detail"][0]["loc"] == ["steps", 0, "computable_id"]


@pytest.mark.parametrize(
    "fields",
    [{"steps": [step()]}, {"materials": [{"text": "A bowl."}]}, {"purpose": {"text": "Heat."}}],
)
def test_only_a_procedure_has_steps(db, author, fields):
    data = rule_data(**fields) | {"rule_type": "CONDITIONAL"}
    assert error_code(lambda: make(db, author, data=data)) == (422, "invalid_data")


def test_an_old_rule_keeps_its_form(db, author):
    """The defaults of a different rule are empty. So a page can send them back."""
    node = make(db, author, data=rule_data())
    assert (node.data["steps"], node.data["materials"]) == ([], [])
    assert new_version(db, node.item_id, 1, node.data, author, None).data == node.data


def test_a_text_line_of_a_step_needs_a_passage(db, author, passage):
    no_id = {"text": "Heat it.", "label": "TEXT"}
    unknown = {**no_id, "passage_item_id": str(uuid.uuid4())}
    for place in ({"steps": [step(how=no_id)]}, {"materials": [no_id]}, {"purpose": no_id}):
        assert refused(db, author, procedure(**place)).code == "invalid_data"
    for place in ({"steps": [step(how=unknown)]}, {"materials": [unknown]}):
        assert refused(db, author, procedure(**place)).code == "passage_not_released"
    good = make(db, author, data=procedure(steps=[step(how=cited(passage))]))
    assert good.data["steps"][0]["how"]["label"] == "TEXT"


def test_the_facts_of_the_decisions_and_of_the_calculations(db, author):
    steps = [
        step(next=[{"condition_expr": HOT, "go_to": "two"}]),
        step("two", computable_id="lilavati.triangle_area@1"),
    ]
    facts = rule_facts(make(db, author, data=procedure(steps=steps)).data)
    assert {name: fact.kind for name, fact in facts.items()} == {
        "water": "text",
        "base": "number",
        "height": "number",
    }
    other_kind = [step(next=[{"condition_expr": {"eq": ["water", 3]}, "go_to": "one"}])]
    call = lambda: make(db, author, data=procedure(steps=other_kind))  # noqa: E731
    assert error_code(call) == (422, "fact_kind_conflict")


# The passages of the steps


def test_a_deleted_passage_of_a_step_makes_the_procedure_stale_or_suspended(
    db, author, people, passage, other
):
    steps = [step(how=cited(passage)), step("two", "Fill the bowl.")]
    only = published(db, author, *people, data=procedure(passage, steps=steps), label="Bowl one")
    # The evidence has a different passage. Only a line of a step cites the deleted one.
    line = published(db, author, *people, data=procedure(other, steps=steps), label="Bowl two")
    delete(db, passage, author)
    assert (only.status, line.status) == ("suspended", "stale")
    draft = versions(db, line)[-1]
    assert (draft.version, draft.status) == (2, "draft")
    how = draft.data["steps"][0]["how"]
    assert (how["text"], how["passage_item_id"]) == (NOT_STATED, None)
    assert draft.data["steps"][0]["action"]["text"] == "Take the bowl."


def test_a_purge_removes_the_words_from_the_steps(db, author, people, passage, other):
    said = cited(passage, "Heat it as the verse tells.", "COMMENTATOR")
    data = procedure(passage, other, steps=[step(how=said)], materials=[cited(passage)])
    rule = published(db, author, *people, data=data, label="Bowl")
    owner = make_user(db, "reader")
    draft = forge.start_draft(db, owner, [passage.item_id], AREA)
    steps = [step(), step("two", how=cited(passage))]
    forge.edit_draft(db, draft, owner, rule=procedure(steps=steps, materials=[cited(passage)]))
    # In this draft, the lines lost the passage before the purge.
    lost = forge.start_draft(db, owner, [passage.item_id], AREA)
    forge.edit_draft(db, lost, owner, rule=procedure(steps=steps, materials=[cited(passage)]))
    code = passage.ref
    removed = delete(db, passage, author)
    forge.advance(db, lost, "keep", owner)
    assert {change["line"] for change in lost.line_changes} >= {"steps.two.how", "materials.1"}
    purge(db, removed.id, code, people[2])
    db.expire_all()
    assert rule.status == "purged"
    assert rule.data["steps"][0]["how"]["text"] == "reference removed"
    for row in (draft, lost):
        assert row.rule["steps"][1]["how"]["text"] == "reference removed"
        assert row.rule["steps"][0]["action"]["text"] == "Take the bowl."
    assert columns_with(db, [SECRET, "as the verse tells"]) == set()


def test_the_copy_does_not_have_the_words_of_a_removed_passage(
    db, author, people, passage, other, graph
):
    data = procedure(other, steps=[step(how=cited(passage))], materials=[cited(passage)])
    rule = published(db, author, *people, data=data)
    neo4j_sync.sync_outbox(db, graph)

    def shown():
        copy = json.loads(graph.nodes[str(rule.item_id)]["data"])
        return copy["steps"][0]["how"]["text"], copy["materials"][0]["text"]

    assert shown() == (SECRET, SECRET)
    # The trigger must find a passage that only a line of a step cites.
    for valid, words in ((False, "reference removed"), (True, SECRET)):
        db.get(Release, passage.release_id).valid = valid
        db.flush()
        neo4j_sync.sync_outbox(db, graph)
        assert shown() == (words, words)


def test_a_reviewer_judges_the_passage_of_a_step_first(client, db, author, reviewer, passage):
    node = make(db, author, data=procedure(steps=[step(how=cited(passage))]))
    login_as(client, reviewer)
    answer = client.get(f"/api/v1/knowledge/{node.code}")
    [version] = answer.json()["versions"]
    assert version["judgement_needed"] and SECRET not in answer.text
    assert version["source_passage_ids"] == [str(passage.item_id)]


# The search, the safety flags, and the list


def test_the_search_texts_have_the_steps(db, author):
    node = make(
        db,
        author,
        label="Bowl",
        data=procedure(
            purpose={"text": "Clean water."},
            materials=[{"text": "A Copper jar."}],
            steps=[step(how={"text": "Use mṛdu heat."})],
        ),
    )
    key = db.execute(text("SELECT search_key FROM nodes WHERE id = :id"), {"id": node.id})
    key = key.scalar_one()
    for words in ("clean water.", "a copper jar.", "take the bowl.", "use mrdu heat."):
        assert words in key
    assert "not stated" not in key and "one" not in key.split()
    for words in ("Clean water.", "A Copper jar.", "Take the bowl.", "Use mṛdu heat."):
        assert words in node_text(node)


def test_the_flags_name_the_line_of_a_step(db):
    dose, stop = {"text": "Take 5 tablets each day."}, {"text": "Stop taking your medicine."}
    data = procedure(steps=[step(how=dose), step("two", use=stop)], materials=[stop])
    flags = safety_flags(db, "rule", "Bowl", data)
    # A dose does not hide a released procedure. So it is not a flag.
    assert [(f.line, f.topics) for f in flags] == [
        ("materials.1", ["stop_medicine"]),
        ("steps.two.use", ["stop_medicine"]),
    ]
    open_data = procedure(steps=[step(how=dose)])
    assert safety_flags(db, "rule", "Bowl", open_data) == []
    # The engine hides a personal procedure and each different rule with a dose.
    [flag] = safety_flags(db, "rule", "Bowl", open_data, library="personal")
    assert (flag.line, flag.topics) == ("steps.one.how", ["dose"])
    assert safety_flags(db, "rule", "Bowl", rule_data(how=dose))


def test_the_list_filters_procedures(client, db, author):
    wanted = make(db, author, data=procedure())
    make(db, author, data=rule_data())
    changed = make(db, author, data=procedure())
    # The newest version decides.
    new_version(db, changed.item_id, 1, rule_data(), author, None)
    login_as(client, author)
    url = "/api/v1/knowledge?rule_type="
    assert [row["code"] for row in client.get(f"{url}PROCEDURE").json()] == [wanted.code]
    assert wanted.code not in {row["code"] for row in client.get(f"{url}INTERPRETIVE").json()}
    assert client.get(f"{url}COOKING").status_code == 422


def test_the_public_areas(db):
    rows = {row.area: row.public for row in db.execute(select(AreaSetting)).scalars()}
    assert rows == {
        "gita_yoga": True,
        "mathematics": True,
        "jyotisha": True,
        "ayurveda": True,
        "mantra_tantra": False,
    }
    author = make_user(db, "developer", totp=True)
    rule = create_item(db, type="rule", label="A", data=procedure(), area="ayurveda", actor=author)
    assert rule.area == "ayurveda"
