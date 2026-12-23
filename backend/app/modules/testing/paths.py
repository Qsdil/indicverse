"""The two comparison paths. They are only for the staff, to measure the engine.

No route gives their answers. `answer_paths` has no row for them, so the engine refuses them.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.modules.engine.select import search_passages
from app.modules.llm.client import LlmClient, load_prompt
from app.modules.releases.service import public_passages, public_translations
from app.modules.search.embed import Embedder
from app.modules.texts.models import Passage, Translation

PATHS = {"llm_alone", "rag", "engine"}
RAG_PASSAGES = 5


@dataclass(frozen=True)
class Compared:
    text: str
    # The references of the passages that the LLM got.
    passages: list[str] = field(default_factory=list)
    embedding_ok: bool = True


def llm_alone(query: str, language: str, llm: LlmClient) -> Compared:
    """Let the LLM answer with no source. Raise LlmError if it gives no answer."""
    data = {"query": query, "language": language}
    return Compared(llm.complete_text(load_prompt("llm_alone"), data))


def rag(
    session: Session, query: str, language: str, llm: LlmClient, embedder: Embedder | None
) -> Compared:
    """Give the best released passages of a plain search to the LLM."""
    found, embedding_ok = search_passages(session, query, embedder, RAG_PASSAGES)
    passages = _texts(session, found)
    data = {"query": query, "language": language, "passages": passages}
    text = llm.complete_text(load_prompt("rag"), data)
    return Compared(text, [passage["ref"] for passage in passages], embedding_ok)


def _texts(session: Session, item_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    """Give the text and one translation of each passage, in the same sequence."""
    passages = session.execute(public_passages(session).where(Passage.item_id.in_(item_ids)))
    by_id = {row.item_id: row for row in passages.scalars()}
    translations = dict(
        session.execute(
            public_translations(session)
            .with_only_columns(Translation.passage_item_id, Translation.text)
            .where(Translation.passage_item_id.in_(item_ids))
            .order_by(Translation.created_at.desc(), Translation.item_id)
        ).all()
    )
    return [
        {
            "ref": by_id[item_id].ref,
            "text": by_id[item_id].text_dev,
            "translation": translations.get(item_id),
        }
        for item_id in item_ids
    ]
