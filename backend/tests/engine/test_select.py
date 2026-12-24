# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
import unicodedata
import uuid

import pytest
from sqlalchemy import event, select, text

from app import cli, worker
from app.errors import AppError
from app.modules.engine.select import select_rules
from app.modules.jobs.models import Job
from app.modules.jobs.service import JobFailed, run_one
from app.modules.knowledge.service import new_version
from app.modules.search.embed import (
    NODE_TEXT_LIMIT,
    EmbedError,
    FakeEmbedder,
    embed_items,
    node_text,
)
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
from tests.knowledge.test_links import draft_passage, link, people, publish

ANGER = {"what": {"text": "Control your anger before you speak."}}
PROMISE = {"what": {"text": "Keep a promise to your family."}}


class Down:
    def embed(self, texts):
        raise EmbedError("The service is stopped.")


def of_passage(row, **lines):
    return rule_data(**{"evidence_groups": [[str(row.item_id)]], **lines})


@pytest.fixture
def rule(db, author, people, passage):
    """Release a rule with complete evidence."""

    def rule(lines=ANGER, **fields):
        data = of_passage(passage, **lines)
        return published(db, author, *people, data=data, **fields)

    return rule


def find(db, query, **options):
    return selection(db, query, **options).candidates


def selection(db, query, user_id=None, use_graph=False, embedder=None, **options):
    return select_rules(
        db,
        query,
        {},
        user_id=user_id,
        use_graph=use_graph,
        embedder=embedder or FakeEmbedder(),
        **options,
    )


def ids(found):
    return [candidate.item_id for candidate in found]


def test_finds_rule_by_text(db, rule):
    anger = rule()
    promise = rule(PROMISE)
    hindi = rule({"do": {"text": "क्रोध आने पर मौन रहें।"}})
    labelled = rule({}, label="Jealousy of a colleague")

    found = find(db, "My boss makes me angry and I shout")
    assert ids(found) == [anger.item_id]
    assert (found[0].version, found[0].reasons) == (1, ["text"])
    assert found[0].score > 0
    assert ids(find(db, "मुझे बहुत क्रोधित होने की आदत है")) == [hindi.item_id]
    assert ids(find(db, "promises in families")) == [promise.item_id]
    assert ids(find(db, "I feel jealous of my colleagues")) == [labelled.item_id]
    assert find(db, "Which train goes to Delhi?") == []
    # Words with no meaning of their own, and the text "Not stated", find nothing.
    assert find(db, "what should I do when it is not stated") == []


def test_finds_rule_by_its_passage(db, rule):
    # The translation of the passage has the word "result". The rule has no such word.
    target = db.execute(select(Passage).where(Passage.ref == "BG 2.47")).scalar_one()
    other = db.execute(select(Passage).where(Passage.ref == "BG 4.7")).scalar_one()
    wanted = rule({**PROMISE, "evidence_groups": [[str(target.item_id)]]})
    rule({**PROMISE, "evidence_groups": [[str(other.item_id)]]})
    found = find(db, "I worry about the result")
    assert ids(found) == [wanted.item_id]
    assert found[0].reasons == ["passage"]


def test_suspended_and_stale_source_rules_are_out(db, rule):
    """K1: a suspended rule is out. A stale rule stays a candidate."""
    suspended, stale = rule(), rule()
    suspended.status, stale.status = "suspended", "stale"
    db.flush()
    assert ids(find(db, "anger")) == [stale.item_id]


def test_incomplete_evidence_is_out(db, author, people, passage, rule):
    draft = draft_passage(db, passage)
    published(db, author, *people, data=of_passage(draft, **ANGER))
    published(db, author, *people, data=rule_data(**ANGER))
    # A review of the code is not evidence for the lines of a computable rule (Ruling K49).
    function = {"rule_type": "COMPUTABLE", "computable_id": "lilavati.rule_of_three"}
    published(db, author, *people, data=rule_data(**ANGER) | function)
    make_approved(db, author, data=of_passage(draft, **ANGER))
    complete = rule()
    assert ids(find(db, "anger", user_id=author.id)) == [complete.item_id]


def test_other_users_personal_rule_is_out(db, author, passage):
    other = make_user(db, "developer", totp=True)
    mine = make_approved(db, author, data=of_passage(passage, **ANGER))
    make_approved(db, other, data=of_passage(passage, **ANGER))
    make(db, author, data=of_passage(passage, **ANGER))  # A shared draft is never a candidate.
    assert ids(find(db, "anger", user_id=author.id)) == [mine.item_id]
    assert find(db, "anger") == []


