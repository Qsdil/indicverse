# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""The rules that come into an answer through a released link, and not through the search."""

import json

import pytest
from sqlalchemy import event, select, text

from app.modules.engine.answers import NO_RULE, Decision, build_answer, get_answer
from app.modules.engine.run import ask
from app.modules.engine.situation import Facts
from app.modules.knowledge.models import Node
from app.modules.knowledge.service import new_version
from app.modules.llm.client import FakeLlm
from app.modules.search.embed import FakeEmbedder
from app.modules.testing.samples import REASON
from app.modules.texts.models import Passage
from tests.conftest import make_user
from tests.engine.test_run import (  # pytest fixtures
    FACTS,
    NOT_THERE,
    QUERY,
    ROUTE,
    SAFE,
    WORK,
    reader,
    results,
    rule,
    run,
    stored,
    words,
)
from tests.knowledge.test_items import (  # pytest fixtures
    approve,
    author,
    expert,
    make,
    passage,
    published,
    release,
    releaser,
    reviewer,
    rule_data,
)
from tests.knowledge.test_links import link, people, publish

# The search for QUERY does not find these words.
APART = {
    "what": {"text": "Drink water in summer."},
    "why": NOT_THERE,
    "how": NOT_THERE,
    "do": {"text": "Drink a glass of water."},
    "do_not": NOT_THERE,
    "exception": NOT_THERE,
    "exception_expr": None,
}


@pytest.fixture
def apart(db, rule, passage):
    """Release a rule that the search does not find. Its verse has no word of QUERY."""
    verse = db.execute(select(Passage.item_id).where(Passage.ref == "BG 4.7")).scalar_one()

    def apart(label="Summer", **fields):
        return rule(APART, label=label, evidence_groups=[[str(verse)]], **fields)

    return apart


@pytest.fixture
def connect(db, author, people):
    """Release a link from each first rule to its second rule."""

    def connect(*pairs, type="exception_to"):
        rows = [link(db, author, first, second, type=type) for first, second in pairs]
        publish(db, rows, people)
        return rows

    return connect


def loaded(answer):
    """Give the link and the rule through which each rule came."""
    return {
        code: (r.loaded_by.link, r.loaded_by.rule) if r.loaded_by else None
        for code, r in results(answer).items()
    }


def test_an_exception_that_the_search_missed_is_in_the_answer(db, rule, apart, connect, reader):
    general, special = rule(), apart()
    # This rule has no link, so it stays out.
    apart()
    assert loaded(run(db)) == {general.code: None}
    connect((special, general))
    answer = run(db)
    assert loaded(answer) == {general.code: None, special.code: ("exception_to", general.code)}
    found = results(answer)
    assert found[special.code].outcome == "applies"
    assert [step.fact for step in found[special.code].trace] == ["fears_result"]
    assert found[general.code].exceptions == [special.code]
    assert special.code in {code for s in answer.statements for code in s.sources}
    old = stored(db, reader)
    assert get_answer(db, old.id, user_id=reader.id) == old
    assert loaded(old) == loaded(answer)


def test_an_exception_of_an_exception(db, rule, apart, connect):
    general = rule()
    first, second, third, fourth = (apart(f"Summer {number}") for number in range(4))
    connect((first, general), (second, first), (third, second), (fourth, third))
    # The walk has at most 3 steps.
    assert loaded(run(db)) == {
        general.code: None,
        first.code: ("exception_to", general.code),
        second.code: ("exception_to", first.code),
        third.code: ("exception_to", second.code),
    }


def test_a_cycle_of_exceptions_ends(db, rule, apart, connect):
    general, first, second = rule(), apart(), apart()
    connect((first, general), (second, first), (general, second))
    assert loaded(run(db)) == {
        general.code: None,
        first.code: ("exception_to", general.code),
        second.code: ("exception_to", first.code),
    }


def chain(rule, apart, connect, length):
    """Release a rule that the search finds, and a chain of exceptions behind it."""
    rows = [rule(), *(apart(f"Summer {number}") for number in range(length))]
    connect(*zip(rows[1:], rows[:-1], strict=True))
    return rows


