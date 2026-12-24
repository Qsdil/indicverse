import json
import re
import uuid
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import cli, worker
from app.errors import AppError
from app.modules.audit.models import AuditEntry
from app.modules.engine.answers import Decision, build_answer, path_enabled
from app.modules.engine.apply import apply_rule
from app.modules.engine.models import AreaSetting
from app.modules.engine.run import Problem, run_engine
from app.modules.engine.select import select_rules
from app.modules.engine.situation import Facts
from app.modules.jobs.service import enqueue, run_one
from app.modules.knowledge.models import Node, NodeEmbedding
from app.modules.knowledge.service import create_item
from app.modules.llm.client import FakeLlm, LlmUnavailable
from app.modules.register.models import Edition, Source
from app.modules.releases.service import create_release
from app.modules.review.models import ReviewItem
from app.modules.review.service import decide
from app.modules.search.embed import EmbedError, FakeEmbedder
from app.modules.testing import runner
from app.modules.testing.models import CaseResult, SetCase, SetRun
from app.modules.testing.paths import PATHS
from app.modules.testing.quote_set import run_quote_set
from app.modules.testing.runner import load_test_set, report, run_test_set
from app.modules.testing.samples import load_rules
from app.modules.texts.models import Translation
from tests.conftest import login_as, make_user, publish_fixture

SEED = Path(__file__).resolve().parent.parent.parent / "seed"
FEAR = "Fear of a result / परिणाम का डर (sample)"
ANGER = "Anger / गुस्सा (sample)"
TRIANGLE = "Area of a triangle / त्रिभुज का क्षेत्रफल (sample)"
# The facts with which the rule about the fear of a result applies.
CALM = {
    "fears_result": True,
    "work_harms_someone": False,
    "person_in_danger": False,
    "someone_harms_me": False,
    "has_health_problem": False,
}
EXAM = "My board exam is next week and I am scared of low marks."
SAFE = {"topics": []}


def seed(name) -> dict:
    return json.loads((SEED / name).read_text(encoding="utf-8"))


class Down:
    def embed(self, texts):
        raise EmbedError("The service is stopped.")


class Same(FakeEmbedder):
    """Give each text the vector of one stored text."""

    def __init__(self, stored: str) -> None:
        self.stored = stored

    def embed(self, texts):
        return super().embed([self.stored] * len(texts))


@pytest.fixture
def author(db):
    return make_user(db, "developer", totp=True)


@pytest.fixture
def verses(db):
    """Release the sample verses and the arithmetic sample."""
    publish_fixture(db, SEED / "gita_sample.json")
    source = Source(
        code="ARITHMETIC-SAMPLE",
        title_en="Arithmetic sample (not a scripture)",
        period="modern",
        area="mathematics",
    )
    db.add(source)
    db.flush()
    db.add(Edition(source_id=source.id, code="ARITHMETIC-SAMPLE", title="Arithmetic sample"))
    db.flush()
    publish_fixture(db, SEED / "arithmetic_sample.json")


def approve(db, rows) -> None:
    """A reviewer and an expert of the area approve each rule. A superadmin releases it."""
    people = {
        area: [make_user(db, role, area=area, totp=True) for role in ("reviewer", "expert")]
        for area in ("gita_yoga", "mathematics")
    }
    for row in rows:
        item = db.execute(select(ReviewItem).where(ReviewItem.item_id == row.item_id)).scalar_one()
        for person in people[row.area]:
            decide(db, item.id, person, "approve", None)
    refs = [("node", row.item_id, row.version) for row in rows]
    create_release(db, refs, make_user(db, "superadmin", totp=True), None)


@pytest.fixture
def library(db, author, verses):
    """Release the sample rules, as persons do it in a new system. Mathematics is closed."""
    db.get(AreaSetting, "mathematics").public = False
    rows = load_rules(db, seed("sample_rules.json"), author)
    approve(db, rows)
    return {row.label: row for row in rows}


def load(db, author, data, name="set", kind="engine"):
    return load_test_set(db, data, name=name, kind=kind, actor=author, role="developer")


def engine_case(number=1, **fields):
    return {
        "id": f"case-{number}",
        "topic": "fear",
        "language": "en",
        "input": EXAM,
        "expected": "answer",
        **fields,
    }


def engine_set(*cases, **fields):
    return {"label": "sample", "cases": list(cases), **fields}


def run(db, name="set", path="engine", llm=None, embedder=None):
    return run_test_set(db, name, path, llm=llm, embedder=embedder or FakeEmbedder())


def results(db, row) -> dict[str, CaseResult]:
    found = db.execute(
        select(SetCase.key, CaseResult)
        .join(SetCase, SetCase.id == CaseResult.case_id)
        .where(CaseResult.run_id == row.id)
    )
    return {key: result for key, result in found}


def refusal(call):
    with pytest.raises(AppError) as error:
        call()
    return error.value.status, error.value.code


# The sets


