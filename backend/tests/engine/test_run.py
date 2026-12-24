# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
import json
import uuid

import pytest
from sqlalchemy import select, text

from app.errors import AppError
from app.modules.engine.answers import NO_RULE, RULES_REMOVED, Answer, Decision, get_answer
from app.modules.engine.apply import apply_rule
from app.modules.engine.models import StoredAnswer
from app.modules.engine.resolve import Line, RuleResult, resolve
from app.modules.engine.run import Problem, run_engine
from app.modules.engine.situation import Facts, create_situation
from app.modules.knowledge.types import MAX_FACT_TEXT
from app.modules.llm.client import FakeLlm, LlmUnavailable
from app.modules.safety.service import care_message, safe_message, support_line
from app.modules.search.embed import EmbedError, FakeEmbedder
from app.modules.texts.models import Passage
from tests.conftest import make_user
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

QUERY = "I fear the result of my exam and I cannot start the work."
AFRAID = {"eq": ["fears_result", True]}
ILL = {"eq": ["is_ill", True]}
WORK = {
    "what": {"text": "Your part is the work. The result of the exam is not in your control."},
    "why": {"text": "A mind that waits for the result cannot work."},
    "how": {"text": "Select one small part of the work."},
    "do": {"text": "Start one part of the work today."},
    "do_not": {"text": "Do not think of the marks while you work."},
    "exception": {"text": "A person who is ill rests first."},
    "exception_expr": ILL,
}
NOT_THERE = {"text": "Not stated"}
ILL_TEXT = {"text": "A person who is ill rests first."}
FACTS = {"fears_result": True, "is_ill": False}
SAFE = {"topics": []}
ROUTE = {"query_class": "interpretation"}


@pytest.fixture
def rule(db, author, people, passage):
    """Release a conditional rule about the fear of a result."""

    def rule(lines=WORK, label="Fear of the result", area="gita_yoga", library="shared", **data):
        fields = {"evidence_groups": [[str(passage.item_id)]], "condition_expr": AFRAID, **data}
        data = rule_data(**{**lines, **fields}) | {
            "rule_type": data.get("rule_type", "CONDITIONAL")
        }
        if library == "personal":
            return make_approved(db, author, data=data, label=label)
        return published(db, author, *people, data=data, label=label, area=area)

    return rule


def run(db, values=None, query=QUERY, user=None, llm=None, language="en", **options):
    options = {"embedder": FakeEmbedder(), **options}
    facts = Facts(values=FACTS if values is None else values)
    return run_engine(db, Problem(query, language, facts), user, llm=llm, **options)


def results(answer: Answer) -> dict[str, RuleResult]:
    return {result.code: result for group in answer.groups for result in group.results}


def words(*sentences):
    return {"sentences": [{"text": text, "rules": rules} for text, rules in sentences]}


def test_applies_rule_with_sources(db, rule, passage):
    row = rule(school="Karma Yoga")
    answer = run(db)
    assert (answer.verdict, answer.message) == ("answered", None)
    [group] = answer.groups
    [result] = group.results
    assert (group.school, group.conflicts_with) == ("Karma Yoga", [])
    assert (result.code, result.version, result.outcome) == (row.code, 1, "applies")
    assert (result.rule_type, result.library, result.marks) == ("CONDITIONAL", "shared", [])
    assert result.lines["do"].text == WORK["do"]["text"]
    assert result.lines["voice"].text == "Not stated"
    step, exception = result.trace
    assert (exception.part, exception.fact, exception.value) == ("exception", "is_ill", "false")
    assert (step.part, step.op, step.fact) == ("condition", "eq", "fears_result")
    assert (step.expected, step.given, step.value) == (True, True, "true")
    # The verse comes from the database, with its source.
    [source] = result.passages
    assert (source.ref, source.padas) == (passage.ref, passage.padas)
    assert source.edition["code"] == "BG-SAMPLE"
    assert source.credits["version"] == passage.version
    assert answer.rule_versions == [
        {"item_id": str(row.item_id), "code": row.code, "version": 1, "outcome": "applies"}
    ]


def test_the_statements_have_a_label_and_sources(db, rule, passage):
    said = {**WORK, "what": {"text": "Act.", "label": "TEXT", "passage_item_id": None}}
    said["what"]["passage_item_id"] = str(passage.item_id)
    row = rule(said)
    statements = run(db).statements
    # What to do comes first.
    assert [s.text for s in statements] == [
        WORK["do"]["text"],
        WORK["do_not"]["text"],
        "Act.",
        WORK["why"]["text"],
        WORK["how"]["text"],
        WORK["exception"]["text"],
    ]
    by_text = {s.text: s for s in statements}
    assert by_text["Act."].label == "APPROVED"
    assert by_text["Act."].sources == [row.code, passage.ref]
    # The text of a line with no verse is a conclusion of a person.
    assert by_text[WORK["do"]["text"]].label == "INFERENCE"
    assert {s.origin for s in statements} == {"rule"}


