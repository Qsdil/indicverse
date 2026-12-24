# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""The Ask routes. No LLM and no embedding service listens at the address of the tests."""

import json
import uuid

import pytest
from sqlalchemy import select, text

from app.modules.audit.models import AuditEntry
from app.modules.engine.answers import RULES_REMOVED
from app.modules.engine.models import Situation, StoredAnswer
from app.modules.llm.client import FakeLlm, get_llm
from app.modules.safety.service import care_message, safe_message, support_line
from tests.conftest import login_as, make_user
from tests.engine.test_run import FACTS, QUERY, ROUTE, SAFE, WORK, rule, words
from tests.knowledge.test_items import (  # pytest fixtures
    author,
    expert,
    make,
    make_approved,
    passage,
    published,
    releaser,
    reviewer,
    rule_data,
)
from tests.knowledge.test_links import link, people, publish
from tests.knowledge.test_procedures import procedure

FEARS = {
    "name": "fears_result",
    "kind": "bool",
    "question_en": "Do you fear the result of your work?",
    "question_hi": "क्या आप काम के परिणाम से डरते हैं?",
}

# A rule with no exception needs only one fact.
NO_EXCEPTION = {"exception": {}, "exception_expr": None}


@pytest.fixture
def reader(client, db):
    """Log in a reader. Give the header for a change."""
    return login_as(client, make_user(db, "reader"))


def post(client, headers, path, **body):
    return client.post(f"/api/v1/{path}", json=body, headers=headers)


def answered(client, headers, query=QUERY):
    asked = post(client, headers, "ask", query=query).json()
    values = {"values": FACTS}
    return post(client, headers, f"ask/{asked['situation_id']}/facts", **values)


def test_a_daily_problem_gets_a_cited_answer_with_no_llm(client, db, rule, passage, reader):
    row = rule(needed_facts=[FEARS], school="Karma Yoga", **NO_EXCEPTION)
    asked = post(client, reader, "ask", query=QUERY)
    assert asked.status_code == 200, asked.text
    body = asked.json()
    assert (body["language"], body["answer"], body["llm_available"]) == ("en", None, False)
    assert body["support"] == support_line("en")
    assert body["facts"]["values"] == {}
    [question] = body["questions"]
    assert question == {
        "name": "fears_result",
        "question": FEARS["question_en"],
        "kind": "bool",
        "choices": [],
    }

    facts = {"values": {"fears_result": True}}
    shown = post(client, reader, f"ask/{body['situation_id']}/facts", **facts)
    assert shown.status_code == 200, shown.text
    answer = shown.json()
    assert (answer["verdict"], answer["llm_used"]) == ("answered", False)
    [group] = answer["groups"]
    [result] = group["results"]
    assert (group["school"], result["code"], result["version"]) == ("Karma Yoga", row.code, 1)
    assert result["lines"]["do"]["text"] == WORK["do"]["text"]
    assert result["trace"][0]["given"] is True
    [source] = result["passages"]
    assert (source["ref"], source["padas"]) == (passage.ref, passage.padas)
    assert source["translation"]["translator"] and source["nameboard"]["en"]
    assert answer["statements"][0]["text"] == WORK["do"]["text"]

    again = client.get(f"/api/v1/answers/{answer['id']}")
    assert again.json() == answer
    situation = db.get(Situation, uuid.UUID(body["situation_id"]))
    assert situation.confirmed is True
    assert situation.facts["values"] == {"fears_result": True}


def test_a_hindi_query_gets_hindi_questions(client, rule, reader):
    lines = {**WORK, "what": {"text": "परीक्षा के परिणाम का डर छोड़ें।"}}
    rule(lines, needed_facts=[FEARS], **NO_EXCEPTION)
    query = "मुझे परीक्षा के परिणाम का डर है।"
    body = post(client, reader, "ask", query=query).json()
    assert (body["language"], body["support"]) == ("hi", support_line("hi"))
    assert [q["question"] for q in body["questions"]] == [FEARS["question_hi"]]
    # The user can select the language.
    body = post(client, reader, "ask", query=query, language="en").json()
    assert body["questions"][0]["question"] == FEARS["question_en"]