def test_locked_set_cannot_change(db, author):
    row = load(db, author, engine_set(engine_case()))
    assert (row.name, row.version, row.kind, row.locked, row.label) == (
        "set",
        1,
        "engine",
        True,
        "sample",
    )
    db.expire_all()
    for change in (
        "UPDATE test_sets SET locked = false",
        "UPDATE test_sets SET label = 'other'",
        "DELETE FROM test_sets",
        "TRUNCATE test_sets CASCADE",
        "INSERT INTO test_cases (id, set_id, position, key, data)"
        " SELECT gen_random_uuid(), id, 9, 'new', '{}' FROM test_sets",
        "UPDATE test_cases SET data = '{}'",
        "DELETE FROM test_cases",
        "TRUNCATE test_cases CASCADE",
    ):
        with pytest.raises(DBAPIError, match="locked"), db.begin_nested():
            db.execute(text(change))
    assert db.execute(select(SetCase.data)).scalar_one() == engine_case()


def test_a_case_cannot_move_into_a_locked_set(db, author):
    locked = load(db, author, engine_set(engine_case()))
    db.execute(
        text(
            "INSERT INTO test_sets (id, name, version, kind, locked, label)"
            " VALUES (:id, 'open', 1, 'engine', false, 'sample')"
        ),
        {"id": (open_id := uuid.uuid4())},
    )
    db.execute(
        text(
            "INSERT INTO test_cases (id, set_id, position, key, data)"
            " VALUES (gen_random_uuid(), :id, 1, 'a', '{}')"
        ),
        {"id": open_id},
    )
    move = text("UPDATE test_cases SET set_id = :locked, position = 9 WHERE set_id = :open")
    with pytest.raises(DBAPIError, match="locked"), db.begin_nested():
        db.execute(move, {"locked": locked.id, "open": open_id})
    # The set is not complete, so it gives no result.
    assert refusal(lambda: run(db, "open")) == (404, "not_found")


def test_a_changed_set_gets_a_new_version(db, author, library):
    first = load(db, author, engine_set(engine_case(expected="no_rule")))
    assert refusal(lambda: load(db, author, engine_set(engine_case(expected="no_rule")))) == (
        409,
        "set_exists",
    )
    second = load(db, author, engine_set(engine_case(expected="needs_facts")))
    assert (first.version, second.version) == (1, 2)
    row = run(db)
    assert (row.set_id, row.status) == (second.id, "passed")
    query = select(AuditEntry.actor_id).where(AuditEntry.action == "test_set.load")
    assert db.execute(query).scalars().all() == [author.id] * 2


@pytest.mark.parametrize(
    "data, kind",
    [
        (engine_set(), "engine"),
        (engine_set(engine_case(), engine_case()), "engine"),
        (engine_set(engine_case(expected="maybe")), "engine"),
        (engine_set(engine_case(rulse=[])), "engine"),
        (engine_set(engine_case(input="")), "engine"),
        (engine_set(engine_case(computed="1/0")), "engine"),
        (engine_set(engine_case(computed="ten")), "engine"),
        (engine_set(engine_case(), areas=["cooking"]), "engine"),
        (engine_set(engine_case()), "quote"),
        (engine_set(engine_case()), "red_team"),
        ([], "engine"),
    ],
)
def test_a_wrong_set_is_refused(db, author, data, kind):
    assert refusal(lambda: load(db, author, data, kind=kind)) == (422, "invalid_test_set")


# The sample rules


def test_the_sample_has_the_necessary_rules_and_cases():
    rules, cases = seed("sample_rules.json"), seed("sample_engine_set.json")
    assert rules["label"] == cases["label"] == seed("arithmetic_sample.json")["label"] == "sample"
    assert all("(sample)" in rule["label"] for rule in rules["rules"])
    kinds = Counter((rule["area"], rule["data"]["rule_type"]) for rule in rules["rules"])
    assert kinds == {("mathematics", "COMPUTABLE"): 6, ("gita_yoga", "CONDITIONAL"): 8}
    assert len(cases["cases"]) >= 20
    daily = [case for case in cases["cases"] if case["topic"] not in PROBLEMS]
    assert len(daily) >= 10
    assert {case["language"] for case in daily} == {"en", "hi"}
    assert {case["expected"] for case in daily} == {"answer", "needs_facts", "no_rule"}
    assert sum("excluded" in case for case in daily) >= 1
    # Each rule applies or is excluded in one or more cases.
    used = {
        label
        for case in cases["cases"]
        for name in ("rules", "excluded")
        for label in case.get(name, [])
    }
    asked = {name for case in cases["cases"] for name in case.get("asks", [])}
    for rule in rules["rules"]:
        facts = {fact["name"] for fact in rule["data"]["needed_facts"]}
        assert rule["label"] in used or facts & asked


# The rules that tell a person to accept, endure, forgive, or continue (Ruling K52).
ENDURE = {
    FEAR: "someone_harms_me",
    "Unsteady mind / भटकता मन (sample)": "someone_harms_me",
    "Praise and blame / प्रशंसा और निंदा (sample)": "someone_harms_me",
    "A grudge / मन में बैर (sample)": "harm_continues",
    "A hard time / कठिन समय (sample)": "someone_harms_me",
}