@pytest.mark.parametrize(("length", "complete"), [(3, True), (4, False)])
def test_the_answer_tells_that_the_limit_dropped_an_exception(
    db, rule, apart, connect, reader, caplog, length, complete
):
    """Ruling K86: the last loaded exception must not look like a rule with no exception."""
    rows = chain(rule, apart, connect, length)
    answer = run(db)
    assert set(results(answer)) == {row.code for row in rows[:4]}
    assert answer.exceptions_complete is complete
    note = answer.exceptions_note_code
    assert (note and note.code) == (None if complete else "exceptions_not_complete")
    assert (answer.exceptions_note is None) is complete
    assert ("engine.exceptions_dropped" in caplog.text) is not complete
    old = stored(db, reader)
    assert old.exceptions_complete is complete
    assert get_answer(db, old.id, user_id=reader.id) == old


def test_the_note_of_a_dropped_exception_has_the_language_of_the_answer(db, rule, apart, connect):
    chain(rule, apart, connect, 4)
    notes = [run(db, language=language).exceptions_note for language in ("en", "hi")]
    assert notes[0].isascii() and not notes[1].isascii()


def test_a_cycle_of_exceptions_drops_nothing(db, rule, apart, connect):
    rows = chain(rule, apart, connect, 3)
    connect((rows[0], rows[3]))
    answer = run(db)
    assert (len(results(answer)), answer.exceptions_complete) == (4, True)


@pytest.mark.parametrize("cause", ["suspended", "unsafe"])
def test_an_exception_that_no_answer_shows_is_not_a_dropped_one(db, rule, apart, connect, cause):
    last = chain(rule, apart, connect, 4)[-1]
    if cause == "suspended":
        last.status = "suspended"
    else:
        last.data = {**last.data, "do": {"text": "This herb cures diabetes."}}
    db.flush()
    assert run(db).exceptions_complete is True


def test_a_loaded_exception_can_change_the_verdict(db, rule, apart, connect):
    """The text "No applicable rule in the library." is false if a released rule applies."""
    general = rule(condition_expr={"eq": ["fears_result", False]})
    assert (run(db).verdict, run(db).message) == ("no_rule", NO_RULE)
    never = apart(condition_expr={"eq": ["fears_result", False]})
    connect((never, general))
    assert (run(db).verdict, len(results(run(db)))) == ("no_rule", 2)
    special = apart()
    connect((special, general))
    answer = run(db)
    assert (answer.verdict, results(answer)[special.code].outcome) == ("answered", "applies")
    assert results(answer)[general.code].outcome == "does_not_apply"


def test_the_general_rule_of_a_found_exception_is_not_loaded(db, rule, apart, connect):
    special, general, child = rule(), apart(), apart()
    connect((special, general), (child, special))
    assert loaded(run(db)) == {special.code: None, child.code: ("exception_to", special.code)}


@pytest.mark.parametrize(
    "cause", ["draft link", "link release", "suspended", "rule release", "evidence", "unsafe"]
)
def test_an_exception_that_is_not_released_stays_out(
    db, author, rule, apart, connect, passage, cause
):
    general, special, child = rule(), apart(), apart()
    [row, _] = connect((special, general), (child, special))
    assert special.code in results(run(db)) and child.code in results(run(db))
    if cause == "draft link":
        row.status = "draft"
    elif cause in ("link release", "rule release"):
        item = row if cause == "link release" else special
        query = "UPDATE releases SET valid = false WHERE id = :id"
        db.execute(text(query), {"id": item.release_id})
    elif cause == "suspended":
        special.status = "suspended"
    elif cause == "evidence":
        special.data = {**special.data, "evidence_groups": []}
    else:
        special.data = {**special.data, "do": {"text": "This herb cures diabetes."}}
    db.flush()
    # The walk does not go through a rule that is not in the answer.
    assert set(results(run(db))) == {general.code}


def test_a_stale_exception_stays_with_its_mark(db, rule, apart, connect):
    general, special = rule(), apart()
    connect((special, general))
    special.status = "stale"
    db.flush()
    assert results(run(db))[special.code].marks == ["update pending"]


def test_an_exception_in_a_closed_area_stays_out(db, rule, apart, connect):
    general, special = rule(), apart()
    connect((special, general))
    assert special.code in results(run(db))
    special.area = "mantra_tantra"
    db.flush()
    assert set(results(run(db))) == {general.code}