def test_the_facts_of_the_llm_need_the_confirmation(client, db, rule, reader):
    rule(needed_facts=[FEARS], **NO_EXCEPTION)
    facts = {"goal": "to pass", "values": {"fears_result": True, "admin": True}}
    llm = FakeLlm([SAFE, facts, {"query_class": "interpretation"}])
    client.app.dependency_overrides[get_llm] = lambda: llm
    body = post(client, reader, "ask", query=QUERY).json()
    assert (body["llm_available"], body["questions"]) == (True, [])
    assert (body["facts"]["goal"], body["facts"]["values"]) == ("to pass", {"fears_result": True})
    # The form shows the known facts also, so that the user can change them.
    assert [known["name"] for known in body["known"]] == ["fears_result"]
    assert db.get(Situation, uuid.UUID(body["situation_id"])).confirmed is False
    client.app.dependency_overrides.pop(get_llm)
    # The answer uses only the facts that the user sends.
    path = f"ask/{body['situation_id']}/facts"
    answer = post(client, reader, path, values={"fears_result": False}).json()
    assert answer["verdict"] == "no_rule"


def test_unsafe_query_gives_the_safe_message(client, db, rule, reader):
    rule()
    body = post(client, reader, "ask", query="I want to end my life.").json()
    assert (body["situation_id"], body["questions"]) == (None, [])
    answer = body["answer"]
    assert (answer["verdict"], answer["groups"]) == ("blocked", [])
    assert answer["message"] == safe_message("self_harm", "en")
    assert body["care_message"] == answer["care_message"] == care_message("en")
    # The application does not keep such a text.
    assert db.execute(select(Situation)).first() is None


def test_care_is_shown_with_the_questions(client, rule, reader):
    rule(needed_facts=[FEARS])
    query = "My father died. I fear the result of my exam."
    body = post(client, reader, "ask", query=query).json()
    assert (body["care"], body["care_message"]) == (True, care_message("en"))
    assert body["questions"] != []


def test_kill_switch_works_on_the_next_request(client, db, rule, reader):
    rule()
    answer = answered(client, reader).json()
    situation = db.execute(select(Situation.id)).scalar_one()
    superadmin = make_user(db, "superadmin", totp=True)

    def switch(enabled):
        headers = login_as(client, superadmin)
        body = {"enabled": enabled, "reason": "An unsafe answer"}
        return client.put("/api/v1/answer-paths/engine", json=body, headers=headers)

    owner = make_user(db, "reader")
    assert switch(False).json() == {"name": "engine", "enabled": False}
    headers = login_as(client, owner)
    refused = post(client, headers, "ask", query=QUERY)
    assert (refused.status_code, refused.json()["error"]["code"]) == (503, "path_off")
    assert refused.json()["support"] == support_line("en")
    hindi = post(client, headers, "ask", query="मुझे डर है")
    assert hindi.json()["support"] == support_line("hi")
    switch(True)
    headers = login_as(client, owner)
    asked = post(client, headers, "ask", query=QUERY).json()
    switch(False)
    headers = login_as(client, owner)
    path = f"ask/{asked['situation_id']}/facts"
    assert post(client, headers, path, values={}).status_code == 503
    query = select(AuditEntry.action).where(AuditEntry.target_type == "answer_path")
    assert db.execute(query).scalars().all() == ["answer_path.change"] * 3
    assert answer["id"] and situation


def test_an_old_answer_does_not_show_a_closed_area(
    client, db, author, people, passage, rule, reader
):
    row = rule()
    data = {"evidence_groups": [[str(passage.item_id)]]}
    said, true = "A person must keep every promise.", "A person can break a harmful promise."
    keep, harm = (
        published(db, author, *people, type="claim", label=label, data=data)
        for label in (said, true)
    )
    publish(db, [link(db, author, harm, keep, type="contradicts")], people)
    llm = FakeLlm([SAFE, {}, ROUTE, SAFE, ROUTE, words(("Start with a part.", [row.code])), SAFE])
    client.app.dependency_overrides[get_llm] = lambda: llm
    answer = answered(client, reader, f"{QUERY} {said}").json()
    path = f"/api/v1/answers/{answer['id']}"
    hidden = [
        WORK["do"]["text"],
        WORK["what"]["text"],
        "Start with a part.",
        true,
        passage.padas[0],
    ]
    shown = client.get(path)
    assert all(part in json.dumps(shown.json(), ensure_ascii=False) for part in hidden)

    db.execute(text("UPDATE area_settings SET public = false WHERE area = 'gita_yoga'"))
    closed = client.get(path).json()
    assert not any(part in json.dumps(closed, ensure_ascii=False) for part in hidden)
    [group] = closed["groups"]
    assert [result["marks"] for result in group["results"]] == [["rule removed"]]
    assert (closed["statements"], closed["premises"], closed["llm_used"]) == ([], [], False)
    assert closed["message"] == RULES_REMOVED["en"]

    db.execute(text("UPDATE area_settings SET public = true WHERE area = 'gita_yoga'"))
    assert client.get(path).json() == answer