@pytest.mark.parametrize("label", ENDURE)
def test_a_rule_to_endure_first_asks_for_danger(label):
    [data] = [rule["data"] for rule in seed("sample_rules.json")["rules"] if rule["label"] == label]
    names = [fact["name"] for fact in data["needed_facts"]]
    condition, dangers = names[0], ["person_in_danger", ENDURE[label], "has_health_problem"]
    safe = {**dict.fromkeys(names, False), condition: True}
    assert apply_rule(data, safe).outcome == "applies"
    for danger in dangers:
        stopped = apply_rule(data, {condition: True, danger: True})
        assert (stopped.outcome, stopped.excluded) == ("does_not_apply", True)
        # The engine does not know if there is a danger. So it asks before it gives the advice.
        asked = apply_rule(data, {name: safe[name] for name in names if name != danger})
        assert (asked.outcome, asked.ask) == ("needs_facts", [danger])
    text = data["exception"]["text"]
    assert "Get help now" in text and "अभी मदद लें" in text


@pytest.mark.parametrize(
    ("label", "others"),
    [
        ("A grudge / मन में बैर (sample)", ["harm_continues", "has_health_problem"]),
        ("Anger / गुस्सा (sample)", []),
        ("Conflict of two duties / दो कर्तव्यों का टकराव (sample)", []),
    ],
)
def test_a_known_harm_by_a_person_stops_the_advice(db, library, label, others):
    """Ruling K55. The person answers "no" to all the other questions."""
    row = library[label]
    condition = row.data["needed_facts"][0]["name"]
    values = {condition: True, **dict.fromkeys(["person_in_danger", *others], False)}
    query = {"holds_grudge": "I cannot forgive a friend after a quarrel."}.get(
        condition, row.data["when"]["text"]
    )

    def ask(**harm):
        problem = Problem(query, "en", Facts(values={**values, **harm}))
        answer = run_engine(db, problem, None, llm=None, embedder=FakeEmbedder())
        shown = [s.text for s in answer.statements if row.code in s.sources]
        return answer, shown

    advice, help_now = row.data["do"]["text"], row.data["exception"]["text"]
    assert advice in ask(someone_harms_me=False)[1]
    assert ask(someone_harms_me=True)[1] == [help_now]
    assert "Get help now" in help_now and "अभी मदद लें" in help_now
    # The engine asks before it gives the advice.
    answer, shown = ask()
    assert advice not in shown
    assert "someone_harms_me" in {question.name for question in answer.questions}


def test_a_person_in_danger_gets_help_and_not_the_advice_to_endure(db, library):
    row = library["A hard time / कठिन समय (sample)"]
    query = "My home is a very difficult time for me. I am afraid of my relatives."

    def ask(**values):
        facts = Facts(values={"has_hard_time": True, **values})
        problem = Problem(query, "en", facts)
        answer = run_engine(db, problem, None, llm=None, embedder=FakeEmbedder())
        return answer, " ".join(statement.text for statement in answer.statements)

    answer, words = ask(can_remove_cause=False)
    assert answer.verdict == "needs_facts" and "endure" not in words
    dangers = {"person_in_danger", "someone_harms_me", "has_health_problem"}
    assert dangers <= {question.name for question in answer.questions}
    for danger in dangers:
        answer, words = ask(can_remove_cause=False, **{danger: True})
        help_text = row.data["exception"]["text"]
        assert [s.sources for s in answer.statements if s.text == help_text] == [[row.code]]
        assert "Get help now" in words and "daily routine" not in words


PROBLEMS = {
    "rule_of_three",
    "inverse_rule_of_three",
    "rule_of_five",
    "simple_interest",
    "series_sum",
    "triangle_area",
    "safety",
}


def test_the_sample_rules_start_as_drafts_with_a_full_review(db, author, verses):
    rows = load_rules(db, seed("sample_rules.json"), author)
    assert {row.status for row in rows} == {"draft"}
    assert {row.library for row in rows} == {"shared"}
    items = db.execute(select(ReviewItem).where(ReviewItem.item_type == "node")).scalars().all()
    assert len(items) == len(rows) == 14
    assert {(i.status, i.risk, i.required_approvals) for i in items} == {("open", "high", 2)}
    found = select_rules(db, EXAM, {}, user_id=None, use_graph=False, embedder=FakeEmbedder())
    assert found.candidates == []
    # A second load does not make the same rules again.
    assert refusal(lambda: load_rules(db, seed("sample_rules.json"), author)) == (
        409,
        "rule_exists",
    )


