"""Select the candidate rules of a question. A candidate is not an answer.

Four sources give one list each: the words of the rule, the embedding of the rule, the passages
that agree with the question, and the graph walk. Reciprocal rank fusion joins the lists. The
word match needs no embedding service. The number of queries does not depend on the number of rules.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from itertools import chain
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import String, any_, func, literal, literal_column, select
from sqlalchemy.dialects.postgresql import ARRAY, UUID, distinct_on
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.engine.models import AreaSetting
from app.modules.graph.walk import walk
from app.modules.knowledge.links import evidence_states
from app.modules.knowledge.models import ACTIVE_STATUSES, Node, NodeEmbedding
from app.modules.knowledge.service import public_nodes
from app.modules.knowledge.types import is_storable, rule_facts
from app.modules.quote.params import AdaptParam
from app.modules.releases.service import public_passages, public_translations
from app.modules.search.embed import Embedder, EmbedError, get_embedder
from app.modules.search.normalize import text_key
from app.modules.texts.models import Passage, Translation

MAX_QUERY = 2000
MAX_WORDS = 100
# The word "angry" has this trigram similarity with "anger".
WORD_SIMILARITY = 0.5
# A passage has many words, so a near word is less sure. For example, "shout" is 0.5 near to it.
PASSAGE_SIMILARITY = 0.6
# A nearest vector is not always near. A lower similarity gives no candidate. Not yet calibrated.
EMBED_SIMILARITY = 0.5
# The maximum number of passages of one source.
PASSAGE_LIMIT = 10
# The constant of reciprocal rank fusion.
RRF_K = 60

# A personal rule has no release. The Rule Forge gives the status "approved" (Ruling K19).
PERSONAL_STATUSES = ("approved", *ACTIVE_STATUSES)

Reason = Literal["text", "embedding", "passage", "graph"]
RuleLink = Literal["exception_to", "contradicts"]
# The weight of each source in adapt_params. A passage match is a text match of the rule source.
WEIGHTS: dict[Reason, str] = {
    "text": "rank.text",
    "embedding": "rank.embed",
    "passage": "rank.text",
    "graph": "rank.graph",
}
# These words are in most questions. They do not tell the subject.
STOP_WORDS = frozenset(
    """a about after all also always am an and any are as at be because been before being but by
    can could did do does doing done for from get gets got had has have having he her him his how
    if in into is it its just like may me might more most much must my myself never no not now of
    off often on one only or other our out over own she should so some such than that the their
    them then there these they thing things this those to too up us very was way we were what when
    where which while who whom why will with without would you your stated feel feels make makes
    want wants need needs know
    है हैं था थी थे हो होता होती होते हूँ हूं का के की को से में पर और या भी तो ही जो कि यह ये
    वह वे इस उस मैं मुझे मेरा मेरी मेरे हम हमें हमारा आप अपना अपनी अपने क्या कैसे क्यों कब
    कहाँ कौन कोई कुछ बहुत नहीं न मत लिए साथ बाद जब तक अगर लेकिन कर करें करना करता करती करते
    रहा रही रहे गया गई गए जाता जाती जाते चाहिए सकता सकती सकते आदत""".split()
)


class LoadedBy(BaseModel):
    """The released link through which a rule came into an answer. The search did not find it."""

    link: RuleLink
    # The code of the rule at the other end of the link.
    rule: str


@dataclass(frozen=True)
class Candidate:
    item_id: uuid.UUID
    version: int
    score: float
    # The sources of the match, in the sequence of WEIGHTS. A loaded rule has no source.
    reasons: list[str]
    # The facts that the rule uses, in the form of needed_facts of the rule data.
    needed_facts: list[str | dict[str, Any]] = field(default_factory=list)
    # None: the search found the rule.
    loaded_by: LoadedBy | None = None


@dataclass(frozen=True)
class Selection:
    """The candidates, best first. embedding_ok is False if the embedding service failed."""

    candidates: list[Candidate]
    embedding_ok: bool
    # Each rule version that can be in an answer to the user, by item_id.
    rules: dict[uuid.UUID, Node] = field(default_factory=dict)


def check_query(query: str) -> None:
    """Raise AppError if the query is too long or cannot be stored."""
    if len(query) > MAX_QUERY or not is_storable(query):
        raise AppError(422, "invalid_query", f"Give a text of at most {MAX_QUERY} characters.")


def _words(query: str) -> list[str]:
    """Give the words of the query that can tell the subject."""
    words = (
        word
        for word in text_key(query).split()
        # A Hindi word of two letters, for example "मन", tells a subject.
        if word not in STOP_WORDS and len(word) >= (3 if word.isascii() else 2)
    )
    return list(dict.fromkeys(words))[:MAX_WORDS]


def eligible_rules(session: Session, user_id: uuid.UUID | None) -> dict[uuid.UUID, Node]:
    """Give the rule versions that can be a candidate for the user, by item_id."""
    shared = (
        public_nodes(session)
        .join(AreaSetting, AreaSetting.area == Node.area)
        .where(Node.type == "rule", AreaSetting.public.is_(True))
    )
    rules = list(session.execute(shared).scalars())
    if user_id is not None:
        # A personal rule has no release. Its newest version that is not a draft applies.
        personal = (
            select(Node)
            .where(Node.type == "rule", Node.library == "personal", Node.owner_id == user_id)
            .where(Node.status != "draft")
            .ext(distinct_on(Node.item_id))
            .order_by(Node.item_id, Node.version.desc())
        )
        rules += [
            row for row in session.execute(personal).scalars() if row.status in PERSONAL_STATUSES
        ]
    states = evidence_states(session, rules)
    return {row.item_id: row for row in rules if states[row.item_id] == "complete"}


def make_candidate(
    rule: Node, score: float, reasons: list[str], loaded_by: LoadedBy | None = None
) -> Candidate:
    needed = [
        name if fact is None else fact.model_dump() for name, fact in rule_facts(rule.data).items()
    ]
    return Candidate(rule.item_id, rule.version, score, reasons, needed, loaded_by)


def _word_matches(
    base: Any, key: Any, item: Any, words: list[str], limit: int, least: float = WORD_SIMILARITY
) -> Any:
    """Select the items whose key has a word that is near to a word of the query.

    The best come first: by the sum of the similarity of each query word.
    """
    wanted = func.unnest(literal(words, ARRAY(String))).table_valued("word").render_derived()
    near = func.sum(func.word_similarity(wanted.c.word, key))
    return (
        base.with_only_columns(item)
        # The operator <% uses the trigram index.
        .join(wanted, wanted.c.word.op("<%")(key))
        .where(func.word_similarity(wanted.c.word, key) >= least)
        .group_by(item)
        .order_by(near.desc(), item)
        .limit(limit)
    )


def cited_passages(rule: Node) -> set[uuid.UUID]:
    """Give the passages of the lines and of the evidence groups of a rule or a claim."""
    groups = rule.data.get("evidence_groups", [])
    found = [passage for group in groups for passage in group]
    found += [
        line["passage_item_id"]
        for line in rule.data.values()
        if isinstance(line, dict) and line.get("passage_item_id")
    ]
    return set(map(uuid.UUID, found))


def _supported(rules: Iterable[Node], passages: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Give the rules that cite one of the passages. The rule of the best passage comes first."""
    rank = {passage: number for number, passage in enumerate(passages)}
    found = [
        (min(rank[p] for p in cited), rule.code, rule.item_id)
        for rule in rules
        if (cited := cited_passages(rule) & rank.keys())
    ]
    return [item_id for _, _, item_id in sorted(found)]