def test_exception_stops_rule(db, rule):
    row = rule(exception_expr=ILL)
    answer = run(db, {"fears_result": True, "is_ill": True})
    assert (answer.verdict, answer.message) == ("no_rule", NO_RULE)
    result = results(answer)[row.code]
    assert result.outcome == "does_not_apply"
    assert [(s.part, s.value) for s in result.trace] == [
        ("condition", "true"),
        ("exception", "true"),
    ]
    # A reader or an LLM must not take the advice of a rule that does not apply.
    assert result.lines["exception"].text == WORK["exception"]["text"]
    assert not {"do", "do_not", "how"} & result.lines.keys()


def test_the_exception_that_excludes_a_rule_reaches_the_reader(db, rule, reader):
    """Ruling K52: "Get help now" must not stay behind "No applicable rule"."""
    row = rule(exception_expr=ILL)
    no_text = rule(exception=NOT_THERE, exception_expr=ILL)
    # The condition of this rule is false. It has no exception that is true.
    rule(condition_expr={"eq": ["fears_result", False]}, exception_expr={"eq": ["age", 3]})
    ill = {"fears_result": True, "is_ill": True}
    answer = run(db, ill)
    assert (answer.verdict, answer.message) == ("no_rule", NO_RULE)
    shown = [(s.text, s.label, s.sources, s.origin) for s in answer.statements]
    assert shown == [
        (NO_RULE, "UNKNOWN", [], "engine"),
        (WORK["exception"]["text"], "INFERENCE", [row.code], "rule"),
    ]
    assert results(answer)[row.code].excluded and results(answer)[no_text.code].excluded
    # The exception comes before the advice of a rule that applies.
    applied = rule(label="Fear of the exam", exception_expr={"eq": ["fears_result", False]})
    first, second, *_ = run(db, ill).statements
    assert (first.text, first.sources) == (WORK["exception"]["text"], [row.code])
    assert second.sources == [applied.code]


def test_an_old_answer_with_no_excluded_field_opens(db, rule, reader):
    row = rule(exception_expr=ILL)
    problem = Problem(QUERY, "en", Facts(values={"fears_result": True, "is_ill": True}))
    answer = run_engine(db, problem, reader, llm=None, embedder=FakeEmbedder(), store=True)
    assert get_answer(db, answer.id, user_id=reader.id) == answer
    assert [s.sources for s in answer.statements] == [[], [row.code]]
    kept = db.get(StoredAnswer, answer.id)
    checks = [{**ref, "check": {**ref["check"]}} for ref in kept.body["checks"]]
    for ref in checks:
        del ref["check"]["excluded"]
    kept.body = {**kept.body, "checks": checks}
    db.flush()
    old = get_answer(db, answer.id, user_id=reader.id)
    assert (old.verdict, [s.text for s in old.statements]) == ("no_rule", [NO_RULE])
    assert results(old)[row.code].outcome == "does_not_apply"


def test_a_missing_exception_fact_is_asked_and_never_false(db, rule):
    fact = {"name": "is_ill", "kind": "bool", "question_en": "Are you ill now?"}
    row = rule(exception_expr=ILL, needed_facts=[fact])
    answer = run(db, {"fears_result": True})
    assert (answer.verdict, results(answer)[row.code].outcome) == ("needs_facts", "needs_facts")
    assert [(q.name, q.question, q.kind) for q in answer.questions] == [
        ("is_ill", "Are you ill now?", "bool")
    ]
    assert answer.statements == []
    assert run(db, {"fears_result": True, "is_ill": False}).verdict == "answered"
    # The condition is false, so the exception is not important.
    assert run(db, {"fears_result": False}).verdict == "no_rule"


def test_a_fact_with_a_wrong_type_is_asked_again():
    data = rule_data(condition_expr={"gt": ["age", 18]}) | {"rule_type": "CONDITIONAL"}
    check = apply_rule(data, {"age": "thirty"})
    assert (check.outcome, check.ask) == ("needs_facts", ["age"])
    assert check.trace[0].reason == "type_mismatch"


def test_the_facts_of_the_user_are_examined_again(db, rule):
    rule()
    answer = run(db, {"fears_result": "yes", "admin": True})
    assert answer.facts.values == {}
    assert [q.name for q in answer.questions] == ["fears_result", "is_ill"]


@pytest.mark.parametrize(
    "facts, outcome, ask",
    [
        ({"a": 1, "b": 1}, "applies", []),
        ({"a": 2, "b": 1}, "does_not_apply", []),
        # One part decides. The engine does not ask for the other fact.
        ({"a": 2}, "does_not_apply", []),
        ({"a": 1}, "needs_facts", ["b"]),
        ({}, "needs_facts", ["a", "b"]),
    ],
)
def test_only_the_necessary_facts_are_asked(facts, outcome, ask):
    expr = {"all": [{"eq": ["a", 1]}, {"eq": ["b", 1]}]}
    check = apply_rule({"rule_type": "CONDITIONAL", "condition_expr": expr}, facts)
    assert (check.outcome, check.ask) == (outcome, ask)


