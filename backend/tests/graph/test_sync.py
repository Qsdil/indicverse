# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
"""The optional Neo4j copy. A fake driver takes the place of Neo4j."""

import json
import os
import threading
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, func, select, text

from app import cli, worker
from app.config import get_settings
from app.modules.bin import service as bin_service
from app.modules.graph import neo4j_sync
from app.modules.graph.outbox import Outbox
from app.modules.knowledge import updates
from app.modules.knowledge.links import public_links
from app.modules.knowledge.service import public_nodes
from app.modules.releases.models import Release
from tests.bin.test_bin import other, purge, rule_of
from tests.conftest import make_user
from tests.knowledge.test_items import (  # pytest fixtures
    approve,
    author,
    expert,
    make,
    make_approved,
    passage,
    published,
    release,
    releaser,
    reviewer,
    rule_data,
)
from tests.knowledge.test_links import link, people, publish
from tests.knowledge.test_updates import new_text, versions


class FakeDriver:
    """Keep a graph in memory. It knows only the statements of the module neo4j_sync."""

    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.links: dict[str, dict] = {}
        self.schema: list[str] = []

    def session(self):
        return nullcontext(self)

    def execute_write(self, work):
        return work(self)

    def run(self, query, rows=()):
        if query in neo4j_sync.SCHEMA:
            self.schema.append(query)
        elif query == neo4j_sync.CLEAR:
            self.nodes.clear()
            self.links.clear()
        elif query == neo4j_sync.SET_NODES:
            self.nodes.update({row["item_id"]: dict(row) for row in rows})
        elif query == neo4j_sync.DELETE_NODES:
            for item_id in rows:
                self.nodes.pop(item_id, None)
            self.links = {
                key: row
                for key, row in self.links.items()
                if not {row["from_item_id"], row["to_item_id"]} & set(rows)
            }
        elif query == neo4j_sync.DELETE_LINKS:
            for item_id in rows:
                self.links.pop(item_id, None)
        elif query == neo4j_sync.SET_LINKS:
            for row in rows:
                if {row["from_item_id"], row["to_item_id"]} <= self.nodes.keys():
                    self.links[row["item_id"]] = dict(row)
        else:
            raise AssertionError(f"Unknown statement: {query}")

    def content(self):
        return json.dumps([self.nodes, self.links], ensure_ascii=False, sort_keys=True)


class BrokenDriver:
    def session(self):
        raise ConnectionError("Neo4j does not answer.")


@pytest.fixture(autouse=True)
def empty_outbox(db):
    """Other tests can leave rows in the database. The rollback of `db` gives them back."""
    db.execute(delete(Outbox))


@pytest.fixture
def graph():
    return FakeDriver()


def pending(db):
    query = select(Outbox).where(Outbox.done_at.is_(None)).order_by(Outbox.id)
    return list(db.execute(query).scalars())


def linked_words(db, author, people):
    words = [make(db, author, type="word", label=label) for label in ("Anger", "Calm")]
    edge = link(db, author, *words)
    publish(db, [*words, edge], people)
    return words, edge


def test_change_adds_outbox_row(db, author, people):
    node = make(db, author)
    first = [(row.kind, row.item_id, row.version, row.op) for row in pending(db)]
    assert first == [("node", node.item_id, 1, "insert")]
    words, edge = linked_words(db, author, people)
    found = {(row.kind, row.item_id, row.op) for row in pending(db)}
    assert {("link", edge.item_id, "insert"), ("link", edge.item_id, "update")} <= found
    assert ("node", words[0].item_id, "update") in found


def test_the_outbox_has_no_column_for_content(db):
    names = text(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name = 'outbox' ORDER BY column_name"
    )
    assert list(db.execute(names).scalars()) == [
        "created_at",
        "done_at",
        "id",
        "item_id",
        "kind",
        "op",
        "version",
    ]


def test_sync_sends_released_items_with_their_links(db, author, people, graph):
    words, edge = linked_words(db, author, people)
    rows = len(pending(db))
    assert neo4j_sync.sync_outbox(db, graph) == rows
    assert pending(db) == []
    node = graph.nodes[str(words[0].item_id)]
    assert (node["label"], node["code"], node["type"]) == ("Anger", words[0].code, "word")
    assert (node["version"], node["status"]) == (1, "released")
    assert json.loads(node["data"]) == words[0].data
    sent = graph.links[str(edge.item_id)]
    assert (sent["from_item_id"], sent["to_item_id"]) == tuple(str(w.item_id) for w in words)
    assert sent["type"] == "mentions"
    assert graph.schema == list(neo4j_sync.SCHEMA)