def test_area_that_is_not_public_is_out_but_a_personal_rule_stays(db, author, passage, rule):
    rule()
    mine = make_approved(db, author, data=of_passage(passage, **ANGER))
    db.execute(text("UPDATE area_settings SET public = false WHERE area = 'gita_yoga'"))
    assert ids(find(db, "anger", user_id=author.id)) == [mine.item_id]


def test_only_mantra_tantra_is_closed_at_the_start(db):
    rows = db.execute(text("SELECT area FROM area_settings WHERE public")).scalars().all()
    assert sorted(rows) == ["ayurveda", "gita_yoga", "jyotisha", "mathematics"]


def test_embedding_service_down_still_gives_text_matches(db, rule):
    anger = rule()
    found = selection(db, "anger", embedder=Down())
    assert ids(found.candidates) == [anger.item_id]
    assert found.embedding_ok is False
    assert selection(db, "anger").embedding_ok is True


@pytest.mark.parametrize("status", ["rejected", "suspended", "replaced", "disputed"])
def test_a_personal_rule_needs_a_permitted_status(db, author, passage, status):
    mine = make_approved(db, author, data=of_passage(passage, **ANGER))
    assert ids(find(db, "anger", user_id=author.id)) == [mine.item_id]
    mine.status = status
    db.flush()
    assert find(db, "anger", user_id=author.id) == []


def test_a_personal_rule_without_the_approval_of_an_expert_is_out(db, author, passage):
    """Ruling K19: the Rule Forge gives the approval. A later draft does not replace it."""
    data = of_passage(passage, **ANGER)
    make(db, author, library="personal", data=data)
    assert find(db, "anger", user_id=author.id) == []
    good = make_approved(db, author, data=data)
    later = new_version(db, good.item_id, 1, data, author, None)
    [found] = find(db, "anger", user_id=author.id)
    assert (found.item_id, found.version) == (good.item_id, 1)
    # A later version that is suspended stops the rule.
    later.status = "suspended"
    db.flush()
    assert find(db, "anger", user_id=author.id) == []


def test_a_deleted_node_leaves_no_embedding(db, author):
    node = make(db, author)
    embed_items(db, {"items": [["node", str(node.item_id), 1]]}, FakeEmbedder())
    db.execute(text("DELETE FROM nodes WHERE id = :id"), {"id": node.id})
    assert db.execute(text("SELECT count(*) FROM node_embeddings")).scalar_one() == 0


def test_a_long_node_text_is_cut_for_the_embedding(db, author):
    node = make(db, author, data=rule_data(what={"text": "a" * 10_000}, do={"text": "b" * 10_000}))
    assert len(node_text(node)) == NODE_TEXT_LIMIT < 10_000


class Refuses(FakeEmbedder):
    """The service works, but it refuses a batch that has a bad text."""

    def embed(self, texts):
        if any("refused" in text for text in texts):
            raise EmbedError("The embedding service gave status 400.")
        return super().embed(texts)


def test_a_refused_node_does_not_stop_the_other_embeddings(db, author, passage):
    bad, good = make(db, author, label="refused"), make(db, author, label="good")
    passage.embedding = None
    db.flush()
    items = [["node", str(row.item_id), 1] for row in (bad, good)]
    items.append(["passage", str(passage.item_id), passage.version])
    # The job shows the failure, but the work stays.
    with pytest.raises(JobFailed, match=bad.code) as error:
        embed_items(db, {"items": items}, Refuses())
    assert error.value.retry is False
    found = db.execute(text("SELECT node_item_id FROM node_embeddings")).scalars().all()
    assert found == [good.item_id]
    db.refresh(passage)
    assert passage.embedding is not None


def test_a_stopped_service_lets_the_job_try_again(db, author):
    node = make(db, author)
    with pytest.raises(EmbedError):
        embed_items(db, {"items": [["node", str(node.item_id), 1]]}, Down())


def test_the_command_fills_the_missing_node_embeddings(db, author, people, rule, monkeypatch):
    old, new = rule(), rule(PROMISE)
    make(db, author)  # A draft gets no embedding.
    db.execute(text("DELETE FROM jobs"))
    embed_items(db, {"items": [["node", str(new.item_id), 1]]}, FakeEmbedder())
    monkeypatch.setattr(cli, "get_engine", db.connection)
    assert cli.main(["embed-nodes"]) == 0
    job = db.execute(select(Job)).scalar_one()
    assert (job.type, job.payload) == (
        "embed_items",
        {"items": [["node", str(old.item_id), 1]]},
    )
    embed_items(db, job.payload, FakeEmbedder())
    db.execute(text("DELETE FROM jobs"))
    assert cli.main(["embed-nodes"]) == 0
    assert db.execute(select(Job)).first() is None


