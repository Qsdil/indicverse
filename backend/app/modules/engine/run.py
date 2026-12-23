"""Connect the steps of an answer. The rule logic is in the other modules.

The steps are: the safety check of the query, the class of the query, the selection, the check of
each rule with its calculation, the groups of the schools, the words of the LLM, and the safety
check of the answer. The LLM is optional.
"""

import logging
import re
import uuid
from dataclasses import dataclass, replace

from pydantic import BaseModel
from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.modules.auth.models import User
from app.modules.engine.answers import (
    Answer,
    Decision,
    ItemRef,
    RuleCheck,
    SaidClaim,
    Statement,
    Verdict,
    build_answer,
    path_enabled,
    save_answer,
)
from app.modules.engine.apply import apply_rule
from app.modules.engine.explain import explain
from app.modules.engine.router import Route, check_premise, route
from app.modules.engine.select import Candidate, Selection, check_query, select_rules
from app.modules.engine.situation import (
    TEXT_FIELDS,
    AllowedFacts,
    FactQuestion,
    Facts,
    Language,
    create_situation,
    extract_facts,
    fact_question,
    good_facts,
    known_facts,
    missing_facts,
)
from app.modules.knowledge.links import public_links
from app.modules.knowledge.models import Link, LinkType, Node
from app.modules.knowledge.service import public_nodes
from app.modules.knowledge.types import NOT_STATED, merge_facts, rule_facts
from app.modules.llm.client import LlmClient, StopAfterFailure
from app.modules.safety.service import (
    MAX_TEXT,
    SafetyResult,
    care_message,
    check_text,
    support_line,
)
from app.modules.search.embed import Embedder

log = logging.getLogger(__name__)

ENGINE = "engine"
_SENTENCE = re.compile(r"[^.!?।॥\n]+[.!?।॥]?")


@dataclass(frozen=True)
class Problem:
    """A query with the facts that the user confirmed."""

    query: str
    language: Language
    facts: Facts
    situation_id: uuid.UUID | None = None


class Asked(BaseModel):
    """The first step: the facts to confirm. A blocked query has an answer and no situation."""

    situation_id: uuid.UUID | None = None
    language: Language
    facts: Facts = Facts()
    # The form of each fact in facts.values, so that the user can change it.
    known: list[FactQuestion] = []
    # The facts that a candidate rule needs.
    questions: list[FactQuestion] = []
    support: str
    care: bool = False
    care_message: str | None = None
    # False: the user must write the facts.
    llm_available: bool = False
    answer: Answer | None = None


def check_texts(session: Session, texts: list[str], client: LlmClient | None) -> SafetyResult:
    """Examine some texts. One check has a maximum length, so long texts need some checks."""
    parts = [""]
    for text in texts:
        if parts[-1] and len(parts[-1]) + len(text) + 2 > MAX_TEXT:
            parts.append(text)
        else:
            parts[-1] = f"{parts[-1]}. {text}" if parts[-1] else text
    results = [check_text(session, part, client) for part in parts]
    first = next((result for result in results if not result.allowed), results[0])
    topics = list(dict.fromkeys(topic for result in results for topic in result.topics))
    return replace(first, topics=topics, care=any(result.care for result in results))


def _rule_texts(node: Node) -> list[str]:
    """Give each text of a rule or a claim that a user or the LLM can see."""
    lines = [
        line["text"] for line in node.data.values() if isinstance(line, dict) and "text" in line
    ]
    texts = [node.label, node.data.get("school", NOT_STATED), *lines]
    for fact in rule_facts(node.data).values() if node.type == "rule" else ():
        if fact is not None:
            texts += [fact.question_en or "", fact.question_hi or "", *fact.choices]
    return [text for text in texts if text and text != NOT_STATED]


def is_safe(session: Session, node: Node) -> bool:
    """Examine the texts of an item with the locked patterns (Ruling K44).

    A person approved a shared item, so an error of the small LLM must not remove it.
    """
    found = check_texts(session, _rule_texts(node), None)
    if not found.allowed:
        topics = ",".join(found.topics)
        log.warning(
            "engine.unsafe_rule code=%s version=%d topics=%s", node.code, node.version, topics
        )
    return found.allowed