def test_sync_twice_is_the_same(db, author, people, graph):
    linked_words(db, author, people)
    neo4j_sync.sync_outbox(db, graph)
    first = graph.content()
    assert neo4j_sync.sync_outbox(db, graph) == 0
    # A commit that fails after the write sends the same rows again.
    db.execute(text("UPDATE outbox SET done_at = NULL"))
    assert neo4j_sync.sync_outbox(db, graph) > 0
    assert graph.content() == first


def test_sync_sends_a_large_backlog_in_parts(db, author, people, graph, monkeypatch):
    words, edge = linked_words(db, author, people)
    monkeypatch.setattr(neo4j_sync, "BATCH", 1)
    rows = len(pending(db))
    assert [neo4j_sync.sync_outbox(db, graph) for _ in range(rows + 1)] == [1] * rows + [0]
    assert set(graph.nodes) == {str(word.item_id) for word in words}
    assert set(graph.links) == {str(edge.item_id)}


def test_personal_rule_never_goes_out(db, author, people, graph):
    personal = make_approved(db, author, label="Private")
    draft = make(db, author, label="Draft")
    shared = published(db, author, *people, label="Shared")
    assert neo4j_sync.sync_outbox(db, graph) > 0
    assert set(graph.nodes) == {str(shared.item_id)}
    assert str(personal.item_id) not in graph.content()
    assert str(draft.item_id) not in graph.content()


def test_delete_removes_node(db, author, people, passage, graph):
    rule = rule_of(db, author, people, passage)
    word = make(db, author, type="word", label="Calm")
    edge = link(db, author, rule, word)
    publish(db, [word, edge], people)
    neo4j_sync.sync_outbox(db, graph)
    before = graph.content()
    token = bin_service.impact(db, "passage", passage.item_id).token
    removed = bin_service.delete_item(db, "passage", passage.item_id, "Wrong.", token, author)
    neo4j_sync.sync_outbox(db, graph)
    assert set(graph.nodes) == {str(word.item_id)}
    assert graph.links == {}

    # The restore does not change the row of the word. Its link comes back with the rule.
    bin_service.restore(db, removed.id, "Correct after all.", author)
    neo4j_sync.sync_outbox(db, graph)
    assert graph.content() == before


def test_a_node_that_comes_back_gets_its_links_again(db, author, people, graph):
    words, edge = linked_words(db, author, people)
    neo4j_sync.sync_outbox(db, graph)
    change = text("UPDATE nodes SET status = :status WHERE item_id = :id")
    db.execute(change, {"status": "suspended", "id": words[0].item_id})
    neo4j_sync.sync_outbox(db, graph)
    assert graph.links == {}
    db.execute(change, {"status": "released", "id": words[0].item_id})
    neo4j_sync.sync_outbox(db, graph)
    assert set(graph.links) == {str(edge.item_id)}


def quoting(db, author, people, passage, *more):
    """Release a rule with a line that has the words of the passage. Give the rule and the words."""
    words = passage.padas[0]
    verse = {"text": words, "label": "TEXT", "passage_item_id": str(passage.item_id)}
    return rule_of(db, author, people, passage, *more, why=verse), words


def why(graph, rule):
    return json.loads(graph.nodes[str(rule.item_id)]["data"])["why"]["text"]


def delete_passage(db, passage, actor):
    token = bin_service.impact(db, "passage", passage.item_id).token
    return bin_service.delete_item(db, "passage", passage.item_id, "Wrong.", token, actor)


def test_the_copy_loses_and_gets_the_words_of_a_passage(db, author, people, passage, other, graph):
    """The rule has other evidence. So it stays public after the delete (K70)."""
    rule, words = quoting(db, author, people, passage, other)
    neo4j_sync.sync_outbox(db, graph)
    assert why(graph, rule) == words
    removed = delete_passage(db, passage, author)
    neo4j_sync.sync_outbox(db, graph)
    assert why(graph, rule) == "reference removed"
    assert words not in graph.content()
    neo4j_sync.rebuild(db, graph)
    assert why(graph, rule) == "reference removed"
    bin_service.restore(db, removed.id, "Correct after all.", author)
    neo4j_sync.sync_outbox(db, graph)
    assert why(graph, rule) == words


def test_a_purge_removes_the_content_from_the_copy(db, author, people, passage, other, graph):
    rule, words = quoting(db, author, people, passage, other)
    neo4j_sync.sync_outbox(db, graph)
    removed = delete_passage(db, passage, author)
    neo4j_sync.sync_outbox(db, graph)
    assert words not in graph.content()
    purge(db, removed.id, removed.ref, people[2])
    assert neo4j_sync.sync_outbox(db, graph) > 0
    assert words not in graph.content()
    assert str(rule.item_id) not in graph.nodes


