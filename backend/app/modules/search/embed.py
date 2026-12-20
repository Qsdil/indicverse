import hashlib
import logging
import math
import struct
import uuid
from typing import Any, Protocol

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.modules.search.normalize import text_key
from app.modules.texts.models import TEXT_MODELS, Passage, Translation, select_text

log = logging.getLogger(__name__)

DIMENSIONS = 1024
BATCH_SIZE = 16


class EmbedError(Exception):
    """The embedding service gave an error or a wrong answer."""


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _is_vector(values: list[Any]) -> bool:
    """Tell if the values are finite numbers, and not all zero. Zeros have no direction."""
    return all(type(v) in (int, float) and math.isfinite(v) for v in values) and any(values)


class OllamaEmbedder:
    def __init__(
        self, url: str, model: str, client: httpx.Client | None = None, timeout: float = 60
    ):
        self.url = url.rstrip("/")
        self.model = model
        self.client = client
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        body = {"model": self.model, "input": texts}
        try:
            if self.client is not None:
                response = self.client.post(f"{self.url}/api/embed", json=body)
            else:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(f"{self.url}/api/embed", json=body)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise EmbedError(f"The embedding service cannot be reached: {error}") from error
        if response.status_code != 200:
            raise EmbedError(f"The embedding service gave status {response.status_code}.")
        try:
            vectors = response.json()["embeddings"]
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


def get_embedder() -> Embedder:
    """Give the embedder from the settings. This is a FastAPI dependency."""
    settings = get_settings()
    return OllamaEmbedder(settings.ollama_url, settings.embed_model)


def _load(
    session: Session, item_type: str, item_id: str, version: int
) -> Passage | Translation | None:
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


def embed_items(session: Session, payload: dict[str, Any], embedder: Embedder) -> None:
    """Write the embedding of each listed item. Skip an item that is not found."""
    rows = []
    seen = set()
    for item_type, item_id, version in payload["items"]:
        if (item_type, item_id, version) in seen:
            continue
        seen.add((item_type, item_id, version))
        row = _load(session, item_type, item_id, version)
        if row is None:
            log.warning("Embed skipped: %s %s v%s not found", item_type, item_id, version)
            continue
        rows.append(row)
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start : start + BATCH_SIZE]
        texts = [r.text_dev if isinstance(r, Passage) else r.text for r in batch]
        for row, vector in zip(batch, embedder.embed(texts), strict=True):
            row.embedding = vector
        session.flush()