def _nearest(base: Any, column: Any, item: Any, vector: list[float], limit: int) -> Any:
    distance = column.cosine_distance(vector)
    return (
        base.with_only_columns(item)
        .where(distance <= 1 - EMBED_SIMILARITY)
        .order_by(distance, item)
        .limit(limit)
    )


def _allow_near_words(session: Session) -> None:
    """Set the limit of the operator <%. The value is only for this transaction."""
    session.execute(
        select(func.set_config("pg_trgm.word_similarity_threshold", str(WORD_SIMILARITY), True))
    )


def _embed(query: str, embedder: Embedder | None) -> tuple[list[float] | None, bool]:
    """Give the embedding of the query. Tell also if the embedding service did not fail."""
    if not query.strip():
        return None, True
    try:
        return (embedder or get_embedder()).embed([query])[0], True
    except EmbedError:
        return None, False


def _passage_lists(
    session: Session, words: list[str], vector: list[float] | None
) -> list[list[uuid.UUID]]:
    """Give the public passages that agree with a query. Each source gives a list, best first."""
    found = []
    if words:
        _allow_near_words(session)
        translated = _word_matches(
            public_translations(session),
            Translation.key_norm,
            Translation.passage_item_id,
            words,
            PASSAGE_LIMIT,
            PASSAGE_SIMILARITY,
        )
        found.append(list(session.execute(translated).scalars()))
    if vector is not None:
        for model, base, item in (
            (Passage, public_passages(session), Passage.item_id),
            (Translation, public_translations(session), Translation.passage_item_id),
        ):
            near = _nearest(base, model.embedding, item, vector, PASSAGE_LIMIT)
            found.append(list(session.execute(near).scalars()))
    return found