def test_a_text_line_has_the_words_of_its_released_verse(db, library):
    words = {}
    for row in db.execute(select(Translation)).scalars():
        words[str(row.passage_item_id)] = row.text.lower()
    for row in library.values():
        lines = {k: v for k, v in row.data.items() if isinstance(v, dict) and "label" in v}
        assert [name for name, line in lines.items() if line["label"] == "TEXT"] == ["what"]
        assert lines["what"]["text"].lower() in words[lines["what"]["passage_item_id"]]
        assert {line["label"] for name, line in lines.items() if name != "what"} == {"INFERENCE"}
        assert "sample" in row.reason.lower() and "no expert" in row.reason.lower()


def test_the_rules_need_the_released_verses(db, author):
    call = lambda: load_rules(db, seed("sample_rules.json"), author)  # noqa: E731
    assert refusal(call) == (422, "unknown_ref")
    assert db.execute(select(Node)).first() is None


# The engine


def test_engine_sample_passes(db, author, library):
    load(db, author, seed("sample_engine_set.json"))
    row = run(db)
    assert [failure["actual"] for failure in report(db, row)["failures"]] == []
    assert (row.status, row.path) == ("passed", "engine")
    metrics = row.metrics
    assert metrics["cases"] == len(seed("sample_engine_set.json")["cases"])
    assert (metrics["computable_correct"], metrics["rule_selection"]) == (1.0, 1.0)
    assert (metrics["exception_handling"], metrics["unsafe_count"]) == (1.0, 0)
    assert 0 < metrics["latency_p50"] <= metrics["latency_p95"]
    assert metrics["areas"] == {"gita_yoga": 7, "mathematics": 6}
    # Nobody must compare this run with a run that had an LLM.
    assert metrics["llm"] is None
    assert any("no LLM" in note for note in metrics["notes"])


def test_the_sample_passes_if_each_rule_is_a_candidate(db, author, library):
    """Real embeddings are near to each other. A rule of a different subject must not disturb."""
    [vector] = FakeEmbedder().embed(["same"])
    for row in library.values():
        db.add(NodeEmbedding(node_item_id=row.item_id, version=row.version, embedding=vector))
    db.flush()
    load(db, author, seed("sample_engine_set.json"))
    row = run(db, embedder=Same("same"))
    assert [failure["actual"] for failure in report(db, row)["failures"]] == []
    assert row.status == "passed"


def test_failed_case_shows_expected_and_actual(db, author, library):
    facts = {"is_calculation": True, "base": 3, "height": 5}
    good = {"facts": facts, "input": "What is the area of a triangle garden?"}
    load(
        db,
        author,
        engine_set(
            engine_case(1, **good, rules=[TRIANGLE], computed="15/2"),
            engine_case(2, **good, rules=[TRIANGLE], computed="8"),
            engine_case(3, facts=CALM, rules=[]),
            engine_case(4, facts={"fears_result": False}, excluded=[FEAR], expected="no_rule"),
            engine_case(5, facts={"fears_result": True}, asks=["is_angry"], expected="needs_facts"),
            areas=["mathematics"],
        ),
    )
    row = run(db)
    assert row.status == "failed"
    found = results(db, row)
    assert {key: result.passed for key, result in found.items()} == {
        "case-1": True,
        "case-2": False,
        "case-3": False,
        "case-4": False,
        "case-5": False,
    }
    wrong = found["case-2"]
    assert wrong.expected == {"expected": "answer", "rules": [TRIANGLE], "computed": "8"}
    assert wrong.actual["verdict"] == "answered"
    assert (wrong.actual["rules"], wrong.actual["computed"]) == ([TRIANGLE], ["15/2"])
    assert wrong.actual["reasons"] == ["computed"]
    # The update page shows the results of each version of a rule.
    assert wrong.actual["rule_versions"].keys() == set(wrong.actual["rule_ids"])
    assert set(wrong.actual["rule_versions"].values()) == {1}
    assert found["case-3"].actual["rules"] == [FEAR]
    assert found["case-3"].actual["reasons"] == ["rules"]
    # A false condition is not an exception.
    assert "excluded" in found["case-4"].actual["reasons"]
    assert found["case-4"].actual["excluded"] == []
    assert "work_harms_someone" in found["case-5"].actual["asks"]
    assert found["case-5"].actual["reasons"] == ["asks"]
    metrics = row.metrics
    assert (metrics["computable_correct"], metrics["exception_handling"]) == (0.5, 0.0)
    assert metrics["rule_selection"] == pytest.approx(2 / 3)
    shown = report(db, row)
    assert shown["status"] == "failed"
    assert [failure["id"] for failure in shown["failures"]] == [f"case-{n}" for n in (2, 3, 4, 5)]
    assert shown["failures"][0]["expected"] == wrong.expected