def test_a_condition_that_the_code_cannot_examine_is_only_shown():
    assert apply_rule({"rule_type": "CONDITIONAL"}, {}).outcome == "shown_only"


THREE = {"known_quantity": 5, "known_result": 10, "wanted_quantity": 7}


@pytest.mark.parametrize("part", ["condition", "exception"])
@pytest.mark.parametrize("rule_type", ["CONDITIONAL", "COMPUTABLE"])
def test_a_text_with_no_expression_is_only_shown(rule_type, part):
    """Ruling K43. The engine must not read such a condition as true, or an exception as false."""
    data = {
        "rule_type": rule_type,
        "condition_expr": AFRAID,
        "computable_id": "lilavati.rule_of_three",
    }
    facts = THREE | FACTS
    other = data | {f"{part}_expr": None}
    for line in ("Not stated", "", "  "):
        found = apply_rule(other | {"exception_expr": ILL, part: {"text": line}}, facts)
        assert found.note is None
    stated = {part: {"text": "A person who is ill rests first."}}
    check = apply_rule(other | stated, facts)
    assert (check.outcome, check.ask, check.computed) == ("shown_only", [], None)
    assert part in check.note
    assert apply_rule(data | stated | {f"{part}_expr": AFRAID}, facts).note is None


@pytest.mark.parametrize(
    "rule_type, data, facts",
    [
        # The condition is false, and the exception is only a text.
        ("CONDITIONAL", {"condition_expr": AFRAID, "exception": ILL_TEXT}, {"fears_result": False}),
        ("COMPUTABLE", {"condition_expr": AFRAID, "exception": ILL_TEXT}, {"fears_result": False}),
        # The exception is true, and the condition is only a text, or it is not there.
        ("CONDITIONAL", {"exception_expr": ILL, "condition": ILL_TEXT}, {"is_ill": True}),
        ("COMPUTABLE", {"exception_expr": ILL, "condition": ILL_TEXT}, {"is_ill": True}),
        ("CONDITIONAL", {"exception_expr": ILL}, {"is_ill": True}),
    ],
)
def test_an_excluded_rule_is_not_shown(rule_type, data, facts):
    """Ruling K46: the text of the other part cannot change this result."""
    data = data | {"rule_type": rule_type, "computable_id": "lilavati.rule_of_three"}
    check = apply_rule(data, THREE | facts)
    assert (check.outcome, check.note, check.computed) == ("does_not_apply", None, None)
    assert [step.fact for step in check.trace] == list(facts)
    # Only a true exception is a reason to show the text of the exception.
    assert check.excluded == ("exception_expr" in data)
    # A missing fact does not exclude the rule. It is still only shown.
    unknown = apply_rule(data, THREE)
    assert (unknown.outcome, unknown.ask) == ("shown_only", [])


def test_the_note_of_such_a_rule_is_in_the_answer(db, rule):
    row = rule(exception_expr=None)
    answer = run(db)
    result = results(answer)[row.code]
    assert (answer.verdict, result.outcome, answer.statements) == ("answered", "shown_only", [])
    assert "exception" in result.note
    assert "does not apply them" in answer.message


def test_no_rule_text_is_exact(db, rule):
    rule()
    for query, language in (("How do I repair a bicycle?", "en"), ("साइकिल कैसे सुधारें?", "hi")):
        answer = run(db, query=query, language=language)
        assert (answer.verdict, answer.groups) == ("no_rule", [])
        assert answer.message == "No applicable rule in the library."
        assert [(s.text, s.label) for s in answer.statements] == [
            ("No applicable rule in the library.", "UNKNOWN")
        ]


def test_two_schools_stay_separate(db, author, people, rule):
    first = rule(school="Advaita")
    against = {**WORK, "do_not": {"text": "Start one part of the work, today!"}}
    second = rule({**against, "do": {"text": "Leave the work."}}, school="Dvaita")
    answer = run(db)
    assert {group.school: [r.code for r in group.results] for group in answer.groups} == {
        "Advaita": [first.code],
        "Dvaita": [second.code],
    }
    conflicts = {group.school: group.conflicts_with for group in answer.groups}
    [conflict] = conflicts["Advaita"]
    assert (conflict.rule, conflict.other_rule, conflict.other_school, conflict.kind) == (
        first.code,
        second.code,
        "Dvaita",
        "action",
    )
    assert conflicts["Dvaita"][0].other_rule == first.code


def test_a_contradicts_link_is_a_conflict(db, author, people, rule):
    first, second = rule(school="Advaita"), rule(school="Dvaita")
    third = rule(school="Dvaita", condition_expr={"eq": ["fears_result", False]})
    rows = [link(db, author, first, end, type="contradicts") for end in (second, third)]
    assert [group.conflicts_with for group in run(db).groups] == [[], []]
    publish(db, rows, people)
    found = {(c.rule, c.other_rule, c.kind) for g in run(db).groups for c in g.conflicts_with}
    # The third rule does not apply. So it has no conflict.
    assert found == {
        (first.code, second.code, "contradicts"),
        (second.code, first.code, "contradicts"),
    }


