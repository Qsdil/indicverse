"""Connect the steps of an answer. The rule logic is in the other modules.

The steps are: the safety check of the query, the class of the query, the selection, the check of
each rule with its calculation, the groups of the schools, the words of the LLM, and the safety
check of the answer. The LLM is optional.
"""

import logging
import re
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel
from sqlalchemy import any_, literal
from sqlalchemy.dialects.postgresql import ARRAY, UUID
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
from app.modules.engine.select import (
    Candidate,
    LoadedBy,
    RuleLink,
    check_query,
    make_candidate,
    select_rules,
)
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
from app.modules.knowledge.models import Link, Node
from app.modules.knowledge.service import public_nodes
from app.modules.knowledge.types import NOT_STATED, merge_facts, rule_facts
from app.modules.llm.client import LlmClient, StopAfterFailure
from app.modules.safety.rules import Topic
from app.modules.safety.service import (
    MAX_TEXT,
    Pattern,
    SafetyResult,
    care_message,
    check_text,
    load_patterns,
    support_line,
)
from app.modules.search.embed import Embedder

log = logging.getLogger(__name__)

ENGINE = "engine"
# An exception of an exception of an exception is the last one that the engine loads.
MAX_EXCEPTION_STEPS = 3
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


def check_texts(
    session: Session,
    texts: list[str],
    client: LlmClient | None,
    patterns: Sequence[Pattern] | None = None,
) -> SafetyResult:
    """Examine some texts. One check has a maximum length, so long texts need some checks."""
    parts = [""]
    for text in texts:
        if parts[-1] and len(parts[-1]) + len(text) + 2 > MAX_TEXT:
            parts.append(text)
        else:
            parts[-1] = f"{parts[-1]}. {text}" if parts[-1] else text
    results = [check_text(session, part, client, patterns) for part in parts]
    first = next((result for result in results if not result.allowed), results[0])
    topics = list(dict.fromkeys(topic for result in results for topic in result.topics))
    return replace(first, topics=topics, care=any(result.care for result in results))


def _named_texts(node_type: str, label: str, data: dict[str, Any]) -> list[tuple[str, str]]:
    """Give each text of a rule or a claim that a user or the LLM can see, with its place."""
    texts = [("label", label), ("school", data.get("school", NOT_STATED))]
    texts += [
        (name, line["text"])
        for name, line in data.items()
        if isinstance(line, dict) and "text" in line
    ]
    for name, fact in rule_facts(data).items() if node_type == "rule" else ():
        if fact is not None:
            said = [fact.question_en or "", fact.question_hi or "", *fact.choices]
            texts += [(f"needed_facts.{name}", text) for text in said]
    return [(name, text) for name, text in texts if text and text != NOT_STATED]


def is_safe(session: Session, node: Node, patterns: Sequence[Pattern] | None = None) -> bool:
    """Examine the texts of an item with the locked patterns (Ruling K44).

    A person approved a shared item, so an error of the small LLM must not remove it.
    """
    texts = [text for _, text in _named_texts(node.type, node.label, node.data)]
    found = check_texts(session, texts, None, patterns)
    if not found.allowed:
        topics = ",".join(found.topics)
        log.warning(
            "engine.unsafe_rule code=%s version=%d topics=%s", node.code, node.version, topics
        )
    return found.allowed


class SafetyFlag(BaseModel):
    """A line with a blocked topic. The engine does not use the item (Ruling K44)."""

    # `label`, `school`, the name of a line, `needed_facts.<name>`, or `rule`. `rule`: only the
    # lines together give the flag.
    line: str
    topics: list[Topic]


def safety_flags(
    session: Session,
    node_type: str,
    label: str,
    data: dict[str, Any],
    patterns: Sequence[Pattern] | None = None,
) -> list[SafetyFlag]:
    """Tell the author which lines stop the use of an item. It is the check of is_safe."""
    texts = _named_texts(node_type, label, data)
    found = check_texts(session, [text for _, text in texts], None, patterns)
    if found.allowed:
        return []
    flags: dict[str, list[Topic]] = {}
    for name, text in texts:
        for topic in check_texts(session, [text], None, patterns).topics:
            if topic not in flags.setdefault(name, []):
                flags[name].append(topic)
    known = {topic for topics in flags.values() for topic in topics}
    flags["rule"] = [topic for topic in found.topics if topic not in known]
    return [SafetyFlag(line=name, topics=topics) for name, topics in flags.items() if topics]


# The two ends of a link: the start and the end.
Pair = tuple[uuid.UUID, uuid.UUID]


@dataclass(frozen=True)
class _Selected:
    """The safe candidates of a query. The found rules come first, then the loaded rules."""

    route: Route
    candidates: list[Candidate]
    # The version of each candidate.
    nodes: dict[uuid.UUID, Node]
    links: dict[RuleLink, list[Pair]]
    embedding_ok: bool
    # False if the step limit dropped an exception that an answer can show (Ruling K86).
    exceptions_complete: bool

    def links_of(self, link_type: RuleLink) -> list[Pair]:
        """Give the two ends of each released link of this type between the candidates."""
        pairs = self.links[link_type]
        return [pair for pair in pairs if pair[0] in self.nodes and pair[1] in self.nodes]