def test_a_personal_exception_of_a_different_user_stays_out(db, rule, apart, connect, reader):
    general, special = rule(), apart()
    connect((special, general))
    assert special.code in results(run(db, user=reader))
    special.library, special.owner_id = "personal", make_user(db, "reader").id
    db.flush()
    assert set(results(run(db, user=reader))) == {general.code}


def test_a_missing_fact_of_a_loaded_exception_is_asked(db, rule, apart, connect, reader):
    fact = {"name": "is_summer", "kind": "bool", "question_en": "Is it summer now?"}
    general = rule()
    special = apart(condition_expr={"eq": ["is_summer", True]}, needed_facts=[fact])
    connect((special, general))
    answer = run(db)
    assert (answer.verdict, results(answer)[special.code].outcome) == ("answered", "needs_facts")
    assert [q.question for q in answer.questions] == ["Is it summer now?"]
    assert results(answer)[general.code].exceptions == []
    known = run(db, {**FACTS, "is_summer": True})
    assert results(known)[general.code].exceptions == [special.code]
    # The first step asks also for this fact.
    asked = ask(db, QUERY, "en", reader, llm=None, embedder=FakeEmbedder())
    assert "is_summer" in [question.name for question in asked.questions]


def test_a_loaded_exception_does_not_remove_a_found_rule(db, rule, apart, connect):
    # The selection gives at most 20 rules.
    found = [rule() for _ in range(20)]
    codes = list(results(run(db)))
    assert set(codes) == {row.code for row in found}
    special = apart()
    connect((special, found[-1]))
    # The found rules stay first, in the same sequence.
    assert list(results(run(db))) == [*codes, special.code]


def test_a_contradiction_that_the_search_missed_is_in_the_answer(db, rule, apart, connect):
    general, against, back, second = rule(), apart(), apart(), apart()
    # The walk follows a contradiction in the two directions, but only one step.
    connect((against, general), (general, back), (second, against), type="contradicts")
    answer = run(db)
    assert loaded(answer) == {
        general.code: None,
        against.code: ("contradicts", general.code),
        back.code: ("contradicts", general.code),
    }
    conflicts = {(c.rule, c.other_rule) for g in answer.groups for c in g.conflicts_with}
    assert (general.code, against.code) in conflicts and (back.code, general.code) in conflicts


def test_a_loaded_contradiction_has_its_exceptions(db, rule, apart, connect):
    general, against, special, other = rule(), apart(), apart(), apart()
    connect((against, general), type="contradicts")
    connect((special, against))
    # A contradiction of a loaded exception stays out.
    connect((other, special), type="contradicts")
    assert loaded(run(db)) == {
        general.code: None,
        against.code: ("contradicts", general.code),
        special.code: ("exception_to", against.code),
    }


def test_the_number_of_queries_does_not_depend_on_the_number_of_rules(db, rule, apart, connect):
    def count():
        statements = []

        def note(conn, cursor, statement, *rest):
            statements.append(statement)

        connection = db.connection()
        event.listen(connection, "before_cursor_execute", note)
        try:
            found = results(run(db))
        finally:
            event.remove(connection, "before_cursor_execute", note)
        return len(found), len(statements)

    general = rule()
    connect((apart(), general))
    # The check of a false premise reads the claims only if a contradiction exists.
    connect((apart(), general), type="contradicts")
    one = count()
    others = [apart() for _ in range(3)]
    connect(*((row, general) for row in [*others, rule()]))
    connect((apart(), others[0]))
    connect((apart(), general), type="contradicts")
    assert (one[0], count()) == (3, (9, one[1]))


def test_an_old_answer_with_no_new_field_opens():
    ref = {"item_id": "0" * 32, "version": 1, "code": "RULE-1", "check": {"outcome": "applies"}}
    old = {"language": "en", "verdict": "answered", "checks": [ref]}
    decision = Decision.model_validate(old)
    assert (decision.checks[0].loaded_by, decision.exceptions_complete) == (None, True)