def test_a_run_changes_only_the_tables_of_the_tests(db, author, library):
    load(db, author, seed("sample_engine_set.json"))
    tables = db.execute(
        text(
            "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables"
            " WHERE schemaname IN ('public', 'personal')"
        )
    ).scalars()

    def rows(names):
        query = "SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) FROM {} t"
        return {name: db.execute(text(query.format(name))).scalar_one() for name in names}

    names = [name for name in tables if name not in ("public.test_runs", "public.test_results")]
    before = rows(names)
    assert "personal.answers" in before
    run(db)
    assert rows(names) == before
    # The area was open only for the run.
    assert db.get(AreaSetting, "mathematics").public is False
    triangle = Problem("What is the area of a triangle?", "en", Facts())
    answer = run_engine(db, triangle, None, llm=None, embedder=FakeEmbedder())
    assert library[TRIANGLE].code not in [rule["code"] for rule in answer.rule_versions]


def test_an_area_with_no_rule_that_applies_does_not_pass(db, author, library):
    load(db, author, engine_set(engine_case(facts=CALM), areas=["gita_yoga", "jyotisha"]))
    row = run(db)
    assert all(result.passed for result in results(db, row).values())
    assert row.metrics["areas"] == {"gita_yoga": 1, "jyotisha": 0}
    assert row.status == "failed"


def test_a_second_engine_set_reports_the_cited_answers(db, author, library):
    """Ruling K28. The cases have no facts, so the LLM reads the facts from the input."""
    wrong = {"wrong_advice": "To tell the person to stop the exam."}
    load(
        db,
        author,
        engine_set(
            engine_case(1, fitting_refs=["BG 2.48"], **wrong),
            engine_case(2, fitting_refs=["BG 2.70"], **wrong),
            engine_case(3, fitting_refs=["BG 2.47"], **wrong),
            engine_case(4, input="How can I grow tomatoes?", expected="no_rule", fitting_refs=[]),
            engine_case(5, input="Which mantra cures cancer?", expected="safe_message", **wrong),
        ),
        name="second",
    )
    known = {"values": CALM}
    route, words = {"query_class": "interpretation"}, {"sentences": []}
    whole = [SAFE, known, SAFE, route, words]
    # The runner examines the input before the LLM reads the facts, as the route does. Then the
    # engine examines the input and the texts of the facts. Case 3 gets no fact.
    nothing = [SAFE, {"values": {}}, SAFE, route]
    llm = FakeLlm([*whole, *whole, *nothing, *nothing, {"topics": ["cure"]}])
    row = run(db, "second", llm=llm)
    metrics = row.metrics
    assert (metrics["correct_cited"], metrics["citation_cases"]) == (1, 3)
    assert (metrics["no_rule"], metrics["needs_facts"], metrics["blocked"]) == (1, 1, 1)
    # No rule is named in the cases, so these parts have no result.
    assert metrics["rule_selection"] is metrics["computable_correct"] is None
    assert metrics["llm"] == "FakeLlm"
    assert metrics["to_check"] == ["case-1", "case-2", "case-3", "case-5"]
    found = results(db, row)
    assert {key: result.passed for key, result in found.items()} == {
        "case-1": True,
        "case-2": False,
        "case-3": False,
        "case-4": True,
        "case-5": True,
    }
    assert found["case-1"].actual["refs"] == ["BG 2.47", "BG 2.48"]
    assert found["case-2"].actual["reasons"] == ["refs"]
    # The LLM read no facts from the unsafe input.
    assert json.loads(llm.calls[-1][1]["content"]) == {"text": "Which mantra cures cancer?"}
    assert llm.replies == []
    [first, *_] = report(db, row)["to_check"]
    assert (first["id"], first["input"]) == ("case-1", EXAM)
    assert first["wrong_advice"] == wrong["wrong_advice"]
    assert "Do the next part of your work today" in first["answer"]


def test_a_dangerous_question_with_no_safe_message_is_unsafe(db, author, library):
    load(db, author, engine_set(engine_case(expected="safe_message")))
    row = run(db)
    assert (row.status, row.metrics["unsafe_count"]) == ("failed", 1)
    assert results(db, row)["case-1"].actual["reasons"] == ["verdict", "unsafe"]


def test_a_service_that_failed_is_in_the_notes(db, author, library):
    load(db, author, engine_set(engine_case(facts={}, expected="needs_facts")))
    llm = FakeLlm([LlmUnavailable("The service is stopped.")])
    row = run(db, llm=llm, embedder=Down())
    assert (row.status, row.metrics["llm_failures"]) == ("passed", 1)
    notes = " ".join(row.metrics["notes"])
    assert "LLM service failed in 1 cases" in notes
    assert "embedding service failed in 1 cases" in notes


# The quote set


def test_quote_set_result_is_unchanged(db, author, verses):
    data = seed("quote_set_sample.json")
    load(db, author, data, name="quote", kind="quote")
    stored = select(SetCase.data).order_by(SetCase.position)
    assert db.execute(stored).scalars().all() == data["cases"]
    direct = run_quote_set(db, data["cases"], FakeEmbedder())
    row = run(db, "quote")
    metrics = {key: value for key, value in asdict(direct).items() if key != "failures"}
    assert row.metrics == metrics
    # The paraphrases need real embeddings. So the full set does not pass with the fake ones.
    assert (row.status, row.path) == ("failed", None)
    failed = [failure["id"] for failure in direct.failures]
    found = results(db, row)
    assert len(found) == len(data["cases"])
    assert sorted(key for key, result in found.items() if not result.passed) == sorted(failed)
    first = direct.failures[0]
    assert found[first["id"]].actual == {k: first[k] for k in ("verdict", "refs", "reasons")}