def test_a_stale_rule_gets_the_state_of_its_passage(db, author, people, passage, other, graph):
    """The row of a rule that is stale does not change. The change of the passage is sufficient."""
    rule, words = quoting(db, author, people, passage, other)
    rule.status = "stale"
    db.flush()
    neo4j_sync.sync_outbox(db, graph)
    change = text("UPDATE passages SET status = :status WHERE item_id = :id")
    for status, shown in (("deleted", "reference removed"), ("released", words)):
        db.execute(change, {"status": status, "id": passage.item_id})
        neo4j_sync.sync_outbox(db, graph)
        assert why(graph, rule) == shown


def test_a_passage_release_that_is_not_valid_changes_the_copy(db, author, people, passage, graph):
    rule, words = quoting(db, author, people, passage)
    neo4j_sync.sync_outbox(db, graph)
    for valid, shown in ((False, "reference removed"), (True, words)):
        db.get(Release, passage.release_id).valid = valid
        db.flush()
        neo4j_sync.sync_outbox(db, graph)
        assert why(graph, rule) == shown


def test_a_stale_item_stays_in_the_copy_with_its_status(db, author, people, passage, graph):
    """A stale rule stays in the answers (K1). So it stays in the copy (K71)."""
    rule = rule_of(db, author, people, passage)
    new_text(db, passage, author, people)
    neo4j_sync.sync_outbox(db, graph)
    node = graph.nodes[str(rule.item_id)]
    assert (rule.status, node["status"], node["version"]) == ("stale", "stale", 1)


def test_suspend_and_a_new_release_change_the_copy(db, author, people, passage, graph):
    rule = rule_of(db, author, people, passage)
    neo4j_sync.sync_outbox(db, graph)
    updates.suspend(db, rule.code, "Unsafe.", people[2])
    neo4j_sync.sync_outbox(db, graph)
    assert graph.nodes == {}
    updates.rollback(db, rule.code, 1, "Correct.", people[2])
    neo4j_sync.sync_outbox(db, graph)
    assert graph.nodes == {}
    draft = versions(db, rule)[-1]
    approve(db, draft, *people[:2])
    # The person who made the rollback cannot release it.
    release(db, draft, make_user(db, "superadmin", totp=True))
    neo4j_sync.sync_outbox(db, graph)
    assert graph.nodes[str(rule.item_id)]["version"] == 2


def test_a_release_that_is_not_valid_leaves_the_copy(db, author, people, graph):
    words, _ = linked_words(db, author, people)
    neo4j_sync.sync_outbox(db, graph)
    db.get(Release, words[0].release_id).valid = False
    db.flush()
    neo4j_sync.sync_outbox(db, graph)
    assert (graph.nodes, graph.links) == ({}, {})


def test_old_done_rows_are_deleted(db, author, graph):
    for _ in range(2):
        make(db, author)
    old, new = pending(db)
    old.done_at = datetime.now(UTC) - timedelta(days=8)
    new.done_at = datetime.now(UTC) - timedelta(days=6)
    db.flush()
    neo4j_sync.sync_outbox(db, graph)
    assert list(db.execute(select(Outbox.id)).scalars()) == [new.id]


def test_without_the_copy_the_old_rows_are_deleted(db, author, monkeypatch):
    """No sender reads the rows, so they must not collect with no limit (K69)."""
    monkeypatch.setattr(get_settings(), "neo4j_url", "")
    for _ in range(2):
        make(db, author)
    old, new = pending(db)
    old.created_at = datetime.now(UTC) - timedelta(days=8)
    new.created_at = datetime.now(UTC) - timedelta(days=6)
    db.flush()
    again = worker.sync_graph(lambda: nullcontext(db), 100.0, 0.0)
    assert [row.id for row in pending(db)] == [new.id]
    # The worker does not do this in each step.
    assert again == 100.0 + worker.GRAPH_OFF_SECONDS


def test_with_the_copy_an_old_row_that_waits_stays(db, author, graph, monkeypatch):
    make(db, author)
    [row] = pending(db)
    row.created_at = datetime.now(UTC) - timedelta(days=8)
    db.flush()
    monkeypatch.setattr(worker, "get_driver", BrokenDriver)
    worker.sync_graph(lambda: nullcontext(db), 100.0, 0.0)
    assert len(pending(db)) == 1


def test_neo4j_off_is_no_error(db, author, monkeypatch):
    monkeypatch.setattr(get_settings(), "neo4j_url", "")
    make(db, author)
    assert neo4j_sync.get_driver() is None
    assert neo4j_sync.sync_outbox(db, None) == 0
    worker.sync_graph(lambda: nullcontext(db), 100.0, 0.0)
    # A new row waits.
    assert len(pending(db)) == 1