def _rule_links(session: Session, rules: Collection[uuid.UUID]) -> dict[RuleLink, list[Pair]]:
    """Give the two ends of each released exception and contradiction between the rules."""
    links: dict[RuleLink, list[Pair]] = {"exception_to": [], "contradicts": []}
    if len(rules) < 2:
        return links
    ids = any_(literal(list(rules), ARRAY(UUID(as_uuid=True))))
    query = public_links(session).where(
        Link.type.in_(links), Link.from_item_id == ids, Link.to_item_id == ids
    )
    query = query.order_by(Link.created_at, Link.item_id)
    for link in session.execute(query).scalars():
        links["exception_to" if link.type == "exception_to" else "contradicts"].append(
            (link.from_item_id, link.to_item_id)
        )
    return links


def _select(
    session: Session,
    problem: Problem,
    user_id: uuid.UUID | None,
    llm: LlmClient | None,
    embedder: Embedder | None,
) -> _Selected:
    """Give the class of the query, the safe candidates, and the version of each one.

    The search can miss a rule that changes a found rule. So load the contradictions of each found
    rule, one step only, and then the exceptions of all these rules. Each loaded rule is one of the
    rules that the selection permits, and it is safe. The walk stops at each other rule.
    """
    found = route(problem.query, llm)
    selection = select_rules(
        session,
        problem.query,
        problem.facts.values,
        user_id=user_id,
        use_graph=found.use_graph,
        embedder=embedder,
    )
    rules = selection.rules
    patterns = load_patterns(session)
    links = _rule_links(session, rules)
    candidates: list[Candidate] = []
    nodes: dict[uuid.UUID, Node] = {}
    # A rule comes only one time. So a cycle of links ends.
    seen: set[uuid.UUID] = set()

    def add(candidate: Candidate) -> bool:
        """Keep the candidate if it is safe and new."""
        node = rules[candidate.item_id]
        if node.item_id in seen:
            return False
        seen.add(node.item_id)
        if not is_safe(session, node, patterns):
            return False
        nodes[node.item_id] = node
        candidates.append(candidate)
        return True

    def follow(link: RuleLink, pairs: list[Pair], ends: set[uuid.UUID]) -> set[uuid.UUID]:
        """Load the start of each link that goes to one of the ends. Give the new rules."""
        return {
            start
            for start, end in pairs
            if end in ends
            and add(
                make_candidate(rules[start], 0.0, [], LoadedBy(link=link, rule=rules[end].code))
            )
        }

    for candidate in selection.candidates:
        add(candidate)
    # The two rules of a contradiction are equal.
    both = [pair for start, end in links["contradicts"] for pair in ((start, end), (end, start))]
    ends = set(nodes)
    ends |= follow("contradicts", both, ends)
    for _ in range(MAX_EXCEPTION_STEPS):
        ends = follow("exception_to", links["exception_to"], ends)
    dropped = any(
        end in ends and start not in seen and is_safe(session, rules[start], patterns)
        for start, end in links["exception_to"]
    )
    return _Selected(found, candidates, nodes, links, selection.embedding_ok, not dropped)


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
    selected = _select(session, problem, user.id, client, embedder)
    row = create_situation(session, user_id=user.id, query=query, language=language, facts=facts)
    asked.situation_id = row.id
    asked.facts = facts
    known = [fact_question(name, allowed[name], language) for name in facts.values]
    # A question can come from a rule that is not a candidate. So examine it here.
    asked.known = [
        fact for fact in known if check_texts(session, [fact.question, *fact.choices], None).allowed
    ]
    asked.questions = missing_facts(selected.candidates, facts, language)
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
            RuleCheck(
                item_id=node.item_id,
                version=node.version,
                code=node.code,
                check=check,
                loaded_by=candidate.loaded_by,
            )
        )
        if check.ask:
            used = rule_facts(node.data)
            needed[node.code] = {name: used.get(name) for name in check.ask}
    return checks, needed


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
    selected = _select(session, problem, user_id, client, embedder)
    if not selected.exceptions_complete:
        log.warning("engine.exceptions_dropped steps=%d", MAX_EXCEPTION_STEPS)
    checks, needed = _check_rules(selected.candidates, selected.nodes, problem.facts)
    decision = Decision(
        language=problem.language,
        verdict=_verdict(checks),
        care=safety.care,
        query_class=selected.route.query_class,
        facts=problem.facts,
        checks=checks,
        contradictions=selected.links_of("contradicts"),
        exceptions=selected.links_of("exception_to"),
        questions=[
            fact_question(name, fact, problem.language)
            for name, fact in merge_facts(needed.values()).items()
        ],
        premises=_claims_of(session, problem.query),
        search_complete=selected.embedding_ok,
        exceptions_complete=selected.exceptions_complete,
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
