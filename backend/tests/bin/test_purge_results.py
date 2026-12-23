# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""A purge clears each stored test answer that has a line of the removed passage (K66)."""

import pytest
from sqlalchemy import select

from app.modules.search.embed import FakeEmbedder
from app.modules.testing.models import CaseResult
from app.modules.testing.runner import load_test_set, run_test_set
from tests.bin.test_bin import delete, other, rule_of
from tests.bin.test_bin import purge as bin_purge
from tests.knowledge.test_items import (  # pytest fixtures
    AREA,
    author,
    expert,
    passage,
    releaser,
    reviewer,
)
from tests.knowledge.test_links import people

SAID = "The teacher says that anger takes the memory away."
SHORT = "Be calm."
REMOVED = "reference removed"


def ask(db, author, **fields):
    """Run a test set with one case, and give its result."""
    case = {"id": "one", "topic": "anger", "language": "en", "input": "I have anger", **fields}
    data = {"label": "Purge", "areas": [AREA], "cases": [{"expected": "answer", **case}]}
    load_test_set(db, data, name="purge", kind="engine", actor=author, role="developer")
    run_test_set(db, "purge", "engine", llm=None, embedder=FakeEmbedder())
    return db.execute(select(CaseResult)).scalar_one()


def cited(passage, text, label="COMMENTATOR"):
    return {"text": text, "label": label, "passage_item_id": str(passage.item_id)}


def purge(db, passage, author, people):
    row = delete(db, passage, author)
    bin_purge(db, row.id, passage.ref, people[2])
    db.expire_all()


def test_a_line_of_a_shown_rule_goes_away(db, author, people, passage, other):
    """An INTERPRETIVE rule is only for reading. Its result names no reference."""
    rule = rule_of(db, author, people, passage, other, why=cited(passage, SAID))
    result = ask(db, author)
    assert SAID in result.actual["answer"]
    assert (result.actual["refs"], result.actual["applied"]) == ([], [])
    assert result.actual["rule_ids"] == [str(rule.item_id)]
    assert str(passage.item_id) in result.actual["passage_ids"]
    purge(db, passage, author, people)
    assert result.actual["answer"] == REMOVED


def test_the_exception_line_of_a_stopped_rule_goes_away(db, author, people, passage, other):
    danger = {"eq": ["person_in_danger", True]}
    rule = rule_of(
        db,
        author,
        people,
        passage,
        other,
        rule_type="CONDITIONAL",
        exception=cited(passage, SAID),
        exception_expr=danger,
    )
    result = ask(db, author, facts={"person_in_danger": True}, excluded=[rule.label])
    assert result.actual["excluded"] == [rule.label]
    assert SAID in result.actual["answer"]
    purge(db, passage, author, people)
    assert result.actual["answer"] == REMOVED


@pytest.mark.parametrize("words", [SAID, SHORT])
def test_an_old_result_without_ids_loses_the_line(db, author, people, passage, other, words):
    rule_of(db, author, people, passage, other, why=cited(passage, words))
    result = ask(db, author)
    old = {k: v for k, v in result.actual.items() if k not in ("rule_ids", "passage_ids")}
    result.actual = old
    db.flush()
    purge(db, passage, author, people)
    assert result.actual["answer"] == REMOVED


def test_the_result_of_a_different_passage_stays(db, author, people, passage, other):
    rule_of(db, author, people, other, why=cited(other, SAID))
    # A rule of the removed passage has the same short word in a line.
    rule_of(db, author, people, passage, label="Calm", why=cited(passage, "Anger"))
    result = ask(db, author)
    for actual in (
        {"answer": f"{SAID}\nWait before you speak.", "refs": [], "applied": []},
        {"answer": SAID, "refs": [], "applied": [], "rule_ids": [], "passage_ids": []},
    ):
        result.actual = actual
        db.flush()
        words = actual["answer"]
        with db.begin_nested() as point:
            purge(db, passage, author, people)
            assert result.actual["answer"] == words
            point.rollback()
        db.expire_all()