def test_the_answer_marks_a_sample_rule(db, author, people, passage, rule):
    # The name of a rule does not decide.
    named = rule(label="Fear of the result (sample)")
    data = rule_data(evidence_groups=[[str(passage.item_id)]], what=WORK["what"])
    sample = published(db, author, *people, data=data, label="Fear", reason=REASON)

    def shown():
        return {code: result.is_sample for code, result in results(run(db)).items()}

    assert shown() == {named.code: False, sample.code: True}
    # The system also makes versions. So a new version of a sample is a sample.
    second = new_version(db, sample.item_id, 1, sample.data, author, "A new source")
    approve(db, second, *people[:2])
    release(db, second, people[2])
    assert results(run(db))[sample.code].version == 2
    assert shown() == {named.code: False, sample.code: True}
    # A removed rule shows no text, but it keeps the mark.
    second.status = "suspended"
    db.flush()
    old = _removed(db, sample)
    assert (old.marks, old.is_sample) == (["rule removed"], True)


def _removed(db, row):
    """Give the result of a rule version that an old answer used."""
    check = {"item_id": row.item_id, "version": 2, "code": row.code}
    decision = Decision.model_validate(
        {
            "language": "en",
            "verdict": "answered",
            "checks": [{**check, "check": {"outcome": "applies"}}],
        }
    )
    [result] = results(build_answer(db, decision)).values()
    return result


def test_the_mark_of_the_sample_rules_does_not_change():
    """The database has this text in the sample rules that a person loaded before."""
    assert REASON == "Sample rule. No expert examined it. An expert must replace or approve it."


# The words of the LLM (Ruling K85)


def sent_rules(db):
    """Give the rules that the LLM gets for its explanation, in their sequence."""
    llm = FakeLlm([SAFE, ROUTE, words(("Start.", [])), SAFE])
    answer = run(db, llm=llm)
    data = json.loads(llm.calls[2][1]["content"])
    return answer, {result["rule"]: result for result in data["results"]}


def test_the_explanation_gets_the_exception_that_applies(db, rule, apart, connect):
    for number in range(6):
        rule(label=f"Work {number}")
    answer, before = sent_rules(db)
    found = list(results(answer))
    last = answer.groups[0].results[-1]
    assert len(before) == 5 and last.code == found[-1] and last.code not in before
    general = db.execute(select(Node).where(Node.code == last.code)).scalar_one()
    special, child = apart("Summer"), apart("Heat")
    connect((special, general), (child, special))
    _, sent = sent_rules(db)
    assert list(sent) == [*found[:2], general.code, special.code, child.code]
    assert sent[general.code]["exceptions"] == [special.code]
    assert sent[special.code]["exceptions"] == [child.code]


def test_the_explanation_gets_the_contradiction_that_applies(db, rule, apart, connect):
    for number in range(6):
        rule(label=f"Work {number}")
    answer, _ = sent_rules(db)
    last = answer.groups[0].results[-1].code
    general = db.execute(select(Node).where(Node.code == last)).scalar_one()
    against = apart("Rest")
    connect((against, general), type="contradicts")
    _, sent = sent_rules(db)
    assert len(sent) == 5 and {last, against.code} <= sent.keys()


def test_the_explanation_has_no_rule_without_all_its_exceptions(db, rule, apart, connect, caplog):
    general, second = rule(label="Work 1"), rule(label="Work 2")
    specials = [apart(f"Summer {number}") for number in range(5)]
    connect(*((special, general) for special in specials))
    answer, sent = sent_rules(db)
    # The six rules do not fit. So the LLM does not tell the general rule at all.
    assert len(results(answer)[general.code].exceptions) == 5
    assert len(sent) == 5 and second.code in sent and general.code not in sent
    assert "explain.rules_left_out count=1" in caplog.text


def test_a_sentence_about_a_rule_also_names_its_exceptions(db, rule, apart, connect):
    general, special, child = rule(), apart("Summer"), apart("Heat")
    connect((special, general), (child, special))
    reply = words(("Do the work.", [general.code]), ("Drink water.", [child.code]))
    answer = run(db, llm=FakeLlm([SAFE, ROUTE, reply, SAFE]))
    first, second = (s for s in answer.statements if s.origin == "llm")
    assert first.sources == [general.code, special.code, child.code]
    assert second.sources == [child.code]
