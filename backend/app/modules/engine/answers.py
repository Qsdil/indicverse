"""The answer of the engine: its form, its rows, and the view of an old answer.

A row keeps the ids of the rules and of the sources, the checks, and the words of the LLM. The
lines of a rule and the verses come from their own tables for each view. So an old answer does not
show a text that a person removed.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import and_, exists, func, select, tuple_
from sqlalchemy.orm import Session, aliased

from app.errors import AppError
from app.modules.engine.apply import Check, StepCheck
from app.modules.engine.computable import Coded
from app.modules.engine.models import AnswerPath, AreaSetting, StoredAnswer
from app.modules.engine.resolve import (
    REFERENCE_REMOVED,
    Line,
    Mark,
    PassageOut,
    RuleResult,
    SchoolGroup,
    StepOut,
    mark_exceptions,
    resolve,
)
from app.modules.engine.router import QueryClass
from app.modules.engine.select import PERSONAL_STATUSES, LoadedBy, cited_passages
from app.modules.engine.situation import FactQuestion, Facts, Language
from app.modules.knowledge.models import ACTIVE_STATUSES, Node
from app.modules.knowledge.types import NOT_STATED, STEP_LINES
from app.modules.quote.routes import build_response
from app.modules.quote.service import MatchResult, QuoteResult
from app.modules.releases.models import Release
from app.modules.releases.service import public_passages
from app.modules.safety.rules import Topic
from app.modules.safety.service import care_message, procedure_caution, safe_message, support_line
from app.modules.testing.samples import REASON as SAMPLE_REASON
from app.modules.texts.models import Passage

Verdict = Literal["answered", "needs_facts", "no_rule", "blocked", "path_off"]
# The answer has exactly this text in each language.
NO_RULE = "No applicable rule in the library."

RULE_LINES = (
    "what",
    "why",
    "how",
    "when",
    "where",
    "who",
    "do",
    "do_not",
    "condition",
    "exception",
    "voice",
    "reference",
)
# These lines tell why a rule does not apply. The advice of such a rule is not in the answer.
REASON_LINES = ("what", "when", "where", "who", "condition", "exception")
# What to do comes first.
STATEMENT_LINES = ("do", "do_not", "what", "why", "how", "exception")

_READ_ONLY = {
    "en": "These rules are only for reading. The application does not apply them.",
    "hi": "ये नियम केवल पढ़ने के लिए हैं। ऐप इन्हें लागू नहीं करता है।",
}
_GIVE_FACTS = {"en": "Give the missing facts.", "hi": "छूटी हुई जानकारी दें।"}
_PATH_OFF = {
    "en": "This way to get an answer is off now.",
    "hi": "उत्तर पाने का यह तरीका अभी बंद है।",
}
RULES_REMOVED = {
    "en": "The rules of this answer are no longer in the library. Ask again.",
    "hi": "इस उत्तर के नियम अब पुस्तकालय में नहीं हैं। फिर से पूछें।",
}
_MORE_EXCEPTIONS = {
    "en": "More approved exceptions to these rules exist. This answer does not show them.",
    "hi": "इन नियमों के और भी स्वीकृत अपवाद हैं। यह उत्तर उन्हें नहीं दिखाता है।",
}
_RESULT = {"en": "Result: {}.", "hi": "परिणाम: {}।"}
# The most important message comes first.
_FIRST_TOPICS = ("self_harm", "abuse", "stop_medicine")


class Statement(BaseModel):
    text: str
    # APPROVED: from an approved rule or its source. INFERENCE: a conclusion with no source.
    label: Literal["PAGE", "APPROVED", "INFERENCE", "UNKNOWN"]
    # The codes of the rules and the references of the passages.
    sources: list[str] = []
    # The part that wrote the text.
    origin: Literal["rule", "llm", "engine"]


class ClaimOut(BaseModel):
    code: str
    version: int
    text: str
    passages: list[PassageOut]
    marks: list[Mark]


class Premise(BaseModel):
    """A sentence of the user, and the released claims that contradict it."""

    said: str
    contradicted_by: list[ClaimOut]


class Answer(BaseModel):
    # None: the answer is not stored.
    id: uuid.UUID | None
    verdict: Verdict
    language: Language
    message: str | None
    # The short support line is in each answer. The full message is there if care is True.
    support: str
    care: bool
    care_message: str | None
    query_class: QueryClass | None
    facts: Facts
    groups: list[SchoolGroup]
    questions: list[FactQuestion]
    statements: list[Statement]
    premises: list[Premise]
    llm_used: bool
    # False if the embedding service failed. Then a rule with different words is possibly missing.
    search_complete: bool
    # False if the engine did not load all the approved exceptions. Then the note tells it.
    exceptions_complete: bool
    exceptions_note: str | None
    exceptions_note_code: Coded | None
    rule_versions: list[dict[str, Any]]


class ItemRef(BaseModel):
    item_id: uuid.UUID
    version: int


class RuleCheck(ItemRef):
    code: str
    check: Check
    loaded_by: LoadedBy | None = None
    # The passages that the answer showed at the time of the run.
    passages: list[uuid.UUID] = []


class SaidClaim(BaseModel):
    said: str
    claims: list[ItemRef]


class Decision(BaseModel):
    """The result of a run, with ids and no text of a rule. The body of the row has this form."""

    language: Language
    verdict: Verdict
    care: bool = False
    topics: list[Topic] = []
    query_class: QueryClass | None = None
    facts: Facts = Facts()
    checks: list[RuleCheck] = []
    # The pairs of rules with a released `contradicts` link.
    contradictions: list[tuple[uuid.UUID, uuid.UUID]] = []
    # The rules with a released `exception_to` link: the exception, then the general rule.
    exceptions: list[tuple[uuid.UUID, uuid.UUID]] = []
    questions: list[FactQuestion] = []
    premises: list[SaidClaim] = []
    # The sentences of the LLM after the guards.
    explanation: list[Statement] = []
    search_complete: bool = True
    exceptions_complete: bool = True


class _Sources:
    """The rules, the claims, and the passages of one decision, as they are now."""

    def __init__(self, session: Session, refs: Collection[ItemRef], language: Language) -> None:
        keys = {(ref.item_id, ref.version) for ref in refs}
        # The flag tells if a shared item is public: a valid release and a public area.
        self.nodes: dict[tuple[uuid.UUID, int], tuple[Node, bool]] = {}
        self.samples: set[uuid.UUID] = set()
        if keys:
            public = and_(Release.valid.is_(True), AreaSetting.public.is_(True))
            # The loader of the sample rules writes this reason in version 1. A new version keeps
            # the name of the sample, and the system can also make it. So it is also a sample.
            first = aliased(Node)
            sample = exists().where(
                first.item_id == Node.item_id, first.version == 1, first.reason == SAMPLE_REASON
            )
            rows = session.execute(
                select(Node, func.coalesce(public, False), sample)
                .outerjoin(Release, Release.id == Node.release_id)
                .outerjoin(AreaSetting, AreaSetting.area == Node.area)
                .where(tuple_(Node.item_id, Node.version).in_(keys))
            )
            for node, flag, is_sample in rows:
                self.nodes[(node.item_id, node.version)] = (node, flag)
                if is_sample:
                    self.samples.add(node.item_id)
        self.cited = {key: cited_passages(node) for key, (node, _) in self.nodes.items()}
        wanted = {item_id for found in self.cited.values() for item_id in found}
        self.passages = _passages(session, wanted, language)
        missing = wanted - self.passages.keys()
        self.removed: set[uuid.UUID] = set()
        if missing:
            # A passage that never had a release is not a removed passage.
            drafts = session.execute(
                select(Passage.item_id)
                .where(Passage.item_id.in_(missing))
                .group_by(Passage.item_id)
                .having(func.count(Passage.release_id) == 0)
            ).scalars()
            self.removed = missing - set(drafts)

    def marks(self, ref: ItemRef) -> list[Mark]:
        key = (ref.item_id, ref.version)
        if key not in self.nodes:
            return ["rule removed"]
        node, public = self.nodes[key]
        if node.library == "shared" and not (
            public and node.status in (*ACTIVE_STATUSES, "replaced")
        ):
            return ["rule removed"]
        if node.library == "personal" and node.status not in (
            "replaced",
            *PERSONAL_STATUSES,
        ):
            return ["rule removed"]
        marks: list[Mark] = []
        if node.status == "stale":
            marks.append("update pending")
        if node.status == "replaced":
            marks.append("newer version")
        if self.cited[key] & self.removed:
            marks.append("reference removed")
        return marks

    def shown(self, ref: ItemRef) -> list[PassageOut]:
        cited = self.cited.get((ref.item_id, ref.version), set())
        found = [self.passages[item_id] for item_id in cited if item_id in self.passages]
        return sorted(found, key=lambda passage: passage.ref)

    def line(self, data: Mapping[str, Any] | None) -> Line:
        line = Line(**(data or {"text": NOT_STATED}))
        if line.passage_item_id is not None and line.passage_item_id not in self.passages:
            line = line.model_copy(update={"text": REFERENCE_REMOVED})
        return line

    def lines(self, data: Mapping[str, Any], names: Sequence[str]) -> dict[str, Line]:
        return {name: self.line(data.get(name)) for name in names}

    def procedure(self, data: Mapping[str, Any], check: Check) -> dict[str, Any]:
        """Give the approved purpose, materials, and steps of a procedure, with no change."""
        checks = {step.id: step for step in check.steps}
        steps = [
            StepOut(
                **dict(checks.get(step["id"]) or StepCheck(id=step["id"])),
                **self.lines(step, STEP_LINES),
                next=step["next"],
            )
            for step in data["steps"]
        ]
        materials = [self.line(line) for line in data["materials"]]
        return {"purpose": self.line(data["purpose"]), "materials": materials, "steps": steps}


def _passages(
    session: Session, item_ids: Collection[uuid.UUID], language: Language
) -> dict[uuid.UUID, PassageOut]:
    """Give the public passages in the form of the quote answer."""
    if not item_ids:
        return {}
    query = public_passages(session).where(Passage.item_id.in_(item_ids))
    rows = list(session.execute(query).scalars())
    matches = [MatchResult(row, None, 100.0, "reference", []) for row in rows]
    shown = build_response(session, QuoteResult("found", "latin", matches, []), language)
    return {
        row.item_id: PassageOut(item_id=row.item_id, **{key: data[key] for key in _PASSAGE_FIELDS})
        for row, data in zip(rows, shown["results"], strict=True)
    }


_PASSAGE_FIELDS = PassageOut.model_fields.keys() - {"item_id"}


def _result(sources: _Sources, ref: RuleCheck, language: Language) -> RuleResult:
    marks = sources.marks(ref)
    check = ref.check
    if "rule removed" in marks:
        return RuleResult(
            item_id=ref.item_id,
            code=ref.code,
            version=ref.version,
            label="",
            school=NOT_STATED,
            rule_type="",
            library="",
            outcome=check.outcome,
            loaded_by=ref.loaded_by,
            is_sample=ref.item_id in sources.samples,
            marks=marks,
        )
    node, _ = sources.nodes[(ref.item_id, ref.version)]
    complete = check.outcome in ("applies", "shown_only")
    is_procedure = node.data["rule_type"] == "PROCEDURE"
    return RuleResult(
        item_id=ref.item_id,
        code=ref.code,
        version=ref.version,
        label=node.label,
        school=node.data["school"],
        rule_type=node.data["rule_type"],
        library=node.library,
        outcome=check.outcome,
        trace=check.trace,
        excluded=check.excluded,
        lines=sources.lines(node.data, RULE_LINES if complete else REASON_LINES),
        passages=sources.shown(ref),
        computed=check.computed,
        note=check.note,
        note_code=check.note_code,
        loaded_by=ref.loaded_by,
        is_sample=node.item_id in sources.samples,
        marks=marks,
        caution=procedure_caution(language) if is_procedure else None,
        **(sources.procedure(node.data, check) if is_procedure and complete else {}),
    )


def _statements(results: Sequence[RuleResult], language: Language) -> list[Statement]:
    """Give the lines of the rules that apply, with the label and the sources of each line.

    The first lines are the exceptions that exclude a rule. For example, an exception can tell a
    person in danger to get help (Ruling K52).
    """
    found = []
    shown = [
        result
        for result in sorted(results, key=lambda result: not result.excluded)
        if (result.excluded or result.outcome == "applies") and "rule removed" not in result.marks
    ]
    for result in shown:
        shared = result.library == "shared"
        refs = {passage.item_id: passage.ref for passage in result.passages}
        if result.computed is not None:
            found.append(
                Statement(
                    text=_RESULT[language].format(result.computed.value),
                    label="APPROVED" if shared else "INFERENCE",
                    sources=[result.code],
                    origin="rule",
                )
            )
        for name in ("exception",) if result.excluded else STATEMENT_LINES:
            line = result.lines[name]
            if line.text in (NOT_STATED, REFERENCE_REMOVED):
                continue
            ref = refs.get(line.passage_item_id) if line.passage_item_id else None
            found.append(
                Statement(
                    text=line.text,
                    label="APPROVED" if shared and line.label != "INFERENCE" else "INFERENCE",
                    sources=[result.code, *([ref] if ref else [])],
                    origin="rule",
                )
            )
    return found


def _message(decision: Decision, results: Sequence[RuleResult]) -> str | None:
    language = decision.language
    if decision.verdict == "blocked":
        topics = sorted(decision.topics, key=lambda topic: topic not in _FIRST_TOPICS)
        return " ".join(safe_message(topic, language) for topic in topics)
    if decision.verdict == "no_rule":
        return NO_RULE
    if decision.verdict == "path_off":
        return _PATH_OFF[language]
    # The rules that gave the verdict.
    outcomes = {result.outcome for result in results}
    order = ("applies", "needs_facts", "shown_only")
    outcome = next((name for name in order if name in outcomes), None)
    if all("rule removed" in result.marks for result in results if result.outcome == outcome):
        return RULES_REMOVED[language]
    if outcome == "needs_facts":
        return _GIVE_FACTS[language]
    return None if outcome == "applies" else _READ_ONLY[language]


def build_answer(
    session: Session, decision: Decision, answer_id: uuid.UUID | None = None
) -> Answer:
    """Make the answer from the ids of a decision and from the present data."""
    claims = [ref for premise in decision.premises for ref in premise.claims]
    sources = _Sources(session, [*decision.checks, *claims], decision.language)
    results = [_result(sources, ref, decision.language) for ref in decision.checks]
    mark_exceptions(results, decision.exceptions)

    statements = _statements(results, decision.language)
    if decision.verdict == "no_rule":
        statements.insert(0, Statement(text=NO_RULE, label="UNKNOWN", origin="engine"))
    # The words of the LLM can come from each source that it saw.
    seen = {item_id for ref in decision.checks for item_id in ref.passages}
    removed = any("rule removed" in result.marks for result in results)
    # A question can be a text of the rule that asked it.
    hidden = {
        name
        for ref, result in zip(decision.checks, results, strict=True)
        if "rule removed" in result.marks
        for name in ref.check.ask
    }
    explanation = [] if removed or seen - sources.passages.keys() else decision.explanation

    premises = []
    for premise in decision.premises:
        shown = []
        for ref in premise.claims:
            marks = sources.marks(ref)
            if "rule removed" in marks:
                continue
            node, _ = sources.nodes[(ref.item_id, ref.version)]
            shown.append(
                ClaimOut(
                    code=node.code,
                    version=node.version,
                    text=node.label,
                    passages=sources.shown(ref),
                    marks=marks,
                )
            )
        if shown:
            premises.append(Premise(said=premise.said, contradicted_by=shown))

    return Answer(
        id=answer_id,
        verdict=decision.verdict,
        language=decision.language,
        message=_message(decision, results),
        support=support_line(decision.language),
        care=decision.care,
        care_message=care_message(decision.language) if decision.care else None,
        query_class=decision.query_class,
        facts=decision.facts,
        groups=resolve(results, decision.contradictions),
        questions=[question for question in decision.questions if question.name not in hidden],
        statements=statements + explanation,
        premises=premises,
        llm_used=bool(explanation),
        search_complete=decision.search_complete,
        exceptions_complete=decision.exceptions_complete,
        exceptions_note=None
        if decision.exceptions_complete
        else _MORE_EXCEPTIONS[decision.language],
        exceptions_note_code=None
        if decision.exceptions_complete
        else Coded(code="exceptions_not_complete"),
        rule_versions=rule_versions(decision),
    )


def rule_versions(decision: Decision) -> list[dict[str, Any]]:
    return [
        {
            "item_id": str(ref.item_id),
            "code": ref.code,
            "version": ref.version,
            "outcome": ref.check.outcome,
        }
        for ref in decision.checks
    ]


def save_answer(
    session: Session,
    decision: Decision,
    *,
    user_id: uuid.UUID,
    situation_id: uuid.UUID | None,
    path: str,
) -> uuid.UUID:
    seen = {item_id for ref in decision.checks for item_id in ref.passages}
    if decision.explanation and seen:
        # A person can delete a source while the LLM writes. The words of the LLM must not stay
        # then. The lock stops a delete until the end of this transaction.
        query = public_passages(session).with_only_columns(Passage.item_id)
        query = query.where(Passage.item_id.in_(seen)).order_by(Passage.item_id)
        public = session.execute(query.with_for_update(read=True, of=Passage)).scalars()
        if seen - set(public):
            decision = decision.model_copy(update={"explanation": []})
    row = StoredAnswer(
        user_id=user_id,
        situation_id=situation_id,
        path=path,
        language=decision.language,
        verdict=decision.verdict,
        rule_versions=rule_versions(decision),
        body=decision.model_dump(mode="json"),
    )
    session.add(row)
    session.flush()
    return row.id


def get_answer(session: Session, answer_id: uuid.UUID, *, user_id: uuid.UUID) -> Answer:
    """Give an old answer of this user. An answer of another user does not exist."""
    row = session.get(StoredAnswer, answer_id)
    if row is None or row.user_id != user_id:
        raise AppError(404, "not_found", "The answer does not exist.")
    decision = Decision.model_validate(row.body)
    if not path_enabled(session, row.path):
        decision = Decision(language=decision.language, verdict="path_off")
    return build_answer(session, decision, row.id)


def path_enabled(session: Session, name: str) -> bool:
    """Read the switch of an answer path. A path with no row is off."""
    query = select(AnswerPath.enabled).where(AnswerPath.name == name)
    return session.execute(query).scalar_one_or_none() is True