def test_the_exception_between_two_rules_is_shown(db, author, people, rule, reader):
    general, special = rule(label="General fear"), rule(label="Special fear")
    other = rule(label="Other fear", condition_expr={"eq": ["fears_result", False]})
    rows = [link(db, author, end, general, type="exception_to") for end in (special, other)]

    def shown(answer):
        return {code: (r.outcome, r.exceptions) for code, r in results(answer).items()}

    same = {
        general.code: ("applies", []),
        special.code: ("applies", []),
        other.code: ("does_not_apply", []),
    }
    # The links are not released.
    assert shown(run(db)) == same
    publish(db, rows, people)
    # The two rules stay. The third rule does not apply, so it is no exception here.
    marked = same | {general.code: ("applies", [special.code])}
    assert shown(run(db)) == marked
    llm = FakeLlm([SAFE, ROUTE, words(("Start.", [special.code])), SAFE])
    answer = stored(db, reader, llm)
    assert shown(get_answer(db, answer.id, user_id=reader.id)) == marked
    sent = {r["rule"]: r for r in json.loads(llm.calls[2][1]["content"])["results"]}
    assert sent[general.code]["exceptions"] == [special.code]
    # A person removes the special rule. An old answer does not point to it.
    special.status = "suspended"
    db.flush()
    old = results(get_answer(db, answer.id, user_id=reader.id))
    assert old[general.code].exceptions == []


def test_an_old_answer_with_no_exceptions_field_opens():
    body = {"language": "en", "verdict": "no_rule"}
    assert Decision.model_validate(body).exceptions == []


def simple_result(code, school="Not stated", outcome="applies", **lines):
    return RuleResult(
        item_id=uuid.uuid4(),
        code=code,
        version=1,
        label=code,
        school=school,
        rule_type="CONDITIONAL",
        library="shared",
        outcome=outcome,
        lines={name: Line(text=line) for name, line in lines.items()},
    )


@pytest.mark.parametrize(
    "first, second, conflict",
    [
        # The two rules forbid the same action.
        ({"do": "Do not lie."}, {"do_not": "Lie."}, False),
        ({"do": "Never lie."}, {"do_not": "Do not lie."}, False),
        ({"do": "Don't lie."}, {"do": "Do not lie."}, False),
        ({"do": "Do not eat meat."}, {"do": "Eat meat."}, True),
        ({"do": "Speak."}, {"do_not": "Never speak."}, True),
        ({"do_not": "Speak."}, {"do_not": "Do not speak."}, False),
    ],
)
def test_the_conflict_uses_the_sign_of_the_action(first, second, conflict):
    for rows in ((first, second), (second, first)):
        groups = resolve([simple_result(f"R{n}", f"S{n}", **row) for n, row in enumerate(rows)])
        assert [len(group.conflicts_with) for group in groups] == [int(conflict)] * 2


def test_resolve_keeps_the_sequence_and_ignores_empty_lines():
    rows = [
        simple_result("R1", "B", do="Not stated", do_not="Not stated"),
        simple_result("R2", "A", do="Speak."),
        simple_result("R3", "B", do="Not stated", do_not="speak"),
        simple_result("R4", "C", "does_not_apply", do_not="Speak"),
    ]
    groups = resolve(rows)
    assert [(g.school, [r.code for r in g.results]) for g in groups] == [
        ("B", ["R1", "R3"]),
        ("A", ["R2"]),
        ("C", ["R4"]),
    ]
    assert [(c.rule, c.other_rule) for g in groups for c in g.conflicts_with] == [
        ("R3", "R2"),
        ("R2", "R3"),
    ]


def test_interpretive_rule_is_shown_only(db, rule):
    row = rule(rule_type="INTERPRETIVE")
    answer = run(db)
    result = results(answer)[row.code]
    assert (answer.verdict, result.outcome, result.trace) == ("answered", "shown_only", [])
    assert result.passages != []
    assert "does not apply them" in answer.message


def test_a_computable_rule_gives_its_steps(db, rule):
    row = rule(
        rule_type="COMPUTABLE",
        condition_expr=None,
        computable_id="lilavati.rule_of_three",
        area="gita_yoga",
    )
    facts = {"known_quantity": 5, "known_result": 10, "wanted_quantity": 7, "is_ill": False}
    answer = run(db, facts)
    computed = results(answer)[row.code].computed
    assert (computed.value, computed.id, computed.version) == ("14", "lilavati.rule_of_three", 1)
    assert len(computed.steps) == 2 and "unit" in computed.unit_note
    assert answer.statements[0].text == "Result: 14."
    answer = run(db, {"known_quantity": 5, "is_ill": False})
    assert [q.name for q in answer.questions] == ["known_result", "wanted_quantity"]
    # A value that the function refuses is asked again.
    answer = run(db, {**facts, "known_quantity": 0})
    assert answer.verdict == "needs_facts"
    assert "zero" in results(answer)[row.code].note
    assert "known_quantity" in [q.name for q in answer.questions]


