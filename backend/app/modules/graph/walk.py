"""The bounded walk of the public knowledge graph."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import Float, any_, cast, false, func, not_, select, union_all
from sqlalchemy.dialects.postgresql import ARRAY, UUID, array
from sqlalchemy.orm import Session

from app.modules.knowledge.links import public_links
from app.modules.knowledge.models import Link, Node
from app.modules.knowledge.service import public_nodes

MAX_HOPS = 3
# A node with many links must not stop the database. Each hop keeps only its best paths.
PATH_LIMIT = 200


@dataclass(frozen=True)
class Path:
    # The item ids of the nodes, from the start node. There is one more node than links.
    nodes: list[uuid.UUID]
    # The item ids of the links.
    links: list[uuid.UUID]
    # The product of the weights of the links.
    weight: float


def walk(
    session: Session, start_ids: Collection[uuid.UUID], max_hops: int = MAX_HOPS
) -> list[Path]:
    """Give the paths from the start items, with 1 to max_hops public links. Never more than 3.

    The walk follows a link in both directions. A path has each node only one time, and only one
    link of the type bridges_to. The best paths come first: by weight, then the short paths, then
    by the ids of the links. At most PATH_LIMIT paths come back.
    """
    hops = min(max_hops, MAX_HOPS)
    if hops < 1 or not start_ids:
        return []
    links = public_links(session).with_only_columns(
        Link.item_id, Link.from_item_id, Link.to_item_id, Link.type, Link.weight
    )
    found = links.cte("public_edges")
    edges = union_all(
        select(
            found.c.item_id,
            found.c.from_item_id.label("start"),
            found.c.to_item_id.label("stop"),
            found.c.type,
            found.c.weight,
        ),
        select(
            found.c.item_id, found.c.to_item_id, found.c.from_item_id, found.c.type, found.c.weight
        ),
    ).cte("edges")

    uuids = ARRAY(UUID(as_uuid=True))
    seeds = (
        public_nodes(session)
        .with_only_columns(
            Node.item_id.label("last"),
            cast(array([Node.item_id]), uuids).label("nodes"),
            cast(array([]), uuids).label("links"),
            cast(1, Float).label("weight"),
            false().label("bridged"),
        )
        .where(Node.item_id.in_(start_ids))
    )
    paths = seeds.cte("paths", recursive=True)
    is_bridge = edges.c.type == "bridges_to"
    weight = (paths.c.weight * edges.c.weight).label("weight")
    next_links = func.array_append(paths.c.links, edges.c.item_id, type_=uuids).label("links")
    # The limit is in a subquery, because Postgres refuses it in the recursive part itself.
    step = (
        select(
            edges.c.stop.label("last"),
            func.array_append(paths.c.nodes, edges.c.stop, type_=uuids).label("nodes"),
            next_links,
            weight,
            (paths.c.bridged | is_bridge).label("bridged"),
        )
        .join_from(paths, edges, edges.c.start == paths.c.last)
        .where(
            func.cardinality(paths.c.links) < hops,
            not_(edges.c.stop == any_(paths.c.nodes)),
            not_(paths.c.bridged & is_bridge),
        )
        .order_by(weight.desc(), func.cardinality(next_links), next_links)
        .limit(PATH_LIMIT)
        .subquery()
    )
    paths = paths.union_all(select(step))
    query = (
        select(paths.c.nodes, paths.c.links, paths.c.weight)
        .where(func.cardinality(paths.c.links) > 0)
        .order_by(paths.c.weight.desc(), func.cardinality(paths.c.links), paths.c.links)
        .limit(PATH_LIMIT)
    )
    return [Path(row.nodes, row.links, row.weight) for row in session.execute(query)]