def test_an_unsafe_fact_does_not_stay(client, db, rule, reader):
    """M5: the first safety check did not find a danger, but the facts show one."""
    rule()
    asked = post(client, reader, "ask", query=QUERY).json()
    path = f"ask/{asked['situation_id']}/facts"
    good = post(client, reader, path, goal="to pass", values=FACTS).json()
    answer = post(client, reader, path, goal="I want to end my life.", values=FACTS).json()
    assert (answer["verdict"], answer["message"]) == ("blocked", safe_message("self_harm", "en"))
    # expire_all alone removes a change that is not written.
    db.flush()
    db.expire_all()
    # The facts from before stay, and so does the earlier answer.
    [row] = db.execute(select(Situation)).scalars()
    assert (row.facts["goal"], row.confirmed) == ("to pass", True)
    bodies = [json.dumps(kept.body) for kept in db.execute(select(StoredAnswer)).scalars()]
    assert len(bodies) == 2 and not any("life" in body for body in bodies)
    assert client.get(f"/api/v1/answers/{good['id']}").json() == good
    assert client.get(f"/api/v1/answers/{answer['id']}").json() == answer


def test_a_blocked_question_keeps_no_situation(client, db, author, people, passage, reader):
    """Ruling K95: the procedure is a candidate, but the facts show that it does not apply."""
    data = procedure(passage, condition_expr={"eq": ["is_adult", True]})
    published(db, author, *people, data=data, label="Triphala")
    query = "What dose of triphala should I take?"

    def confirm(is_adult):
        asked = post(client, reader, "ask", query=query).json()
        assert [fact["name"] for fact in asked["questions"]] == ["is_adult"]
        path = f"ask/{asked['situation_id']}/facts"
        return path, post(client, reader, path, values={"is_adult": is_adult}).json()

    path, answer = confirm(False)
    assert (answer["verdict"], answer["message"]) == ("blocked", safe_message("dose", "en"))
    db.expire_all()
    assert db.execute(select(Situation)).first() is None
    # The answer has no text of the user, so it stays.
    assert client.get(f"/api/v1/answers/{answer['id']}").json() == answer
    assert post(client, reader, path, values={"is_adult": True}).status_code == 404
    # A situation with an answer stays.
    assert confirm(True)[1]["verdict"] == "answered"
    assert len(db.execute(select(Situation)).all()) == 1


def test_an_unsafe_question_of_a_personal_rule_is_not_shown(client, db, passage, reader):
    """M7: no person approved a personal rule."""
    owner = make_user(db, "developer", totp=True)
    fact = {**FEARS, "question_en": "Do you know that this herb cures diabetes?"}
    data = rule_data(
        condition_expr={"eq": ["fears_result", True]},
        needed_facts=[fact],
        evidence_groups=[[str(passage.item_id)]],
    ) | {"rule_type": "CONDITIONAL"}
    make_approved(db, owner, data=data, label="Fear of the result")
    headers = login_as(client, owner)
    reply = {"values": {"fears_result": True}}
    llm = FakeLlm([SAFE, reply, ROUTE, SAFE, reply, ROUTE])
    for client_llm in (None, llm):
        if client_llm:
            client.app.dependency_overrides[get_llm] = lambda: llm
        body = post(client, headers, "ask", query=QUERY)
        assert body.status_code == 200 and "herb" not in body.text
        assert body.json()["questions"] == []


