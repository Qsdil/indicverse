# ruff: noqa: F401, F811  (pytest finds the imported fixtures by the names of the arguments)
import itertools

import pytest

from app.modules.graph import walk as graph
from app.modules.graph.walk import walk
from tests.knowledge.test_items import (  # pytest fixtures
    author,
    expert,
    make,
    releaser,
    reviewer,
)
from tests.knowledge.test_links import link, people, publish


@pytest.fixture
def build(db, author, people):
    """Make words and links, and release them.

    Each edge is (start, end) or (start, end, fields). `hidden` names the items with no release.
    The result has the nodes by name, the links by their edge, and `names`, which gives the node
    names of a path.
    """

    def build(*edges, hidden=()):
        nodes, links = {}, {}
        for start, end, *fields in edges:
            for name in (start, end):
                if name not in nodes:
                    nodes[name] = make(db, author, type="word", label=name)
            links[start, end] = link(db, author, nodes[start], nodes[end], **(fields or [{}])[0])
        rows = [row for key, row in itertools.chain(nodes.items(), links.items())
                if key not in hidden]  # fmt: skip
        publish(db, rows, people)
        return Graph(db, nodes, links)

    return build


class Graph:
    def __init__(self, db, nodes, links):
        self.db, self.nodes, self.links = db, nodes, links
        self.label = {row.item_id: name for name, row in nodes.items()}

    def walk(self, *starts, **options):
        ids = [self.nodes[name].item_id for name in starts]
        return walk(self.db, ids, **options)

    def paths(self, *starts, **options):
        return ["".join(self.label[n] for n in p.nodes) for p in self.walk(*starts, **options)]


CHAIN = [("A", "B"), ("B", "C"), ("C", "D"), ("D", "E")]
BRIDGE = {"type": "bridges_to"}


def test_walk_stops_at_three_hops(build):
    graph_ = build(*CHAIN)
    assert graph_.paths("A") == ["AB", "ABC", "ABCD"]
    assert graph_.paths("A", max_hops=10) == ["AB", "ABC", "ABCD"]
    assert graph_.paths("A", max_hops=1) == ["AB"]
    assert graph_.paths("A", max_hops=0) == []


def test_walk_follows_a_link_in_both_directions(build):
    graph_ = build(("A", "B"), ("C", "B"))
    assert graph_.paths("A") == ["AB", "ABC"]
    path = graph_.walk("A")[1]
    assert path.links == [graph_.links["A", "B"].item_id, graph_.links["C", "B"].item_id]


def test_walk_never_chains_two_analogies(build):
    graph_ = build(("A", "B", BRIDGE), ("B", "C"), ("C", "D", BRIDGE))
    assert graph_.paths("A") == ["AB", "ABC"]
    assert sorted(graph_.paths("B")) == ["BA", "BC", "BCD"]


def test_walk_ignores_unreleased_nodes_and_links(build):
    graph_ = build(("A", "B"), ("B", "C"), ("A", "D"), hidden=("C", ("A", "D")))
    assert graph_.paths("A") == ["AB"]
    assert graph_.paths("C") == []
    assert graph_.paths("D") == []
    assert walk(graph_.db, []) == []


def test_walk_ends_with_a_cycle(build):
    graph_ = build(("A", "B"), ("B", "C"), ("C", "A"))
    assert sorted(graph_.paths("A")) == ["AB", "ABC", "AC", "ACB"]


def test_walk_orders_by_weight_and_then_by_ids(build):
    graph_ = build(("A", "B", {"weight": 0.2}), ("A", "C", {"weight": 0.9}), ("C", "D"), ("A", "E"))
    found = graph_.walk("A")
    assert [p.weight for p in found] == [1.0, 0.9, 0.9, 0.2]
    assert graph_.paths("A")[0] == "AE"
    ties = [p.links for p in found if p.weight == 0.9]
    assert ties == sorted(ties)


def test_walk_has_a_limit_of_paths(build, monkeypatch):
    graph_ = build(("A", "B", {"weight": 0.2}), ("A", "C", {"weight": 0.9}), ("A", "D"))
    assert graph.PATH_LIMIT == 200
    monkeypatch.setattr(graph, "PATH_LIMIT", 2)
    assert graph_.paths("A") == ["AD", "AC"]


def test_walk_keeps_the_direct_links_before_the_long_paths(build, monkeypatch):
    # Each direct link has two extensions. So the branch with the first id is long.
    direct = [("A", name) for name in "BCD"]
    graph_ = build(*direct, *((end, f"{end}{n}") for _, end in direct for n in "12"))
    monkeypatch.setattr(graph, "PATH_LIMIT", 4)
    found = graph_.walk("A")
    assert [len(p.links) for p in found] == [1, 1, 1, 2]