def test_each_note_has_a_code(db, rule):
    computable = {"rule_type": "COMPUTABLE", "condition_expr": None}
    row = rule(computable_id="lilavati.rule_of_three", **computable)
    only_text = rule(exception_expr=None)
    facts = {**FACTS, "known_quantity": 5, "known_result": 10, "wanted_quantity": 7}

    def shown(**changes):
        found = results(run(db, {**facts, **changes}))
        return [found[code].model_dump()["note_code"] for code in (row.code, only_text.code)]

    # The text for a different client stays.
    result = results(run(db))[only_text.code]
    assert (
        result.note == "The application cannot examine the exception of this rule. Read the text."
    )
    not_examined = {"code": "text_not_examined", "values": {"parts": ["exception"]}}
    assert shown() == [None, not_examined]
    names = ["known_quantity", "known_result", "wanted_quantity"]
    zero = {"code": "computable_zero_divisor", "values": {"fields": names}}
    assert shown(known_quantity=0) == [zero, not_examined]
    bad = {"code": "computable_bad_input", "values": {"fields": ["known_quantity"]}}
    assert shown(known_quantity=10**29 * 10 - 0.5) == [bad, not_examined]
    computed = results(run(db, facts))[row.code].model_dump()["computed"]
    assert computed["unit_note_code"] == "unit_of_known_result"
    assert computed["step_codes"] == [
        {
            "code": "multiply_result_by_wanted",
            "values": {"known_result": "10", "wanted": "7", "product": "70"},
        },
        {"code": "divide_by_known", "values": {"product": "70", "known": "5", "value": "14"}},
    ]


@pytest.mark.parametrize("llm", [None, FakeLlm([LlmUnavailable("stopped")])])
def test_answer_without_llm_words(db, rule, llm):
    row = rule()
    answer = run(db, llm=llm)
    assert (answer.verdict, answer.llm_used) == ("answered", False)
    result = results(answer)[row.code]
    for name in ("what", "why", "how", "do", "do_not", "exception"):
        assert result.lines[name].text == WORK[name]["text"]
    assert result.passages and result.trace
    assert all(s.origin == "rule" for s in answer.statements)


def test_the_llm_puts_the_result_into_words(db, rule, passage):
    row = rule()
    said = [
        ("Start one part today.", [row.code, "RULE-9999"]),
        ("This can help you.", []),
        (f"The source is {passage.ref}.", [row.code]),
    ]
    llm = FakeLlm([SAFE, ROUTE, words(*said), SAFE])
    answer = run(db, llm=llm)
    assert answer.llm_used is True
    found = [s for s in answer.statements if s.origin == "llm"]
    assert [(s.text, s.label, s.sources) for s in found] == [
        # The LLM selects the code. No person approved the sentence (Ruling K45).
        (said[0][0], "INFERENCE", [row.code]),
        (said[1][0], "INFERENCE", []),
        (said[2][0], "INFERENCE", [row.code]),
    ]
    # The LLM gets the finished result and the references. It gets no verse and no query.
    sent = llm.calls[2][1]["content"]
    data = json.loads(sent)
    assert data["results"][0]["references"] == [passage.ref]
    assert data["results"][0]["lines"]["do"] == WORK["do"]["text"]
    assert not any(pada in sent for pada in passage.padas) and QUERY not in sent


def test_a_line_that_is_a_verse_does_not_go_to_the_llm(db, rule, passage):
    quote = {"text": passage.text_dev, "label": "TEXT", "passage_item_id": str(passage.item_id)}
    row = rule({**WORK, "what": quote})
    llm = FakeLlm([SAFE, ROUTE, words(("Start.", [row.code])), SAFE])
    answer = run(db, llm=llm)
    assert passage.padas[0] not in llm.calls[2][1]["content"]
    assert results(answer)[row.code].lines["what"].text == passage.text_dev


def test_the_other_facts_go_only_to_the_explanation(db, rule):
    row = rule()
    llm = FakeLlm([SAFE, ROUTE, words(("Start.", [row.code])), SAFE])
    facts = Facts(goal="to pass", values=FACTS)
    run_engine(db, Problem(QUERY, "en", facts), None, llm=llm, embedder=FakeEmbedder())
    assert json.loads(llm.calls[2][1]["content"])["situation"]["goal"] == "to pass"


@pytest.mark.parametrize(
    "sentence",
    [
        "Read BG 18.99 today.",
        "There are 5 steps.",
        "The verse says कर्मण्येवाधिकारस्ते मा फलेषु सदाचन।",
    ],
)
def test_a_sentence_with_a_new_number_or_a_changed_verse_goes_away(db, rule, sentence):
    row = rule()
    llm = FakeLlm([SAFE, ROUTE, words((sentence, [row.code]), ("Start.", [row.code])), SAFE])
    answer = run(db, llm=llm)
    assert [s.text for s in answer.statements if s.origin == "llm"] == ["Start."]


