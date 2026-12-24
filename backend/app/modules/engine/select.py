"""Select the candidate rules of a question. A candidate is not an answer.

Five sources give one list each: the words of the rule, the embedding of the rule, the passages
that agree with the question, the approved everyday questions of the rule, and the graph walk.
Reciprocal rank fusion joins the lists. The word match needs no embedding service. The number of
queries does not depend on the number of rules.
"""

import uuid
from collections.abc import Callable, Collection, Iterable, Sequence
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
from app.modules.knowledge.types import is_storable, item_lines, rule_facts
from app.modules.questions.models import QuestionSet, RuleQuestion
from app.modules.quote.params import AdaptParam
from app.modules.register.models import Edition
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

Reason = Literal["text", "embedding", "passage", "question", "graph"]
RuleLink = Literal["exception_to", "contradicts"]
# The weight of each source in adapt_params. A passage match is a text match of the rule source.
WEIGHTS: dict[Reason, str] = {
    "text": "rank.text",
    "embedding": "rank.embed",
    "passage": "rank.text",
    "question": "rank.question",
    "graph": "rank.graph",
}
# These words are in most questions. They do not tell the subject. A question about a dose must not
# find a procedure for a different medicine only by the word "dose" or "take".
STOP_WORDS = frozenset(
    """a about after all also always am an and any are as at be because been before being but by
    can could did do does doing done for from get gets got had has have having he her him his how
    if in into is it its just like may me might more most much must my myself never no not now of
    off often on one only or other our out over own she should so some such than that the their
    them then there these they thing things this those to too up us very was way we were what when
    where which while who whom why will with without would you your stated feel feels make makes
    want wants need needs know
    take takes taking took dose doses dosage tablet tablets pill pills cure cures cured
    है हैं था थी थे हो होता होती होते हूँ हूं का के की को से में पर और या भी तो ही जो कि यह ये
    वह वे इस उस मैं मुझे मेरा मेरी मेरे हम हमें हमारा आप अपना अपनी अपने क्या कैसे क्यों कब
    कहाँ कौन कोई कुछ बहुत नहीं न मत लिए साथ बाद जब तक अगर लेकिन कर करें करना करता करती करते
    रहा रही रहे गया गई गए जाता जाती जाते चाहिए सकता सकती सकते आदत
    लेना लेनी लेने लूँ लूं खुराक मात्रा गोली गोलियां गोलियाँ इलाज उपचार""".split()
)

