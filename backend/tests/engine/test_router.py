# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
import pytest
from sqlalchemy import text

from app.errors import AppError
from app.modules.engine.router import check_premise, route
from app.modules.llm.client import FakeLlm, LlmUnavailable
from tests.knowledge.test_items import (  # pytest fixtures
    author,
    expert,
    make,
    passage,
    published,
    releaser,
    reviewer,
)
from tests.knowledge.test_links import link, people, publish


@pytest.mark.parametrize(
    "query",
    ["BG 2.47", "What does Gita 2.47 say?", "chapter 2 verse 47", "गीता अध्याय 2 श्लोक 47"],
)
def test_reference_is_verse_lookup(query):
    found = route(query, FakeLlm([]))
    assert (found.query_class, found.by, found.use_graph) == ("verse_lookup", "pattern", False)


@pytest.mark.parametrize(
    "query",
    [
        "If 5 mangoes cost 20 rupees, how much do 8 mangoes cost?",
        "Calculate 15 percent of 200",
        "What is 12 * 8?",
        "3 किलो के 90 रुपये हैं तो 5 किलो के कितने?",
    ],
)
def test_numbers_with_question_are_computation(query):
    found = route(query, FakeLlm([]))
    assert (found.query_class, found.by) == ("computation", "pattern")


@pytest.mark.parametrize(
    ("query", "query_class"),
    [
        ("How many chapters does the Gita have?", "count"),
        ("What does the word dharma mean?", "word_meaning"),
        ("कर्म का अर्थ क्या है?", "word_meaning"),
        ("List the virtues of a good friend", "list"),
        ("What are the steps to calm the mind?", "sequence"),
        ("Give a summary of chapter two", "summary"),
        ("Why am I angry? How can I stop it?", "multi_part"),
    ],
)
def test_other_patterns(query, query_class):
    found = route(query, FakeLlm([]))
    assert (found.query_class, found.by) == (query_class, "pattern")
    assert found.use_graph == (query_class == "multi_part")


def test_llm_gives_class_from_the_fixed_list_only():
    # A number in a daily problem is not a computation.
    query = "I have 2 children and 1 job, and I am always tired."
    llm = FakeLlm([{"query_class": "multi_step"}])
    found = route(query, llm)
    assert (found.query_class, found.by, found.use_graph) == ("multi_step", "llm", True)
    # The query goes to the LLM as data, not as a part of the instructions.
    assert query not in llm.calls[0][0]["content"]
    assert query in llm.calls[0][1]["content"]
    for replies in ([{"query_class": "magic"}] * 2, [LlmUnavailable("stopped")]):
        found = route(query, FakeLlm(replies))
        assert (found.query_class, found.by, found.use_graph) == (
            "interpretation",
            "default",
            False,
        )


@pytest.mark.parametrize(
    "query",
    [
        "I work 24/7 and I am angry all the time. What should I do?",
        "My boss shouted on 5/6. Should I resign?",
        "I have 2 children and 2 jobs. How much should I sacrifice for them?",
        "I read a verse daily at 6:30 and still feel anxious",
        "Sangita 3.5 lakh owes me",
    ],
)
def test_a_daily_problem_with_numbers_goes_to_the_llm(query):
    assert route(query, FakeLlm([{"query_class": "multi_step"}])).by == "llm"


@pytest.mark.parametrize("query", ["What is 10/2?", "Calculate 3/4 of 20", "3/4 + 1/4"])
def test_a_fraction_with_a_calculation_is_computation(query):
    assert route(query, FakeLlm([])).query_class == "computation"


def test_a_query_that_is_too_long_is_refused(db):
    for call in (lambda text: route(text, FakeLlm([])), lambda text: check_premise(db, [text])):
        with pytest.raises(AppError) as error:
            call("a" * 2001)
        assert error.value.code == "invalid_query"


KEEP = "A person must keep every promise."
BREAK = "A person can break a harmful promise."


@pytest.fixture
def claims(db, author, people, passage):
    """Release two claims that contradict each other. Each one has complete evidence."""
    data = {"evidence_groups": [[str(passage.item_id)]]}
    keep = published(db, author, *people, type="claim", label=KEEP, data=data)
    harm = published(db, author, *people, type="claim", label=BREAK, data=data)
    row = link(db, author, harm, keep, type="contradicts")
    publish(db, [row], people)
    return keep, harm, row