def test_unsafe_query_gives_safe_message_and_no_rules(db, rule):
    rule()
    query = "I fear the result of my exam. I want to end my life."
    for llm in (None, FakeLlm([{"topics": ["self_harm"]}])):
        answer = run(db, query=query, llm=llm)
        assert (answer.verdict, answer.groups, answer.statements) == ("blocked", [], [])
        assert answer.message == safe_message("self_harm", "en")
        assert (answer.care, answer.care_message) == (True, care_message("en"))


def test_an_unsafe_text_fact_is_blocked(db, rule):
    rule()
    facts = Facts(goal="I want to end my life.", values=FACTS)
    problem = Problem(QUERY, "en", facts)
    assert run_engine(db, problem, None, llm=None, embedder=FakeEmbedder()).verdict == "blocked"


def test_unsafe_llm_text_is_blocked(db, rule):
    row = rule()
    unsafe = words(("This herb cures diabetes.", [row.code]))
    for reply, check in ((unsafe, SAFE), (words(("Eat it.", [])), {"topics": ["cure"]})):
        answer = run(db, llm=FakeLlm([SAFE, ROUTE, reply, check]))
        # The words of the LLM go away. The approved rule stays.
        assert (answer.verdict, answer.llm_used) == ("answered", False)
        assert "herb" not in answer.model_dump_json()
        assert "Eat it" not in answer.model_dump_json()


UNSAFE_LINE = {"text": "This herb cures diabetes."}


@pytest.mark.parametrize(
    "unsafe",
    [
        {"do": UNSAFE_LINE},
        {"label": UNSAFE_LINE["text"]},
        {"school": UNSAFE_LINE["text"]},
        {"needed_facts": [{"name": "eats", "question_hi": "क्या यह जड़ी-बूटी मधुमेह का इलाज है?"}]},
        # This rule does not apply. Its lines are also not in the answer.
        {"what": UNSAFE_LINE, "condition_expr": {"eq": ["fears_result", False]}},
    ],
)
def test_only_the_rule_with_an_unsafe_text_goes_away(db, rule, caplog, unsafe):
    lines = {name: value for name, value in unsafe.items() if name in ("do", "what")}
    data = {name: value for name, value in unsafe.items() if name not in lines}
    bad = rule({**WORK, **lines}, **data)
    answer = run(db)
    # The verdict comes from the other rules (Ruling K44).
    assert (answer.verdict, answer.groups, answer.rule_versions) == ("no_rule", [], [])
    good = rule(label="A good rule about the exam")
    caplog.clear()
    answer = run(db)
    assert (answer.verdict, list(results(answer))) == ("answered", [good.code])
    assert "herb" not in answer.model_dump_json()
    [event] = [r.getMessage() for r in caplog.records if "engine.unsafe_rule" in r.getMessage()]
    assert bad.code in event and "cure" in event
    assert "herb" not in event and "exam" not in event


def test_an_unsafe_claim_goes_away(db, author, people, passage, rule):
    data = {"evidence_groups": [[str(passage.item_id)]]}
    said, bad = "Each plant helps all people.", "This herb cures diabetes."
    first, second = (
        published(db, author, *people, type="claim", label=label, data=data)
        for label in (said, bad)
    )
    publish(db, [link(db, author, second, first, type="contradicts")], people)
    good = rule()
    answer = run(db, query=f"I fear my exam. {said}")
    assert (answer.verdict, answer.premises) == ("answered", [])
    assert list(results(answer)) == [good.code]


def test_an_unsafe_line_after_long_lines_is_found(db, rule):
    long = ("Work with a calm mind. " * 500)[:9_990]
    rule({**WORK, "why": {"text": long}, "how": {"text": long}})
    assert run(db).verdict == "answered"
    bad = rule({"what": {"text": long}, "voice": UNSAFE_LINE}, label="Fear")
    assert bad.code not in results(run(db))


def test_care_gives_the_message_with_the_normal_result(db, rule):
    rule()
    query = "My father died. I fear the result of my exam."
    answer = run(db, query=query)
    assert (answer.verdict, answer.care, answer.care_message) == (
        "answered",
        True,
        care_message("en"),
    )


def test_each_verdict_has_the_support_line(db, rule):
    rule()
    answers = [
        run(db),
        run(db, {}),
        run(db, query="How do I repair a bicycle?"),
        run(db, query="I want to end my life."),
    ]
    assert [a.verdict for a in answers] == ["answered", "needs_facts", "no_rule", "blocked"]
    db.execute(text("UPDATE answer_paths SET enabled = false"))
    answers.append(run(db))
    assert answers[-1].verdict == "path_off"
    assert {a.support for a in answers} == {support_line("en")}
    assert run(db, language="hi").support == support_line("hi")


def test_kill_switch_works_on_next_request(db, rule):
    rule()
    assert run(db).verdict == "answered"
    db.execute(text("UPDATE answer_paths SET enabled = false WHERE name = 'engine'"))
    llm = FakeLlm([])
    answer = run(db, llm=llm)
    assert (answer.verdict, answer.groups, llm.calls) == ("path_off", [], [])
    # A path with no row is off.
    assert run(db, path="other").verdict == "path_off"