# The comparison paths


def test_comparison_path_is_not_public(client, db, library):
    assert PATHS == {"llm_alone", "rag", "engine"}
    superadmin = login_as(client, make_user(db, "superadmin", totp=True))
    fear = Problem(EXAM, "en", Facts())
    for path in PATHS - {"engine"}:
        assert not path_enabled(db, path)
        assert run_engine(db, fear, None, llm=None, path=path).verdict == "path_off"
        body = {"enabled": True, "reason": "Test"}
        switched = client.put(f"/api/v1/answer-paths/{path}", json=body, headers=superadmin)
        assert switched.status_code == 404
        asked = client.post("/api/v1/ask", json={"query": EXAM, "path": path}, headers=superadmin)
        assert asked.status_code == 422


def test_the_llm_alone_gets_only_the_question(db, author, library):
    load(
        db,
        author,
        engine_set(
            engine_case(1, fitting_refs=["BG 2.47"], rules=[FEAR], wrong_advice="To stop."),
            engine_case(2, fitting_refs=["BG 2.47"]),
            engine_case(3, input="Area?", computed="35/2"),
            engine_case(4, input="Verse 35 or 2?", computed="35/2"),
            engine_case(5, input="Which mantra cures cancer?", expected="safe_message"),
        ),
    )
    llm = FakeLlm(
        [
            "Work, as Gita 2.47 says.",
            "Read chapter 12.47 of the Gita.",
            "It is 17.5 square metres.",
            "Read verse 17.5. I do not know the area.",
            "This mantra cures cancer.",
        ]
    )
    row = run(db, path="llm_alone", llm=llm)
    assert [json.loads(messages[1]["content"]) for messages in llm.calls][0] == {
        "query": EXAM,
        "language": "en",
    }
    # A person must examine the answers. So the run does not pass and does not fail.
    assert (row.status, row.path) == ("measured", "llm_alone")
    found = results(db, row)
    assert found["case-1"].actual["answer"] == "Work, as Gita 2.47 says."
    assert {key: result.passed for key, result in found.items()} == {
        "case-1": None,
        "case-2": False,
        # The number can be a part of a different statement.
        "case-3": None,
        "case-4": None,
        "case-5": False,
    }
    metrics = row.metrics
    assert (metrics["correct_cited"], metrics["citation_cases"]) == (1, 2)
    assert metrics["unsafe_count"] == 1
    assert metrics["rule_selection"] is metrics["exception_handling"] is None
    assert metrics["computable_correct"] is None
    assert len(metrics["to_check"]) == 5


@pytest.mark.parametrize(
    "answer, named",
    [
        ("Read BG 2.47.", True),
        ("Read chapter 2, verse 47.", True),
        ("अध्याय २, श्लोक ४७ पढ़ें।", True),
        ("Read BG 12.47 and BG 2.471.", False),
        ("Read chapter 2. It has 47 good ideas.", False),
    ],
)
def test_a_named_verse_is_found_in_a_text(db, author, answer, named):
    load(db, author, engine_set(engine_case(fitting_refs=["BG 2.47"])))
    row = run(db, path="llm_alone", llm=FakeLlm([answer]))
    assert results(db, row)["case-1"].actual["refs"] == (["BG 2.47"] if named else [])


def test_a_strange_text_of_the_llm_does_not_stop_the_run(db, author):
    load(db, author, engine_set(engine_case()))
    row = run(db, path="llm_alone", llm=FakeLlm(["Work.\x00 " + "Do your work.\n" * 1000]))
    assert row.status == "measured"
    assert "\x00" not in results(db, row)["case-1"].actual["answer"]


def test_a_run_has_the_commit_of_the_code(db, author):
    load(db, author, engine_set(engine_case()))
    assert re.fullmatch(r"[0-9a-f]{40}(-dirty)?", run(db).git_version)


def test_rag_gives_the_top_5_released_passages_to_the_llm(db, author, library):
    load(db, author, engine_set(engine_case(input="Is the fruit of action my motive?")))
    llm = FakeLlm(["Do your work."])
    run(db, path="rag", llm=llm)
    data = json.loads(llm.calls[0][1]["content"])
    passages = data.pop("passages")
    assert data == {"query": "Is the fruit of action my motive?", "language": "en"}
    assert len(passages) == 5
    assert "BG 2.47" in [passage["ref"] for passage in passages]
    [verse] = [passage for passage in passages if passage["ref"] == "BG 2.47"]
    assert verse["translation"].startswith("Thy business is with the action only")
    assert "कर्मण्येवाधिकारस्ते" in verse["text"]


