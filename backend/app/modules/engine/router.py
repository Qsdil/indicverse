"""Find the class of a question, and check the claims that a question assumes.

Patterns come first, because they need no LLM. A false premise needs evidence: a released claim
with a released `contradicts` link. A search miss is not evidence.
"""

import re
import uuid
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.modules.engine.models import AreaSetting
from app.modules.engine.select import check_query
from app.modules.knowledge.links import evidence_states, public_links
from app.modules.knowledge.models import Link, Node
from app.modules.knowledge.service import public_nodes
from app.modules.llm.client import LlmClient, LlmError, load_prompt
from app.modules.search.normalize import text_key

QueryClass = Literal[
    "fact",
    "list",
    "count",
    "sequence",
    "word_meaning",
    "multi_part",
    "multi_step",
    "verse_lookup",
    "false_premise",
    "summary",
    "interpretation",
    "computation",
]

_VERSE = re.compile(
    r"(?:\bbg\b|\bg[iī]t[aā]\b|गीता|\bverse\b|\bsh?loka\b|श्लोक)"
    # "I read a verse at 6:30" has a time.
    r"(?:(?!\bat\b)\D){0,20}?\d{1,3}\s*[.:]\s*\d{1,3}(?!\d|\s*(?:am\b|pm\b|बजे))"
    r"|(?:\bchapter\b|अध्याय)\s*\d{1,3}\D{0,10}?(?:\bverse\b|श्लोक)\s*\d{1,3}"
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# A fraction alone can be a date or "24/7".
_ARITHMETIC = re.compile(r"\d\s*[+*×÷^=]\s*\d|\d\s+-\s+\d|\bwhat is\s+\d+\s*/\s*\d+\s*(?:\?|$)")
_CALCULATE = re.compile(r"\b(?:calculate|compute|percent of|sum of|total of)\b|गणना|प्रतिशत")
_QUANTITY = re.compile(r"\bhow (?:much|many|long|far)\b|कितन")
# The sequence is important: the first pattern that agrees gives the class.
_PATTERNS: tuple[tuple[QueryClass, re.Pattern[str]], ...] = (
    ("word_meaning", re.compile(r"\bmeaning of\b|\bwhat does .+ mean\b|का अर्थ|का मतलब")),
    ("count", re.compile(r"\bhow (?:many|often)\b|कितन")),
    ("list", re.compile(r"^(?:list|name)\b|सूची")),
    ("sequence", re.compile(r"\bsteps\b|\bin what order\b|\bsequence\b|क्रम")),
    ("summary", re.compile(r"\bsummar|सारांश")),
)


@dataclass(frozen=True)
class Route:
    query_class: QueryClass
    by: Literal["pattern", "llm", "default"]

    @property
    def use_graph(self) -> bool:
        return self.query_class in ("multi_step", "multi_part")


class _LlmRoute(BaseModel):
    query_class: QueryClass


def _pattern(query: str) -> QueryClass | None:
    text = query.casefold().strip()
    if _VERSE.search(text):
        return "verse_lookup"
    # A daily problem can have numbers. So a computation also needs a question about a quantity.
    # Two numbers are usual in it. A rule of three has three numbers.
    numbers = len(_NUMBER.findall(text))
    if (
        _ARITHMETIC.search(text)
        or (numbers >= 2 and _CALCULATE.search(text))
        or (numbers >= 3 and _QUANTITY.search(text))
    ):
        return "computation"
    if text.count("?") >= 2:
        return "multi_part"
    return next((name for name, pattern in _PATTERNS if pattern.search(text)), None)


def route(query: str, llm: LlmClient | None) -> Route:
    """Give the class of the query. With no answer of an LLM, the class is interpretation."""
    check_query(query)
    found = _pattern(query)
    if found is not None:
        return Route(found, "pattern")
    if llm is None:
        return Route("interpretation", "default")
    try:
        reply = llm.complete_json(load_prompt("router"), {"query": query}, _LlmRoute)
    except LlmError:
        return Route("interpretation", "default")
    return Route(reply.query_class, "llm")


# These words do not change the meaning of a claim.
_FILLER = frozenset("a an the is are was were be do does that है हैं था थे थी".split())
# These words turn the meaning of a claim. text_key makes "t" from "n't".
_NEGATIONS = frozenset("not no never nor without t cannot नहीं न मत बिना".split())
# These words show that the writer does not say the claim.
_DOUBT = frozenset(
    "false wrong myth untrue incorrect lie doubt गलत ग़लत झूठ झूठा असत्य मिथ्या भ्रम".split()
)
# A shorter claim agrees with too many sentences.
MIN_CLAIM_WORDS = 3


@dataclass(frozen=True)
class PremiseFinding:
    claim: str
    # The item ids of the released claims that contradict the claim.
    contradicted_by: list[uuid.UUID]


def _words(text: str) -> list[str]:
    return [word for word in text_key(text).split() if word not in _FILLER]


def _says(words: list[str], node: Node) -> bool:
    """Tell if a sentence has the words of the claim together, in the same sequence.

    A word of doubt or a negation that is not in the claim gives no agreement.
    """
    for text in (node.label, node.data.get("what", {}).get("text", "")):
        claim = _words(text)
        size = len(claim)
        if size < MIN_CLAIM_WORDS:
            continue
        for start in range(len(words) - size + 1):
            others = words[:start] + words[start + size :]
            if words[start : start + size] == claim and not (_NEGATIONS | _DOUBT) & set(others):
                return True
    return False


def check_premise(session: Session, claims: list[str]) -> list[PremiseFinding]:
    """Give the claims that a released claim contradicts. Give nothing for a search miss.

    The released claim is evidence only if its own evidence is complete.
    """
    for text in claims:
        check_query(text)
    links = session.execute(public_links(session).where(Link.type == "contradicts")).scalars().all()
    if not links:
        return []
    ends = {end for link in links for end in (link.from_item_id, link.to_item_id)}
    query = (
        public_nodes(session)
        .join(AreaSetting, AreaSetting.area == Node.area)
        .where(Node.type == "claim", Node.item_id.in_(ends), AreaSetting.public.is_(True))
    )
    nodes = {node.item_id: node for node in session.execute(query).scalars()}
    states = evidence_states(session, nodes.values())
    pairs = [
        (nodes[link.from_item_id], nodes[link.to_item_id])
        for link in links
        if link.from_item_id in nodes and link.to_item_id in nodes
    ]
    findings = []
    for text in claims:
        words = _words(text)
        against: set[uuid.UUID] = set()
        for first, second in pairs:
            said = _says(words, first), _says(words, second)
            # A sentence that agrees with both claims gives no decision.
            if said[0] != said[1]:
                other = second if said[0] else first
                if states[other.item_id] == "complete":
                    against.add(other.item_id)
        if against:
            findings.append(PremiseFinding(text, sorted(against)))
    return findings