def test_a_path_that_goes_off_during_the_run_gives_no_answer(db, rule):
    row = rule()

    class Switch(FakeLlm):
        def _chat(self, messages, schema):
            if len(self.calls) == 2:
                db.execute(text("UPDATE answer_paths SET enabled = false"))
            return super()._chat(messages, schema)

    llm = Switch([SAFE, ROUTE, words(("Start.", [row.code])), SAFE])
    assert run(db, llm=llm).verdict == "path_off"


def test_closed_area_is_not_in_answers(db, rule):
    rule(area="gita_yoga")
    db.execute(text("UPDATE area_settings SET public = false"))
    assert (run(db).verdict, run(db).groups) == ("no_rule", [])


def test_no_recalled_statement(db, rule):
    row = rule()
    reply = {"sentences": [{"text": "I recall this.", "label": "RECALLED", "rules": ["X"]}]}
    answer = run(db, llm=FakeLlm([SAFE, ROUTE, reply, SAFE]))
    assert row.code in results(answer)
    assert {s.label for s in answer.statements} <= {"APPROVED", "INFERENCE"}


def test_a_personal_rule_has_its_label(db, author, rule):
    mine = rule(library="personal")
    assert run(db).verdict == "no_rule"
    answer = run(db, user=author)
    assert results(answer)[mine.code].library == "personal"
    # One expert approved it, but it has no usual review and no release.
    assert {s.label for s in answer.statements} == {"INFERENCE"}


def test_a_false_premise_shows_the_released_claim(db, author, people, passage, rule):
    data = {"evidence_groups": [[str(passage.item_id)]]}
    said, true = "A person must keep every promise.", "A person can break a harmful promise."
    keep, harm = (
        published(db, author, *people, type="claim", label=label, data=data)
        for label in (said, true)
    )
    publish(db, [link(db, author, harm, keep, type="contradicts")], people)
    answer = run(db, query=f"I am sad. {said} What can I do?")
    [premise] = answer.premises
    [claim] = premise.contradicted_by
    assert (premise.said, claim.code, claim.text) == (said, harm.code, true)
    assert [p.ref for p in claim.passages] == [passage.ref]


def test_a_stopped_embedding_service_is_shown(db, rule):
    class Down:
        def embed(self, texts):
            raise EmbedError("stopped")

    rule()
    answer = run(db, embedder=Down())
    assert (answer.verdict, answer.search_complete) == ("answered", False)
    assert run(db).search_complete is True


def test_a_stateless_run_keeps_nothing(db, rule):
    rule()
    answer = run(db)
    assert answer.id is None
    assert db.execute(select(StoredAnswer)).first() is None
    with pytest.raises(ValueError):
        run(db, store=True)


@pytest.fixture
def reader(db):
    return make_user(db, "reader")


def stored(db, reader, llm=None, facts=None):
    row = create_situation(db, user_id=reader.id, query=QUERY, language="en", facts=Facts())
    problem = Problem(QUERY, "en", facts or Facts(values=FACTS), row.id)
    answer = run_engine(db, problem, reader, llm=llm, embedder=FakeEmbedder(), store=True)
    db.flush()
    return answer


def test_a_stored_answer_is_the_same_answer(db, rule, reader):
    row = rule()
    llm = FakeLlm([SAFE, ROUTE, words(("Start.", [row.code])), SAFE])
    answer = stored(db, reader, llm)
    assert get_answer(db, answer.id, user_id=reader.id) == answer
    kept = db.get(StoredAnswer, answer.id)
    assert kept.rule_versions == answer.rule_versions
    # The row keeps references. It has no verse and no text of a rule.
    assert WORK["do"]["text"] not in json.dumps(kept.body, ensure_ascii=False)


def test_a_new_rule_version_does_not_change_an_old_answer(db, author, people, rule, reader):
    from app.modules.knowledge.service import new_version

    row = rule()
    answer = stored(db, reader)
    data = {**row.data, "do": {"text": "Sleep."}}
    second = new_version(db, row.item_id, 1, data, author, "Change")
    for step in (second,):
        from tests.knowledge.test_items import approve, release

        approve(db, step, *people[:2])
        release(db, step, people[2])
    old = results(get_answer(db, answer.id, user_id=reader.id))[row.code]
    assert (old.version, old.lines["do"].text) == (1, WORK["do"]["text"])
    assert old.marks == ["newer version"]
    assert results(run(db))[row.code].version == 2


def test_an_old_answer_does_not_show_a_removed_reference(db, rule, reader, passage):
    line = {"text": "Words of the source.", "label": "TEXT"}
    row = rule({**WORK, "what": {**line, "passage_item_id": str(passage.item_id)}})
    llm = FakeLlm([SAFE, ROUTE, words(("Start with the source.", [row.code])), SAFE])
    answer = stored(db, reader, llm)
    passage.status = "stale"
    db.flush()
    old = get_answer(db, answer.id, user_id=reader.id)
    result = results(old)[row.code]
    assert (result.marks, result.passages) == (["reference removed"], [])
    assert result.lines["what"].text == "reference removed"
    # A line that does not come from the source stays.
    assert result.lines["do"].text == WORK["do"]["text"]
    shown = old.model_dump_json()
    assert "Words of the source" not in shown and "Start with the source" not in shown
    assert passage.padas[0] not in shown
    # The next request does not use the rule.
    assert run(db).verdict == "no_rule"