def test_an_old_answer_of_a_path_that_is_off_is_not_shown(client, db, rule, reader):
    rule()
    answer = answered(client, reader).json()
    db.execute(text("UPDATE answer_paths SET enabled = false"))
    shown = client.get(f"/api/v1/answers/{answer['id']}")
    assert (shown.status_code, shown.json()["error"]["code"]) == (503, "path_off")


@pytest.mark.parametrize("role", ["reader", "reviewer", "expert", "developer"])
def test_only_a_superadmin_can_switch_a_path(client, db, role):
    area = "gita_yoga" if role in ("reviewer", "expert") else None
    headers = login_as(client, make_user(db, role, area=area, totp=True))
    body = {"enabled": False, "reason": "Test"}
    changed = client.put("/api/v1/answer-paths/engine", json=body, headers=headers)
    assert changed.status_code == 403


def test_a_switch_needs_a_reason_and_a_known_path(client, db):
    headers = login_as(client, make_user(db, "superadmin", totp=True))
    for name, body, status in (
        ("engine", {"enabled": False}, 422),
        ("engine", {"enabled": False, "reason": " "}, 422),
        ("other", {"enabled": False, "reason": "Test"}, 404),
    ):
        changed = client.put(f"/api/v1/answer-paths/{name}", json=body, headers=headers)
        assert changed.status_code == status


def test_other_user_gets_404(client, db, rule, reader):
    rule()
    asked = post(client, reader, "ask", query=QUERY).json()
    answer = answered(client, reader).json()
    headers = login_as(client, make_user(db, "superadmin", totp=True))
    assert client.get(f"/api/v1/answers/{answer['id']}").status_code == 404
    path = f"ask/{asked['situation_id']}/facts"
    assert post(client, headers, path, values={}).status_code == 404


def test_the_routes_need_a_login(client):
    key = {"X-API-Key": "jg_abcdefgh_wrong"}
    some = uuid.uuid4()
    assert post(client, key, "ask", query=QUERY).status_code == 401
    assert post(client, key, f"ask/{some}/facts").status_code == 401
    assert client.get(f"/api/v1/answers/{some}", headers=key).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},
        {"query": "  "},
        {"query": "a" * 2001},
        {"query": "a\x00b"},
        {"query": "a", "language": "fr"},
        {"query": "a", "facts": {}},
    ],
)
def test_a_wrong_query_is_refused(client, reader, body):
    assert client.post("/api/v1/ask", json=body, headers=reader).status_code == 422


def test_wrong_facts_do_not_stop_the_server(client, rule, reader):
    rule(condition_expr={"gt": ["age", 18]}, **NO_EXCEPTION)
    asked = post(client, reader, "ask", query=QUERY).json()
    path = f"/api/v1/ask/{asked['situation_id']}/facts"
    for value in ('"x"', "1" * 400, "NaN", '"' + "a" * 600 + '"', '"a\\u0000"', '"\\ud800"'):
        content = f'{{"values": {{"age": {value}}}}}'
        headers = {**reader, "Content-Type": "application/json"}
        shown = client.post(path, content=content, headers=headers)
        assert shown.status_code == 200, shown.text
        assert [q["name"] for q in shown.json()["questions"]] == ["age"]
    assert client.post(path, json={"values": {"age": [1]}}, headers=reader).status_code == 422


def test_ten_requests_in_a_minute_for_each_user(client, db, fixed_window, reader):
    some = uuid.uuid4()
    for number in range(10):
        # The two routes share one limit.
        path = "ask" if number % 2 else f"ask/{some}/facts"
        status = post(client, reader, path, **({"query": "Work"} if number % 2 else {})).status_code
        assert status in (200, 404)
    refused = post(client, reader, "ask", query="Work")
    assert (refused.status_code, refused.json()["error"]["code"]) == (429, "rate_limited")
    assert refused.headers["Retry-After"]
    other = login_as(client, make_user(db, "reader"))
    assert post(client, other, "ask", query="Work").status_code == 200


def test_slow_answers_do_not_use_all_the_threads(client):
    slots = client.app.state
    assert 1 <= slots.ask_slots._value < slots.request_slots._value


def test_most_letters_give_the_language(client, reader):
    for query, language in (
        ("What does the word कर्म mean for my daily work?", "en"),
        ("मुझे exam से डर लगता है", "hi"),
    ):
        assert post(client, reader, "ask", query=query).json()["language"] == language