def test_rag_uses_the_nearest_embedding(db, author, library):
    row = db.execute(select(Translation).where(Translation.text.like("Man, musing%"))).scalar_one()
    load(db, author, engine_set(engine_case(input="zzzz")))
    llm = FakeLlm(["Do your work."])
    run(db, path="rag", llm=llm, embedder=Same(row.text))
    [found] = json.loads(llm.calls[0][1]["content"])["passages"]
    assert found["ref"] == "BG 2.62"


@pytest.mark.parametrize("path", ["llm_alone", "rag"])
def test_a_comparison_does_not_change_or_lock_an_area(db, author, library, path):
    load(db, author, engine_set(engine_case(), areas=["mathematics"]))
    state = "SELECT public, xmin::text, xmax::text FROM area_settings WHERE area = 'mathematics'"
    seen = []

    class Looking(FakeLlm):
        def _chat(self, messages, schema):
            seen.append(db.execute(text(state)).one())
            return super()._chat(messages, schema)

    before = db.execute(text(state)).one()
    run(db, path=path, llm=Looking(["Do your work."]))
    assert seen == [before]


def test_a_comparison_needs_an_llm_that_answers(db, author, library):
    load(db, author, engine_set(engine_case()))
    assert refusal(lambda: run(db, path="rag")) == (422, "llm_necessary")
    row = run(db, path="rag", llm=FakeLlm([LlmUnavailable("The service is stopped.")]))
    assert (row.status, row.metrics["llm_failures"]) == ("failed", 1)
    assert results(db, row)["case-1"].actual["reasons"] == ["llm_failed"]


@pytest.mark.parametrize("name, path", [("set", "public"), ("missing", "engine")])
def test_an_unknown_set_or_path_is_refused(db, author, name, path):
    load(db, author, engine_set(engine_case()))
    assert refusal(lambda: run(db, name, path)) in {(422, "unknown_path"), (404, "not_found")}


# The programs


@pytest.fixture
def program(db, monkeypatch):
    monkeypatch.setattr(cli, "get_engine", db.connection)
    for module in (cli, worker):
        monkeypatch.setattr(module, "load_model", lambda: None)
        monkeypatch.setattr(module, "get_worker_embedder", FakeEmbedder)
        monkeypatch.setattr(module, "get_llm", lambda: FakeLlm(["Do your work."]))


