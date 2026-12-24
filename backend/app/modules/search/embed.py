import hashlib
import json
import logging
import math
import ssl
import struct
import time
import uuid
from functools import lru_cache
from typing import Any, Protocol

import httpx
from sqlalchemy import select, tuple_, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.jobs.service import JobFailed
from app.modules.knowledge.models import Node, NodeEmbedding
from app.modules.knowledge.types import STEP_LINES
from app.modules.search.normalize import text_key
from app.modules.texts.models import TEXT_MODELS, Passage, PublicText, select_text

log = logging.getLogger(__name__)

DIMENSIONS = 1024
BATCH_SIZE = 16
# The time limit of the worker and of the commands for one batch.
WORKER_SECONDS = 60
# A slow computer can need some minutes to load the model. Ollama stops the load if the client
# goes away. This limit only prevents a program that waits with no end.
LOAD_SECONDS = 1800


# The model reads about 8000 tokens. A Hindi text has almost one token for each character.
NODE_TEXT_LIMIT = 6000


class EmbedError(Exception):
    """The embedding service gave an error or a wrong answer."""


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _is_vector(values: list[Any]) -> bool:
    """Tell if the values are finite numbers, and not all zero. Zeros have no direction."""
    return all(type(v) in (int, float) and math.isfinite(v) for v in values) and any(values)


@lru_cache
def _certificates() -> ssl.SSLContext:
    """Read the certificates one time. A new client reads them again, and this is slow."""
    return httpx.create_ssl_context()


class OllamaEmbedder:
    def __init__(
        self,
        url: str,
        model: str,
        client: httpx.Client | None = None,
        timeout: float = WORKER_SECONDS,
    ):
        self.url = url.rstrip("/")
        self.model = model
        self.client = client
        self.timeout = timeout

    def _post(self, client: httpx.Client, body: dict[str, Any]) -> tuple[int, bytes]:
        """Send the request. Stop when the answer is not complete after the time limit.

        The limit of httpx applies to each phase. The check between the parts of the answer gives
        a limit for the whole answer, with an error of one part.
        """
        deadline = time.monotonic() + self.timeout
        content = bytearray()
        with client.stream("POST", f"{self.url}/api/embed", json=body) as response:
            for part in response.iter_bytes():
                if time.monotonic() > deadline:
                    raise EmbedError("The embedding service did not answer in time.")
                content += part
            return response.status_code, bytes(content)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        body = {"model": self.model, "input": texts}
        try:
            if self.client is not None:
                status, content = self._post(self.client, body)
            else:
                with httpx.Client(timeout=self.timeout, verify=_certificates()) as client:
                    status, content = self._post(client, body)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise EmbedError(f"The embedding service cannot be reached: {error}") from error
        if status != 200:
            raise EmbedError(f"The embedding service gave status {status}.")
        try:
            vectors = json.loads(content)["embeddings"]
        except (ValueError, KeyError, TypeError) as error:
            raise EmbedError("The embedding answer has no embeddings.") from error
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise EmbedError("The embedding answer has a wrong number of vectors.")
        if any(not isinstance(v, list) or len(v) != DIMENSIONS for v in vectors):
            raise EmbedError(f"Each vector must have {DIMENSIONS} values.")
        if not all(map(_is_vector, vectors)):
            raise EmbedError("A vector has a value that is not a number, or only zeros.")
        return vectors