# A caution of a procedure usually has one of these words. So they do not tell the subject of a
# dose question. For a different question, they do.
MEDICINE_WORDS = frozenset(
    """medicine medicines medication medications drug drugs
    दवा दवाई दवाइयां दवाइयाँ दवाएं दवाएँ दवाओं औषधि औषधियां औषधियाँ
    dawa dawai dawaiyan dava davai davaiyan goli goliyan khurak""".split()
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


def _words(query: str, ignored: frozenset[str] = frozenset()) -> list[str]:
    """Give the words of the query that can tell the subject."""
    words = (
        word
        for word in text_key(query).split()
        # A Hindi word of two letters, for example "मन", tells a subject.
        if word not in STOP_WORDS
        and word not in ignored
        and len(word) >= (3 if word.isascii() else 2)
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
    base: Any,
    key: Any,
    item: Any,
    words: list[str],
    limit: int,
    least: float = WORD_SIMILARITY,
    count: int = 1,
) -> Any:
    """Select the items whose key has words that are near to `count` or more words of the query.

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
        .having(func.count() >= count)
        .order_by(near.desc(), item)
        .limit(limit)
    )


def cited_passages(rule: Node) -> set[uuid.UUID]:
    """Give the passages of the lines and of the evidence groups of a rule or a claim."""
    groups = rule.data.get("evidence_groups", [])
    found = [passage for group in groups for passage in group]
    found += [
        line["passage_item_id"]
        for line in item_lines(rule.data).values()
        if line.get("passage_item_id")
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
    session: Session,
    words: list[str],
    vector: list[float] | None,
    limit: int = PASSAGE_LIMIT,
    only: Any = None,
) -> list[list[uuid.UUID]]:
    """Give the public passages that agree with a query. Each source gives a list, best first.

    `only` selects the item ids of the passages that the search can use. None: all of them.
    """

    def permitted(base: Any, item: Any) -> Any:
        return base if only is None else base.where(item.in_(only))

    found = []
    if words:
        _allow_near_words(session)
        translated = _word_matches(
            permitted(public_translations(session), Translation.passage_item_id),
            Translation.key_norm,
            Translation.passage_item_id,
            words,
            limit,
            PASSAGE_SIMILARITY,
        )
        found.append(list(session.execute(translated).scalars()))
    if vector is not None:
        for model, base, item in (
            (Passage, public_passages(session), Passage.item_id),
            (Translation, public_translations(session), Translation.passage_item_id),
        ):
            near = _nearest(permitted(base, item), model.embedding, item, vector, limit)
            found.append(list(session.execute(near).scalars()))
    return found


def _question_matches(
    session: Session,
    rules: dict[uuid.UUID, Node],
    words: list[str],
    vector: list[float] | None,
    limit: int,
) -> list[uuid.UUID]:
    """Give the rules with an approved everyday question that agrees with the query, best first.

    Only the newest approved questions for the active version of a rule count.
    """
    newest = session.execute(
        select(QuestionSet.id, QuestionSet.item_id, QuestionSet.rule_version)
        .where(QuestionSet.status == "approved")
        .ext(distinct_on(QuestionSet.item_id))
        .order_by(QuestionSet.item_id, QuestionSet.version.desc())
    ).all()
    rule_of = {
        set_id: item_id
        for set_id, item_id, version in newest
        if item_id in rules and rules[item_id].version == version
    }
    if not rule_of:
        return []
    base = select(RuleQuestion).where(
        RuleQuestion.set_id == any_(literal(list(rule_of), ARRAY(UUID(as_uuid=True))))
    )
    lists = []
    if words:
        _allow_near_words(session)
        # A question tells a situation, so one equal word, for example "boss", is not sufficient.
        matched = _word_matches(
            base, RuleQuestion.key, RuleQuestion.id, words, limit, count=min(2, len(words))
        )
        lists.append(list(session.execute(matched).scalars()))
    if vector is not None:
        near = _nearest(base, RuleQuestion.embedding, RuleQuestion.id, vector, limit)
        lists.append(list(session.execute(near).scalars()))
    found = _joined(lists)
    query = select(RuleQuestion.id, RuleQuestion.set_id).where(RuleQuestion.id.in_(found))
    set_of = dict(session.execute(query).all())
    return list(dict.fromkeys(rule_of[set_of[question]] for question in found))


def _joined(lists: Iterable[Sequence[uuid.UUID]]) -> list[uuid.UUID]:
    """Join the lists with reciprocal rank fusion, best first."""
    scores: dict[uuid.UUID, float] = {}
    for found in lists:
        for rank, item_id in enumerate(found, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + 1 / (RRF_K + rank)
    return sorted(scores, key=lambda item_id: (-scores[item_id], item_id))


def similar_items(
    session: Session,
    texts: Sequence[str],
    translations: Sequence[str],
    embedder: Embedder | None,
    source_id: uuid.UUID,
    *,
    collect: int,
) -> list[tuple[Node, uuid.UUID]]:
    """Give the claims and rules of other books that are similar to some verses, best first.

    The first step collects `collect` public verses of other books that an approved or a released
    shared item cites, with the words of the translations and with the embeddings of the texts and
    of the translations. The second step puts the items in the sequence of their best verse. Each
    item has this verse. If the embedding service fails, only the words count.
    """
    nodes = session.execute(
        select(Node)
        .where(
            Node.type.in_(("claim", "rule")),
            Node.library == "shared",
            Node.status.in_(PERSONAL_STATUSES),
        )
        .ext(distinct_on(Node.item_id))
        .order_by(Node.item_id, Node.version.desc())
    ).scalars()
    cited = [(node, cited_passages(node)) for node in nodes]
    all_cited = list({verse for _, verses in cited for verse in verses})
    editions = select(Edition.id).where(Edition.source_id != source_id)
    only = (
        select(Passage.item_id)
        .where(
            Passage.edition_id.in_(editions),
            # One array parameter. With IN, each id is one parameter.
            Passage.item_id == any_(literal(all_cited, ARRAY(UUID(as_uuid=True)))),
        )
        .correlate(None)
    )
    lists = _passage_lists(session, _words(" ".join(translations)), None, collect, only)
    for text in (" ".join(texts), " ".join(translations)):
        vector, _ = _embed(text, embedder)
        lists += _passage_lists(session, [], vector, collect, only)
    rank = {item_id: number for number, item_id in enumerate(_joined(lists)[:collect])}
    found = [
        (min(near, key=lambda verse: rank[verse]), node)
        for node, verses in cited
        if (near := verses & rank.keys())
    ]
    found.sort(key=lambda pair: (rank[pair[0]], pair[1].code))
    return [(node, verse) for verse, node in found]


def search_passages(
    session: Session, query: str, embedder: Embedder | None, limit: int
) -> tuple[list[uuid.UUID], bool]:
    """Give the best public passages of a plain search. It uses the passage search of the engine.

    The flag is False if the embedding service failed.
    """
    vector, embedding_ok = _embed(query, embedder)
    return _joined(_passage_lists(session, _words(query), vector))[:limit], embedding_ok


def select_rules(
    session: Session,
    query: str,
    facts: dict[str, Any],
    *,
    user_id: uuid.UUID | None,
    use_graph: bool,
    limit: int = 20,
    embedder: Embedder | None = None,
    permitted: Callable[[Collection[Node]], set[uuid.UUID]] | None = None,
    ignored: frozenset[str] = frozenset(),
    use_questions: bool = True,
) -> Selection:
    """Give the candidate rules of the query.

    A shared rule must be public, in a public area, and have complete evidence. A personal rule
    must be of user_id and have complete evidence. The facts do not change the selection: the
    conditions of each rule examine them.

    Only a rule that `permitted` gives is a candidate, and the others do not use a place of the
    limit. `Selection.rules` has all the rules. The search does not use the words of `ignored`.
    A query with ignored words is about a dose. Then only the rule itself can match, and not its
    everyday questions (Rulings K94 to K100). `use_questions` False also stops the questions.
    """
    check_query(query)
    eligible = eligible_rules(session, user_id)
    rules = eligible
    if permitted is not None:
        allowed = permitted(eligible.values())
        rules = {item_id: rule for item_id, rule in eligible.items() if item_id in allowed}
    if not rules:
        return Selection([], True, eligible)
    ids = Node.id == any_(literal([r.id for r in rules.values()], ARRAY(UUID(as_uuid=True))))
    ranked: dict[Reason, list[uuid.UUID]] = {}

    words = _words(query, ignored)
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

    weights = dict(
        session.execute(
            select(AdaptParam.name, AdaptParam.value).where(AdaptParam.name.like("rank.%"))
        ).all()
    )
    # The weight 0 switches this source off.
    if use_questions and not ignored and weights.get(WEIGHTS["question"], 1.0) > 0:
        ranked["question"] = _question_matches(session, rules, words, vector, limit)

    start = {item_id for found in ranked.values() for item_id in found}
    if use_graph and start:
        ends = (path.nodes[-1] for path in walk(session, start))
        ranked["graph"] = list(dict.fromkeys(end for end in ends if end in rules))[:limit]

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
    return Selection(candidates, embedding_ok, eligible)