def search_passages(
    session: Session, query: str, embedder: Embedder | None, limit: int
) -> tuple[list[uuid.UUID], bool]:
    """Give the best public passages of a plain search. It uses the passage search of the engine.

    The flag is False if the embedding service failed.
    """
    vector, embedding_ok = _embed(query, embedder)
    scores: dict[uuid.UUID, float] = {}
    for found in _passage_lists(session, _words(query), vector):
        for rank, item_id in enumerate(found, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + 1 / (RRF_K + rank)
    best = sorted(scores, key=lambda item_id: (-scores[item_id], item_id))
    return best[:limit], embedding_ok


def select_rules(
    session: Session,
    query: str,
    facts: dict[str, Any],
    *,
    user_id: uuid.UUID | None,
    use_graph: bool,
    limit: int = 20,
    embedder: Embedder | None = None,
) -> Selection:
    """Give the candidate rules of the query.

    A shared rule must be public, in a public area, and have complete evidence. A personal rule
    must be of user_id and have complete evidence. The facts do not change the selection: the
    conditions of each rule examine them.
    """
    check_query(query)
    rules = eligible_rules(session, user_id)
    if not rules:
        return Selection([], True)
    ids = Node.id == any_(literal([r.id for r in rules.values()], ARRAY(UUID(as_uuid=True))))
    ranked: dict[Reason, list[uuid.UUID]] = {}

    words = _words(query)
    if words:
        _allow_near_words(session)
        matched = _word_matches(
            # The index has only the rules. The type condition lets the database use it.
            select(Node).where(ids, Node.type == "rule"),
            literal_column("nodes.search_key"),
            Node.item_id,
            words,
            limit,
        )
        ranked["text"] = list(session.execute(matched).scalars())

    vector, embedding_ok = _embed(query, embedder)
    if vector is not None:
        embedded = select(Node).join(
            NodeEmbedding,
            (NodeEmbedding.node_item_id == Node.item_id) & (NodeEmbedding.version == Node.version),
        )
        nearest = _nearest(
            embedded.where(ids), NodeEmbedding.embedding, Node.item_id, vector, limit
        )
        ranked["embedding"] = list(session.execute(nearest).scalars())

    passages = chain.from_iterable(_passage_lists(session, words, vector))
    ranked["passage"] = _supported(rules.values(), list(dict.fromkeys(passages)))[:limit]

    start = {item_id for found in ranked.values() for item_id in found}
    if use_graph and start:
        ends = (path.nodes[-1] for path in walk(session, start))
        ranked["graph"] = list(dict.fromkeys(end for end in ends if end in rules))[:limit]

    weights = dict(
        session.execute(
            select(AdaptParam.name, AdaptParam.value).where(AdaptParam.name.like("rank.%"))
        ).all()
    )
    scores: dict[uuid.UUID, float] = {}
    reasons: dict[uuid.UUID, list[str]] = {}
    for reason, name in WEIGHTS.items():
        for rank, item_id in enumerate(ranked.get(reason, []), start=1):
            scores[item_id] = scores.get(item_id, 0.0) + weights.get(name, 1.0) / (RRF_K + rank)
            reasons.setdefault(item_id, []).append(reason)
    best = sorted(scores, key=lambda item_id: (-scores[item_id], rules[item_id].code))[:limit]
    candidates = [
        make_candidate(rules[item_id], scores[item_id], reasons[item_id]) for item_id in best
    ]
    return Selection(candidates, embedding_ok, rules)