class FakeEmbedder:
    """Make a stable vector from the text. The same text gives the same vector."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    @staticmethod
    def _vector(text: str) -> list[float]:
        key = text_key(text)
        values: list[float] = []
        block = 0
        while len(values) < DIMENSIONS:
            digest = hashlib.sha256(f"{key}:{block}".encode()).digest()
            values.extend(n / 2**32 - 0.5 for (n,) in struct.iter_unpack(">I", digest))
            block += 1
        values = values[:DIMENSIONS]
        length = math.sqrt(sum(v * v for v in values))
        return [v / length for v in values]


def _ollama(timeout: float) -> OllamaEmbedder:
    settings = get_settings()
    return OllamaEmbedder(settings.ollama_url, settings.embed_model, timeout=timeout)


def get_embedder() -> Embedder:
    """Give the embedder of a public request. This is a FastAPI dependency."""
    return _ollama(get_settings().public_embed_seconds)


def get_worker_embedder() -> Embedder:
    """Give the embedder of the worker and of the commands. First call load_model."""
    return _ollama(WORKER_SECONDS)


def load_model() -> None:
    """Load the model into the memory of Ollama. If it is there, this needs only a moment."""
    _ollama(LOAD_SECONDS).embed(["test"])


def _load(session: Session, item_type: str, item_id: str, version: int) -> PublicText | None:
    model = TEXT_MODELS.get(item_type)
    if model is None:
        return None
    try:
        key = uuid.UUID(item_id)
    except ValueError:
        return None
    return session.execute(
        select_text(model).where(model.item_id == key, model.version == version)
    ).scalar_one_or_none()


def node_text(node: Node) -> str:
    """Give the label and the stated lines of a node. The search key has the same fields."""
    lines = [node.data.get(name) for name in ("what", "when", "condition", "do", "note", "purpose")]
    lines += node.data.get("materials", [])
    lines += [step[name] for step in node.data.get("steps", []) for name in STEP_LINES]
    stated = [line["text"] for line in lines if line and line["text"] != "Not stated"]
    return " ".join([node.label, *stated])[:NODE_TEXT_LIMIT]


def _vectors(nodes: list[Node], embedder: Embedder) -> list[list[float] | None]:
    """Give the vector of each node. None: the service works, but it refuses this node."""
    try:
        return [*embedder.embed([node_text(node) for node in nodes])]
    except EmbedError:
        # If the service does not work, this call raises the error, and the job runs again.
        embedder.embed(["test"])
    found: list[list[float] | None] = []
    for node in nodes:
        try:
            found += embedder.embed([node_text(node)])
        except EmbedError:
            found.append(None)
    return found


def _embed_nodes(session: Session, wanted: list[tuple[str, int]], embedder: Embedder) -> list[str]:
    """Write the embedding of each node version. A new run of the job writes it again.

    Give the codes of the nodes that the service refused.
    """
    rows = session.execute(
        select(Node).where(
            tuple_(Node.item_id, Node.version).in_([(uuid.UUID(i), v) for i, v in wanted])
        )
    ).scalars()
    nodes = list(rows)
    if len(nodes) != len(wanted):
        log.warning("Embed skipped: %s node versions not found", len(wanted) - len(nodes))
    refused = []
    for start in range(0, len(nodes), BATCH_SIZE):
        batch = nodes[start : start + BATCH_SIZE]
        for node, vector in zip(batch, _vectors(batch, embedder), strict=True):
            if vector is None:
                refused.append(node.code)
                continue
            # A purge can remove the content while the service works. The lock stops a new purge.
            there = select(Node.id).where(Node.id == node.id, Node.status != "purged")
            if session.execute(there.with_for_update(read=True)).first() is None:
                continue
            session.merge(
                NodeEmbedding(node_item_id=node.item_id, version=node.version, embedding=vector)
            )
        session.flush()
    return refused


def embed_items(session: Session, payload: dict[str, Any], embedder: Embedder) -> None:
    """Write the embedding of each listed item. Skip an item that is not found.

    If the service refuses a node, the other items get their embedding. Then the job fails.
    """
    rows = []
    nodes = []
    seen = set()
    for item_type, item_id, version in payload["items"]:
        if (item_type, item_id, version) in seen:
            continue
        seen.add((item_type, item_id, version))
        if item_type == "node":
            nodes.append((item_id, version))
            continue
        row = _load(session, item_type, item_id, version)
        if row is None:
            log.warning("Embed skipped: %s %s v%s not found", item_type, item_id, version)
            continue
        rows.append(row)
    refused = _embed_nodes(session, nodes, embedder) if nodes else []
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        texts = [r.text_dev if isinstance(r, Passage) else r.text for r in batch]
        for row, vector in zip(batch, embedder.embed(texts), strict=True):
            # A purge can remove the content while the service works.
            model = type(row)
            session.execute(
                update(model)
                .where(model.id == row.id, model.status != "purged")
                .values(embedding=vector)
            )
    if refused:
        raise JobFailed(f"The embedding service refused these items: {', '.join(refused)}")