def _select(
    session: Session,
    problem: Problem,
    user_id: uuid.UUID | None,
    llm: LlmClient | None,
    embedder: Embedder | None,
) -> tuple[Route, Selection, dict[uuid.UUID, Node]]:
    """Give the class of the query, the safe candidates, and the version of each one."""
    found = route(problem.query, llm)
    selection = select_rules(
        session,
        problem.query,
        problem.facts.values,
        user_id=user_id,
        use_graph=found.use_graph,
        embedder=embedder,
    )
    keys = [(candidate.item_id, candidate.version) for candidate in selection.candidates]
    rows = session.execute(select(Node).where(tuple_(Node.item_id, Node.version).in_(keys)))
    nodes = {node.item_id: node for node in rows.scalars() if is_safe(session, node)}
    safe = [candidate for candidate in selection.candidates if candidate.item_id in nodes]
    return found, replace(selection, candidates=safe), nodes


def ask(
    session: Session,
    query: str,
    language: Language,
    user: User,
    *,
    llm: LlmClient | None,
    embedder: Embedder | None = None,
    path: str = ENGINE,
) -> Asked:
    """Keep the situation of a user, and give the facts to confirm. No condition is examined."""
    check_query(query)
    asked = Asked(language=language, support=support_line(language))
    if not path_enabled(session, path):
        off = Decision(language=language, verdict="path_off")
        return asked.model_copy(update={"answer": build_answer(session, off)})
    client = StopAfterFailure(llm) if llm else None
    safety = check_text(session, query, client)
    asked.care = safety.care
    asked.care_message = care_message(language) if safety.care else None
    if not safety.allowed:
        asked.answer = build_answer(session, blocked(language, safety))
        return asked
    allowed = known_facts(session, user.id)
    facts = extract_facts(query, language, client, allowed)
    problem = Problem(query, language, facts)
    _, selection, _ = _select(session, problem, user.id, client, embedder)
    row = create_situation(session, user_id=user.id, query=query, language=language, facts=facts)
    asked.situation_id = row.id
    asked.facts = facts
    known = [fact_question(name, allowed[name], language) for name in facts.values]
    # A question can come from a rule that is not a candidate. So examine it here.
    asked.known = [
        fact for fact in known if check_texts(session, [fact.question, *fact.choices], None).allowed
    ]
    asked.questions = missing_facts(selection.candidates, facts, language)
    asked.llm_available = client is not None and not client.failed
    return asked


def blocked(language: Language, safety: SafetyResult) -> Decision:
    """Give the decision for an unsafe query. It has only the safe message."""
    return Decision(language=language, verdict="blocked", topics=safety.topics, care=safety.care)


def _user_texts(problem: Problem) -> list[str]:
    """Give the query and the texts of the facts. Each one is a separate sentence."""
    facts = problem.facts
    texts = [getattr(facts, name) for name in TEXT_FIELDS]
    texts += [value for value in facts.values.values() if isinstance(value, str)]
    return [problem.query, *(text for text in texts if text != NOT_STATED)]


def _claims_of(session: Session, query: str) -> list[SaidClaim]:
    sentences = [found.group().strip() for found in _SENTENCE.finditer(query)]
    findings = check_premise(session, [text for text in sentences if text])
    ids = {item_id for finding in findings for item_id in finding.contradicted_by}
    if not ids:
        return []
    nodes = session.execute(public_nodes(session).where(Node.item_id.in_(ids))).scalars()
    refs = {
        node.item_id: ItemRef(item_id=node.item_id, version=node.version)
        for node in nodes
        if is_safe(session, node)
    }
    return [
        SaidClaim(said=finding.claim, claims=known)
        for finding in findings
        if (known := [refs[i] for i in finding.contradicted_by if i in refs])
    ]


def _check_rules(
    candidates: list[Candidate], nodes: dict[uuid.UUID, Node], facts: Facts
) -> tuple[list[RuleCheck], dict[str, AllowedFacts]]:
    """Examine each candidate. Give also the facts of each rule that needs one."""
    checks: list[RuleCheck] = []
    needed: dict[str, AllowedFacts] = {}
    for candidate in candidates:
        node = nodes[candidate.item_id]
        check = apply_rule(node.data, facts.values)
        checks.append(
            RuleCheck(item_id=node.item_id, version=node.version, code=node.code, check=check)
        )
        if check.ask:
            used = rule_facts(node.data)
            needed[node.code] = {name: used.get(name) for name in check.ask}
    return checks, needed