def test_the_worker_waits_after_an_error_of_neo4j(db, author, monkeypatch, caplog):
    make(db, author)
    db.commit()
    monkeypatch.setattr(worker, "get_driver", BrokenDriver)
    factory = lambda: nullcontext(db)  # noqa: E731
    again = worker.sync_graph(factory, 100.0, 0.0)
    assert again == 100.0 + worker.GRAPH_RETRY_SECONDS
    assert "ConnectionError" in caplog.text
    db.rollback()
    assert len(pending(db)) == 1
    caplog.clear()
    assert worker.sync_graph(factory, 101.0, again) == again
    assert caplog.text == ""


def test_a_silent_server_does_not_stop_the_worker(db, author, people, graph, monkeypatch):
    linked_words(db, author, people)
    answers = threading.Event()
    calls = []

    class SilentDriver(FakeDriver):
        def execute_write(self, work):
            calls.append(1)
            assert answers.wait(20)
            return super().execute_write(work)

    silent = SilentDriver()
    monkeypatch.setattr(neo4j_sync, "WRITE_SECONDS", 0.05, raising=False)
    timer = threading.Timer(5, answers.set)
    timer.start()
    # While the first write waits, a second write does not start. It could end before the first one.
    for _ in range(2):
        with pytest.raises(TimeoutError):
            neo4j_sync.sync_outbox(db, silent)
    assert (len(calls), len(pending(db)) > 0) == (1, True)
    timer.cancel()
    answers.set()
    neo4j_sync._writer.join(5)
    assert neo4j_sync.sync_outbox(db, graph) > 0
    assert len(graph.nodes) == 2


def test_the_worker_sends_the_rows(db, author, people, graph, monkeypatch):
    linked_words(db, author, people)
    monkeypatch.setattr(worker, "get_driver", lambda: graph)
    assert worker.sync_graph(lambda: nullcontext(db), 100.0, 0.0) == 0.0
    assert pending(db) == []
    assert len(graph.nodes) == 2


def public_counts(db):
    return tuple(
        db.execute(select(func.count()).select_from(query(db).subquery())).scalar_one()
        for query in (public_nodes, public_links)
    )


def test_rebuild_clears_the_copy_and_sends_all(db, author, people, graph):
    linked_words(db, author, people)
    make_approved(db, author)
    stray = str(uuid.uuid4())
    graph.nodes[stray] = {"item_id": stray}
    assert neo4j_sync.rebuild(db, graph) == public_counts(db)
    assert stray not in graph.nodes
    assert (len(graph.nodes), len(graph.links)) == public_counts(db)
    assert pending(db) == []


def test_the_command_rebuild_graph_needs_neo4j(monkeypatch, capsys):
    monkeypatch.setattr(get_settings(), "neo4j_url", "")
    assert cli.main(["rebuild-graph"]) == 1
    assert "JG_NEO4J_URL" in capsys.readouterr().err


def test_the_command_rebuild_graph_tells_about_a_wrong_url(engine, monkeypatch, capsys):
    monkeypatch.setattr(get_settings(), "neo4j_url", "wrong://neo4j:7687")
    assert cli.main(["rebuild-graph"]) == 1
    assert "The Neo4j copy is not rebuilt." in capsys.readouterr().err


@pytest.mark.neo4j
@pytest.mark.skipif(
    not os.environ.get("JG_TEST_NEO4J_URL"),
    reason="Set JG_TEST_NEO4J_URL to an empty Neo4j. The test removes all its data.",
)
def test_rebuild_count_is_equal(db, author, people):
    from neo4j import GraphDatabase

    words, edge = linked_words(db, author, people)
    auth = ("neo4j", os.environ.get("JG_TEST_NEO4J_PASSWORD", ""))
    with GraphDatabase.driver(os.environ["JG_TEST_NEO4J_URL"], auth=auth) as driver:

        def count(query):
            return driver.execute_query(query).records[0][0]

        def counts():
            return (
                count("MATCH (n:Item) RETURN count(n)"),
                count("MATCH ()-[r:LINK]->() RETURN count(r)"),
            )

        neo4j_sync.rebuild(db, driver)
        assert counts() == public_counts(db)
        neo4j_sync.rebuild(db, driver)
        assert counts() == public_counts(db)
        db.execute(text("UPDATE outbox SET done_at = NULL"))
        neo4j_sync.sync_outbox(db, driver)
        assert counts() == public_counts(db)
        db.execute(
            text("UPDATE nodes SET status = 'suspended' WHERE item_id = :id"),
            {"id": words[0].item_id},
        )
        neo4j_sync.sync_outbox(db, driver)
        assert counts() == public_counts(db)