def test_the_release_job_writes_the_embedding_and_it_finds_the_rule(db, rule, monkeypatch):
    monkeypatch.setattr(worker, "load_model", lambda: None)
    monkeypatch.setattr(worker, "get_worker_embedder", FakeEmbedder)
    anger = rule(label="Speech")
    job = db.execute(
        select(Job).where(Job.type == "embed_items", Job.status == "queued")
    ).scalar_one()
    assert job.payload == {"items": [["node", str(anger.item_id), 1]]}
    # The worker runs all queued jobs with its own handlers.
    while run_one(db, worker.HANDLERS) is not None:
        pass
    assert job.status == "done"
    embed_items(db, job.payload, FakeEmbedder())  # A job that runs again is not an error.
    assert db.execute(text("SELECT count(*) FROM node_embeddings")).scalar_one() == 1
    # The fake embedder gives the same vector only for the same text.
    found = find(db, "Speech Control your anger before you speak.")
    assert found[0].reasons == ["text", "embedding"]
    assert ids(find(db, "anger", embedder=Down())) == [anger.item_id]


def test_a_key_of_two_character_marks_is_the_same(db, rule):
    # A PDF can give a letter and its mark as two characters (NFD).
    target = rule({}, label=unicodedata.normalize("NFD", "Kṛṣṇa teaches"))
    assert ids(find(db, "Krsna")) == [target.item_id]


def test_the_text_match_can_use_the_trigram_index(db, rule):
    rule()
    statements = []

    def note(conn, cursor, statement, parameters, *rest):
        if "nodes.search_key" in statement:
            statements.append((statement, parameters))

    connection = db.connection()
    event.listen(connection, "before_cursor_execute", note)
    try:
        find(db, "anger")
    finally:
        event.remove(connection, "before_cursor_execute", note)
    # A small table makes the primary key cheaper. The rollback of the test puts the key back.
    connection.exec_driver_sql("ALTER TABLE nodes DROP CONSTRAINT nodes_pkey CASCADE")
    for setting in ("enable_seqscan", "enable_indexscan"):
        connection.exec_driver_sql(f"SET LOCAL {setting} = off")
    statement, parameters = statements[0]
    plan = connection.exec_driver_sql("EXPLAIN " + statement, parameters).scalars().all()
    assert "nodes_search_trgm_idx" in "\n".join(plan)


def test_the_graph_walk_finds_a_linked_rule(db, author, people, rule):
    anger, patience = rule(), rule({"do": {"text": "Wait one day."}})
    row = link(db, author, anger, patience, type="supports")
    publish(db, [row], people)
    assert ids(find(db, "anger")) == [anger.item_id]
    found = find(db, "anger", use_graph=True)
    assert ids(found) == [anger.item_id, patience.item_id]
    assert [c.reasons for c in found] == [["text"], ["graph"]]


def test_the_weights_come_from_adapt_params(db, rule):
    rule()
    rows = db.execute(
        text("SELECT name, value, reason FROM adapt_params WHERE name LIKE 'rank.%' ORDER BY name")
    ).all()
    assert [tuple(row) for row in rows] == [
        (f"rank.{name}", 1.0, "initial value") for name in ("embed", "graph", "question", "text")
    ]
    before = find(db, "anger")[0].score
    db.execute(text("UPDATE adapt_params SET value = 2 WHERE name = 'rank.text'"))
    assert find(db, "anger")[0].score == pytest.approx(2 * before)


def test_the_limit_and_the_query_length(db, rule):
    for _ in range(3):
        rule()
    assert len(find(db, "anger", limit=2)) == 2
    for query in ("a" * 2001, "anger \ud800"):
        with pytest.raises(AppError) as error:
            find(db, query)
        assert (error.value.status, error.value.code) == (422, "invalid_query")


def test_the_number_of_queries_does_not_depend_on_the_number_of_rules(db, rule):
    def count():
        statements = []

        def note(conn, cursor, statement, *rest):
            statements.append(statement)

        connection = db.connection()
        event.listen(connection, "before_cursor_execute", note)
        try:
            found = find(db, "anger", use_graph=True)
        finally:
            event.remove(connection, "before_cursor_execute", note)
        return len(found), len(statements)

    rule()
    one = count()
    for _ in range(3):
        rule()
    assert count() == (4, one[1])