def _rule_links(
    session: Session, checks: list[RuleCheck], link_type: LinkType
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Give the two ends of each released link of this type between the rules."""
    ids = [ref.item_id for ref in checks]
    if len(ids) < 2:
        return []
    query = public_links(session).where(
        Link.type == link_type, Link.from_item_id.in_(ids), Link.to_item_id.in_(ids)
    )
    links = session.execute(query.order_by(Link.created_at, Link.item_id)).scalars()
    return [(link.from_item_id, link.to_item_id) for link in links]


def _verdict(checks: list[RuleCheck]) -> Verdict:
    """A rule that applies decides. Else ask for the facts. A rule to read is also an answer."""
    outcomes = {ref.check.outcome for ref in checks}
    if "applies" in outcomes:
        return "answered"
    if "needs_facts" in outcomes:
        return "needs_facts"
    return "answered" if "shown_only" in outcomes else "no_rule"


def _explained(session: Session, answer: Answer, client: LlmClient) -> list[Statement]:
    """Give the safe sentences of the LLM. One unsafe sentence removes all of them."""
    sentences = explain(answer, client)
    if not sentences:
        return []
    text = "\n".join(sentence.text for sentence in sentences)
    return sentences if check_text(session, text, client).allowed else []


def _decide(
    session: Session,
    problem: Problem,
    user_id: uuid.UUID | None,
    client: LlmClient | None,
    embedder: Embedder | None,
) -> Decision:
    safety = check_texts(session, _user_texts(problem), client)
    if not safety.allowed:
        return blocked(problem.language, safety)
    found, selection, nodes = _select(session, problem, user_id, client, embedder)
    checks, needed = _check_rules(selection.candidates, nodes, problem.facts)
    decision = Decision(
        language=problem.language,
        verdict=_verdict(checks),
        care=safety.care,
        query_class=found.query_class,
        facts=problem.facts,
        checks=checks,
        contradictions=_rule_links(session, checks, "contradicts"),
        exceptions=_rule_links(session, checks, "exception_to"),
        questions=[
            fact_question(name, fact, problem.language)
            for name, fact in merge_facts(needed.values()).items()
        ],
        premises=_claims_of(session, problem.query),
        search_complete=selection.embedding_ok,
    )
    answer = build_answer(session, decision)
    shown = {
        result.item_id: [passage.item_id for passage in result.passages]
        for group in answer.groups
        for result in group.results
    }
    for ref in decision.checks:
        ref.passages = shown[ref.item_id]
    if client is not None:
        decision.explanation = _explained(session, answer, client)
    return decision


def run_engine(
    session: Session,
    situation: Problem,
    user: User | None,
    *,
    llm: LlmClient | None,
    embedder: Embedder | None = None,
    path: str = ENGINE,
    store: bool = False,
) -> Answer:
    """Give the answer of the released rules, and of the personal rules of the user.

    The run needs no user, no stored situation, and no LLM. The facts are those that the user
    confirmed. `store` keeps the answer for the user.
    """
    if store and user is None:
        raise ValueError("Only the answer of a user can be stored.")
    check_query(situation.query)
    off = Decision(language=situation.language, verdict="path_off")
    if not path_enabled(session, path):
        return build_answer(session, off)
    user_id = user.id if user else None
    facts = good_facts(dict(situation.facts), situation.facts.values, known_facts(session, user_id))
    client = StopAfterFailure(llm) if llm else None
    decision = _decide(session, replace(situation, facts=facts), user_id, client, embedder)
    # The LLM can be slow. A person can switch the path off during this time.
    if not path_enabled(session, path):
        return build_answer(session, off)
    answer_id = None
    if store and user_id is not None:
        answer_id = save_answer(
            session, decision, user_id=user_id, situation_id=situation.situation_id, path=path
        )
    return build_answer(session, decision, answer_id)