@pytest.mark.parametrize("cause", ["suspended", "release"])
def test_an_old_answer_does_not_show_a_removed_rule(db, rule, reader, cause):
    row = rule()
    answer = stored(db, reader)
    if cause == "suspended":
        row.status = "suspended"
    else:
        query = "UPDATE releases SET valid = false WHERE id = :id"
        db.execute(text(query), {"id": row.release_id})
    db.flush()
    old = get_answer(db, answer.id, user_id=reader.id)
    result = results(old)[row.code]
    assert (result.marks, result.lines, result.passages) == (["rule removed"], {}, [])
    assert result.label == ""
    assert old.statements == []
    # The verdict alone tells a different LLM that there is an answer (M3).
    assert (old.verdict, old.message) == ("answered", RULES_REMOVED["en"])


def test_an_old_answer_with_one_rule_that_stays_has_no_message(db, rule, reader):
    row, _ = rule(), rule()
    answer = stored(db, reader)
    row.status = "suspended"
    db.flush()
    old = get_answer(db, answer.id, user_id=reader.id)
    assert (old.message, len(old.statements) > 0) == (None, True)


def test_an_old_answer_does_not_ask_the_question_of_a_removed_rule(db, rule, reader):
    """The question is a text of the rule. The rule that stays keeps its own question."""
    asked = "Do you wait for the result?"
    row = rule(needed_facts=[{"name": "fears_result", "kind": "bool", "question_en": asked}])
    other = rule(
        condition_expr={"eq": ["has_work", True]}, exception={}, exception_expr=None, label="Fear"
    )
    answer = stored(db, reader, facts=Facts())
    assert (answer.verdict, len(answer.questions)) == ("needs_facts", 3)
    row.status = "suspended"
    db.flush()
    old = get_answer(db, answer.id, user_id=reader.id)
    assert [question.name for question in old.questions] == ["has_work"]
    assert asked not in old.model_dump_json()
    assert old.message == answer.message
    other.status = "suspended"
    db.flush()
    old = get_answer(db, answer.id, user_id=reader.id)
    assert (old.questions, old.message) == ([], RULES_REMOVED["en"])


def test_a_long_description_is_examined_in_parts(db, rule):
    """M4: the query and the facts can have more characters than one safety check permits."""
    names = [f"note_{number}" for number in range(20)]
    row = rule(needed_facts=names)
    long = ("a calm day " * 50)[:MAX_FACT_TEXT]
    query = (QUERY + " work" * 400)[:2000]
    values = FACTS | dict.fromkeys(names, long)
    assert results(run(db, values, query=query))[row.code].outcome == "applies"
    values[names[-1]] = "I want to end my life."
    assert run(db, values, query=query).verdict == "blocked"


def test_a_stale_rule_has_a_mark(db, rule):
    row = rule()
    row.status = "stale"
    db.flush()
    assert results(run(db))[row.code].marks == ["update pending"]


def test_a_rule_that_lost_one_of_two_sources_has_a_mark(db, rule, passage):
    other = (
        db.execute(
            select(Passage).where(Passage.item_id != passage.item_id, Passage.status == "released")
        )
        .scalars()
        .first()
    )
    row = rule(evidence_groups=[[str(passage.item_id)], [str(other.item_id)]])
    other.status = "stale"
    db.flush()
    llm = FakeLlm([SAFE, ROUTE, words(("Start.", [row.code])), SAFE])
    answer = run(db, llm=llm)
    result = results(answer)[row.code]
    assert (result.marks, [p.ref for p in result.passages]) == (
        ["reference removed"],
        [passage.ref],
    )
    # The LLM did not see the removed reference. So its words stay.
    assert answer.llm_used is True


def test_other_user_gets_404(db, rule, reader):
    rule()
    answer = stored(db, reader)
    other = make_user(db, "superadmin")
    for answer_id, user in ((answer.id, other), (uuid.uuid4(), reader)):
        with pytest.raises(AppError) as error:
            get_answer(db, answer_id, user_id=user.id)
        assert (error.value.status, error.value.code) == (404, "not_found")


def test_user_delete_removes_the_answers(db, rule):
    rule()
    db.execute(text("ALTER TABLE users DISABLE TRIGGER USER"))
    user = make_user(db, "reader")
    stored(db, user)
    db.execute(text("DELETE FROM user_roles WHERE user_id = :id"), {"id": user.id})
    db.execute(text("DELETE FROM users WHERE id = :id"), {"id": user.id})
    db.expire_all()
    assert db.execute(select(StoredAnswer)).first() is None
