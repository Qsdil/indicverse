"""The optional read-only copy of the public graph in Neo4j. PostgreSQL has the master record.

The copy has only the items of public_nodes and public_links: `released`, and also `stale`, because
a stale item stays in the answers (Rulings K1 and K71). As in an answer, a line of a passage that is
not public has the text "reference removed" (Ruling K70). The sender does not use the content
of an outbox row: it reads the item again. So each write gives the current state, and a repeat
gives the same copy.
"""

import threading
import uuid
from collections.abc import Collection, Sequence
from functools import lru_cache
from typing import Any

from neo4j import Driver, GraphDatabase, unit_of_work
from sqlalchemy import Select, any_, func, literal, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.audit.service import canonical_json
from app.modules.engine.resolve import REFERENCE_REMOVED
from app.modules.graph import outbox
from app.modules.knowledge.links import public_links
from app.modules.knowledge.models import Link, Node
from app.modules.knowledge.service import public_nodes
from app.modules.knowledge.types import item_lines, map_lines
from app.modules.releases.service import public_passages
from app.modules.texts.models import Passage

# The number of outbox rows of one call, and of items in one statement.
BATCH = 500
# The fixed key of the lock. Only one sender writes to the copy at a time.
LOCK_KEY = 7_406_201_015
# The time limit in seconds for a connection. A silent server must not stop the worker.
TIMEOUT = 5
# The time limits in seconds for all the statements of one call.
WRITE_SECONDS = 60
REBUILD_SECONDS = 600

SCHEMA = (
    "CREATE CONSTRAINT item_id IF NOT EXISTS FOR (n:Item) REQUIRE n.item_id IS UNIQUE",
    "CREATE INDEX link_item_id IF NOT EXISTS FOR ()-[r:LINK]-() ON (r.item_id)",
)
CLEAR = "MATCH (n) DETACH DELETE n"
DELETE_NODES = "UNWIND $rows AS id MATCH (n:Item {item_id: id}) DETACH DELETE n"
SET_NODES = "UNWIND $rows AS row MERGE (n:Item {item_id: row.item_id}) SET n = row"
DELETE_LINKS = "UNWIND $rows AS id MATCH ()-[r:LINK {item_id: id}]->() DELETE r"
SET_LINKS = (
    "UNWIND $rows AS row"
    " MATCH (a:Item {item_id: row.from_item_id}), (b:Item {item_id: row.to_item_id})"
    " MERGE (a)-[r:LINK {item_id: row.item_id}]->(b) SET r = row"
)

type Statement = tuple[str, Sequence[Any]]


@lru_cache(maxsize=1)
def _driver(url: str, password: str) -> Driver:
    return GraphDatabase.driver(
        url,
        auth=("neo4j", password),
        connection_timeout=TIMEOUT,
        connection_acquisition_timeout=2 * TIMEOUT,
        max_transaction_retry_time=TIMEOUT,
        # Without this, the driver logs a notice for each statement of SCHEMA.
        notifications_min_severity="OFF",
    )


def get_driver() -> Driver | None:
    """Give the driver, or None if the copy is off. The driver connects at its first use."""
    settings = get_settings()
    if not settings.neo4j_url:
        return None
    return _driver(settings.neo4j_url, settings.neo4j_password)


def _any(ids: Collection[uuid.UUID]) -> Any:
    # One array parameter. With IN, each id is one parameter, and Postgres accepts 65,535.
    return any_(literal(list(ids), ARRAY(UUID(as_uuid=True))))


def _nodes(session: Session, query: Select[Node]) -> list[dict[str, Any]]:
    """Give the items for the copy, with no words of a passage that is not public."""
    rows = session.execute(query.execution_options(populate_existing=True)).scalars().all()
    lines = [line for row in rows for line in item_lines(row.data).values()]
    cited = {uuid.UUID(line["passage_item_id"]) for line in lines if line.get("passage_item_id")}
    passages = public_passages(session).where(Passage.item_id == _any(cited))
    public = set(session.execute(passages.with_only_columns(Passage.item_id)).scalars())
    return [_node(row, {str(item_id) for item_id in cited - public}) for row in rows]


def _node(row: Node, removed: Collection[str]) -> dict[str, Any]:
    def shown(_: str, line: dict[str, Any]) -> dict[str, Any]:
        return (
            {**line, "text": REFERENCE_REMOVED} if line.get("passage_item_id") in removed else line
        )

    data = map_lines(row.data, shown)
    return {
        "item_id": str(row.item_id),
        "version": row.version,
        "type": row.type,
        "code": row.code,
        "label": row.label,
        "area": row.area,
        "status": row.status,
        # A property of Neo4j cannot hold an object.
        "data": canonical_json(data),
    }