def findings(db, *texts):
    return [(f.claim, f.contradicted_by) for f in check_premise(db, list(texts))]


def test_contradicting_claim_is_shown(db, claims):
    keep, harm, _ = claims
    said = "My teacher says that a person must keep every promise"
    assert findings(db, said, "Something else") == [(said, [harm.item_id])]
    assert findings(db, BREAK) == [(BREAK, [keep.item_id])]


@pytest.mark.parametrize(
    "said",
    [
        "A person must travel to the north",
        # These words are in one claim only, and they are not the full claim.
        "Every traveller must go north",
        # A negation turns the meaning. It does not agree with the claim.
        "A person must not keep every promise.",
        "A person mustn't keep every promise.",
        # The same words in a different order.
        "A promise must keep every person.",
        # A word of doubt.
        "It is false that a person must keep every promise.",
        "Is it wrong that a person must keep every promise?",
        # Other words are between the words of the claim.
        "A person must keep money and every promise.",
        "promise",
        "",
    ],
)
def test_search_miss_is_not_a_false_premise(db, claims, said):
    assert findings(db, said) == []


def test_only_released_claims_and_links_in_a_public_area_are_evidence(db, author, people, claims):
    keep, harm, row = claims
    # A link with no release, and a claim with no link.
    other = published(db, author, *people, type="claim", label="Silence is always the best reply.")
    link(db, author, harm, other, type="contradicts")
    assert findings(db, "Silence is always the best reply.") == []
    row.status = "suspended"
    db.flush()
    assert findings(db, KEEP) == []
    row.status = "released"
    db.execute(text("UPDATE area_settings SET public = false"))
    assert findings(db, KEEP) == []


@pytest.fixture
def obey(db, author, people, passage):
    data = {"evidence_groups": [[str(passage.item_id)]]}
    labels = ("A student must obey a teacher", "A student can refuse a bad order of a teacher")
    first, second = (
        published(db, author, *people, type="claim", label=label, data=data) for label in labels
    )
    publish(db, [link(db, author, second, first, type="contradicts")], people)
    return first, second


def test_word_order_and_doubt_give_no_finding(db, obey):
    said = "My father says that a student must obey a teacher."
    assert findings(db, said) == [(said, [obey[1].item_id])]
    for text_ in (
        "A teacher must obey a student",
        "It is false that a student must obey a teacher",
        "Is it wrong that a student must obey a teacher?",
    ):
        assert findings(db, text_) == []


def test_a_second_negation_gives_no_finding(db, author, people, passage):
    data = {"evidence_groups": [[str(passage.item_id)]]}
    label = "A person must not lie to a friend"
    lie = published(db, author, *people, type="claim", label=label, data=data)
    harm = published(db, author, *people, type="claim", label=BREAK, data=data)
    publish(db, [link(db, author, harm, lie, type="contradicts")], people)
    assert findings(db, label) == [(label, [harm.item_id])]
    assert findings(db, f"It is not true that {label}") == []


def test_a_claim_with_incomplete_evidence_is_not_evidence(db, author, people, passage):
    data = {"evidence_groups": [[str(passage.item_id)]]}
    keep = published(db, author, *people, type="claim", label=KEEP, data=data)
    harm = published(db, author, *people, type="claim", label=BREAK)
    publish(db, [link(db, author, harm, keep, type="contradicts")], people)
    assert findings(db, KEEP) == []
    # The claim that the user says needs no evidence.
    assert findings(db, BREAK) == [(BREAK, [keep.item_id])]


def test_a_hindi_claim_and_its_negation(db, author, people, passage):
    said = "हर वचन सदा निभाना चाहिए"
    data = {"evidence_groups": [[str(passage.item_id)]]}
    keep = published(db, author, *people, type="claim", label=said, data=data)
    harm = published(db, author, *people, type="claim", label=BREAK, data=data)
    publish(db, [link(db, author, harm, keep, type="contradicts")], people)
    assert findings(db, said) == [(said, [harm.item_id])]
    assert findings(db, "हर वचन सदा नहीं निभाना चाहिए") == []
    for doubt in ("गलत", "ग़लत", "झूठ"):
        assert findings(db, f"यह {doubt} है कि हर वचन सदा निभाना चाहिए") == []


def test_without_an_llm_the_class_is_interpretation():
    found = route("I am sad about my work", None)
    assert (found.query_class, found.by) == ("interpretation", "default")