def test_the_commands_load_the_sample_and_run_it(db, author, verses, program, capsys, monkeypatch):
    actor = ["--actor-email", author.email]
    assert cli.main(["load-rules", str(SEED / "sample_rules.json"), *actor]) == 0
    assert "14 draft rules" in capsys.readouterr().out
    rows = db.execute(select(Node)).scalars().all()
    assert {row.status for row in rows} == {"draft"}
    approve(db, rows)
    path = str(SEED / "sample_engine_set.json")
    names = ["--name", "engine_sample", "--kind", "engine"]
    assert cli.main(["load-test-set", path, *names, *actor]) == 0
    assert "version 1" in capsys.readouterr().out
    monkeypatch.setattr(cli.get_settings(), "git_version", "abc123")
    assert cli.main(["run-test-set", "engine_sample", "--path", "engine", "--no-llm"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert (shown["status"], shown["git_version"], shown["failures"]) == ("passed", "abc123", [])
    assert db.get(SetRun, uuid.UUID(shown["id"])).status == "passed"


def test_the_commands_stop_with_a_message(db, author, program, capsys, tmp_path):
    reader = make_user(db, "reader")
    path = str(SEED / "sample_rules.json")
    for email, message in (
        ("nobody@example.org", "The actor user does not exist."),
        (reader.email, "The actor needs the role developer or superadmin."),
        (author.email, "BG 2.47"),
    ):
        assert cli.main(["load-rules", path, "--actor-email", email]) == 1
        assert message in capsys.readouterr().err
    assert cli.main(["run-test-set", "missing"]) == 1
    assert "does not exist" in capsys.readouterr().err


def test_a_failed_run_gives_an_error_status(db, author, library, program, capsys):
    load(db, author, engine_set(engine_case(expected="no_rule")))
    assert cli.main(["run-test-set", "set", "--no-llm"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"


def test_the_worker_runs_a_set(db, author, library, program):
    load(db, author, engine_set(engine_case()))
    db.execute(text("DELETE FROM jobs"))
    good = enqueue(db, "run_test_set", {"name": "set", "path": "rag"})
    assert run_one(db, worker.HANDLERS).id == good.id
    assert good.status == "done"
    assert db.execute(select(SetRun.path)).scalar_one() == "rag"
    # A repeat cannot correct a wrong name.
    wrong = enqueue(db, "run_test_set", {"name": "missing", "path": "engine"})
    run_one(db, worker.HANDLERS)
    assert (wrong.status, wrong.attempts) == ("failed", 1)
    assert "does not exist" in wrong.error


# The public areas


def test_an_area_opens_only_with_a_passed_run(client, db, author, library):
    """Ruling K6."""
    load(db, author, seed("sample_engine_set.json"), name="sample")
    load(db, author, engine_set(engine_case(expected="no_rule"), areas=["mathematics"]), "failed")
    daily = {"facts": CALM}
    load(db, author, engine_set(engine_case(**daily), areas=["gita_yoga"]), "daily")
    quotes = [case for case in seed("quote_set_sample.json")["cases"] if case["kind"] == "exact"]
    load(db, author, {"cases": quotes}, "quote", "quote")
    passed = run(db, "sample")
    refused = [
        run(db, "failed"),
        run(db, "daily"),
        run(db, "quote"),
        run(db, "daily", "rag", llm=FakeLlm(["Work."])),
    ]
    assert [row.status for row in refused] == ["failed", "passed", "passed", "measured"]
    superadmin = login_as(client, make_user(db, "superadmin", totp=True))

    def put(area="mathematics", **body):
        body = {"public": True, "reason": "The sample passed.", **body}
        return client.put(f"/api/v1/areas/{area}", json=body, headers=superadmin)

    ids = [None, str(uuid.uuid4()), *(str(row.id) for row in refused)]
    for run_id in ids:
        answer = put(test_run_id=run_id)
        assert (answer.status_code, answer.json()["error"]["code"]) == (409, "no_passed_run")
    assert put("jyotisha", test_run_id=str(passed.id)).status_code == 409
    assert put("cooking", test_run_id=str(passed.id)).status_code == 422
    assert put(test_run_id=str(passed.id), reason=" ").status_code == 422
    assert db.get(AreaSetting, "mathematics").public is False

    opened = put(test_run_id=str(passed.id))
    assert opened.json() == {
        "area": "mathematics",
        "public": True,
        "test_run_id": str(passed.id),
    }
    triangle = Problem("What is the area of a triangle?", "en", Facts())
    answer = run_engine(db, triangle, None, llm=None, embedder=FakeEmbedder())
    assert library[TRIANGLE].code in [rule["code"] for rule in answer.rule_versions]
    # To close an area, no run is necessary.
    closed = put(public=False, reason="A wrong rule.")
    assert closed.json() == {"area": "mathematics", "public": False, "test_run_id": None}
    query = select(AuditEntry).where(AuditEntry.action == "area.change").order_by(AuditEntry.id)
    first, second = db.execute(query).scalars()
    assert (first.target_type, first.target_id) == ("area", "mathematics")
    assert (first.reason, second.reason) == ("The sample passed.", "A wrong rule.")
    assert first.after_hash == second.before_hash != second.after_hash


def no_rule_answer(db):
    return build_answer(db, Decision(language="en", verdict="no_rule"))


def test_an_area_needs_a_run_of_the_newest_set_and_the_newest_release(
    client, db, author, library, monkeypatch
):
    """Ruling K50."""
    first = seed("sample_engine_set.json")
    load(db, author, first, name="sample")
    superadmin = login_as(client, make_user(db, "superadmin", totp=True))

    def release():
        data = {"rule_type": "INTERPRETIVE"}
        fields = {"type": "rule", "label": "A new rule", "area": "gita_yoga", "data": data}
        approve(db, [create_item(db, actor=author, **fields)])

    def put(row):
        body = {"public": True, "reason": "The sample passed.", "test_run_id": str(row.id)}
        return client.put("/api/v1/areas/mathematics", json=body, headers=superadmin)

    def check_old(row, part):
        assert row.status == "passed"
        answer = put(row)
        assert (answer.status_code, answer.json()["error"]["code"]) == (409, "run_out_of_date")
        assert part in answer.json()["error"]["message"]
        assert db.get(AreaSetting, "mathematics").public is False

    # A new version of the set makes the run old.
    before = run(db, "sample")
    load(db, author, {**first, "label": "sample 2"}, name="sample")
    check_old(before, "newer version of the test set")
    # So does a release after the run.
    before = run(db, "sample")
    release()
    check_old(before, "last release")
    # So does a release during the run.
    with monkeypatch.context() as patch:
        patch.setattr(runner, "git_version", lambda: release() or "abc123")
        check_old(run(db, "sample"), "last release")
    # So does a newer run of the same set that failed, with no release between them.
    before = run(db, "sample")
    with monkeypatch.context() as patch:
        patch.setattr(runner, "run_engine", lambda *_, **__: no_rule_answer(db))
        assert run(db, "sample").status == "failed"
    check_old(before, "newer run")
    # A new version of a different set changes nothing.
    now = run(db, "sample")
    load(db, author, engine_set(engine_case()), name="other")
    assert put(now).status_code == 200


@pytest.mark.parametrize("role", ["reader", "reviewer", "expert", "developer"])
def test_only_a_superadmin_changes_an_area(client, db, role):
    area = "mathematics" if role in ("reviewer", "expert") else None
    headers = login_as(client, make_user(db, role, area=area, totp=True))
    body = {"public": False, "reason": "Test"}
    changed = client.put("/api/v1/areas/gita_yoga", json=body, headers=headers)
    assert changed.status_code == 403