def _link(row: Link) -> dict[str, Any]:
    return {
        "item_id": str(row.item_id),
        "version": row.version,
        "type": row.type,
        "from_item_id": str(row.from_item_id),
        "to_item_id": str(row.to_item_id),
        "weight": row.weight,
        "origin_source": row.origin_source,
        "origin_version": row.origin_version,
        "status": row.status,
    }


def _lock(session: Session) -> None:
    session.execute(select(func.pg_advisory_xact_lock(LOCK_KEY)))


# The thread of the last write.
_writer: threading.Thread | None = None


def _write(driver: Driver, statements: Sequence[Statement], limit: float) -> None:
    """Run the statements in one transaction. A reader sees all the changes or none.

    The driver has no time limit for an answer of the server. So the write has its own thread, and
    this function raises TimeoutError after `limit` seconds. A new write does not start before the
    old one ends, because the old one could overwrite the new state.
    """
    global _writer
    if _writer is not None and _writer.is_alive():
        raise TimeoutError("The write before this one did not end.")
    errors: list[Exception] = []

    def run() -> None:
        try:
            _run(driver, statements, limit)
        except Exception as error:
            errors.append(error)

    _writer = threading.Thread(target=run, name="neo4j-write", daemon=True)
    _writer.start()
    _writer.join(limit)
    if _writer.is_alive():
        raise TimeoutError("Neo4j does not answer.")
    if errors:
        raise errors[0]


def _run(driver: Driver, statements: Sequence[Statement], limit: float) -> None:
    # The server also stops the transaction after this time.
    @unit_of_work(timeout=limit)
    def work(transaction: Any) -> None:
        for query, rows in statements:
            for start in range(0, len(rows) or 1, BATCH):
                transaction.run(query, rows=rows[start : start + BATCH])

    with driver.session() as session:
        for statement in SCHEMA:
            session.run(statement)
        session.execute_write(work)


def sync_outbox(session: Session, driver: Driver | None) -> int:
    """Send the oldest changes to the copy. Give the number of rows. The caller commits.

    An error of Neo4j leaves the rows for the next call. With no driver, the copy is off, and the
    function deletes the old rows (Ruling K69). The next start of the copy needs `rebuild`.
    """
    if driver is None:
        outbox.delete_all_old(session)
        return 0
    _lock(session)
    outbox.delete_old(session)
    rows = outbox.pending(session, BATCH)
    if not rows:
        return 0
    node_ids = {row.item_id for row in rows if row.kind == "node"}
    link_ids = {row.item_id for row in rows if row.kind == "link"}
    # A link is public only if its two items are public. So a change of an item changes its links.
    touching = select(Link.item_id).where(
        or_(Link.from_item_id == _any(node_ids), Link.to_item_id == _any(node_ids))
    )
    link_ids |= set(session.execute(touching).scalars())

    nodes = _nodes(session, public_nodes(session).where(Node.item_id == _any(node_ids)))
    links = session.execute(
        public_links(session)
        .where(Link.item_id == _any(link_ids))
        .execution_options(populate_existing=True)
    ).scalars()
    gone = sorted({str(item_id) for item_id in node_ids} - {node["item_id"] for node in nodes})
    _write(
        driver,
        [
            (DELETE_LINKS, sorted(str(item_id) for item_id in link_ids)),
            (DELETE_NODES, gone),
            (SET_NODES, nodes),
            (SET_LINKS, [_link(row) for row in links]),
        ],
        WRITE_SECONDS,
    )
    outbox.mark_done(session, rows)
    return len(rows)


def rebuild(session: Session, driver: Driver) -> tuple[int, int]:
    """Clear the copy and send all the public items. Give the numbers of nodes and links.

    The caller commits.
    """
    _lock(session)
    # First mark the rows. A change that comes after this has a row that waits.
    outbox.mark_all_done(session)
    node_rows = _nodes(session, public_nodes(session))
    links = session.execute(public_links(session).execution_options(populate_existing=True))
    link_rows = [_link(row) for row in links.scalars()]
    statements = [(CLEAR, []), (SET_NODES, node_rows), (SET_LINKS, link_rows)]
    _write(driver, statements, REBUILD_SECONDS)
    return len(node_rows), len(link_rows)
