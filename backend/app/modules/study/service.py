"""The book study loop: the LLM studies approved text, and each result is a draft for a person.

The worker studies one section for each job. The LLM can need many minutes, so the job asks it first
and writes all the results at the end. So a job that stops loses only its own section, and it holds
no lock of a table while it waits.

The LLM never approves or releases (Ruling K32). Its proposals are draft nodes and draft links with
the usual review. The person who started the run is their author.
"""

import hashlib
import unicodedata
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, create_model
from rapidfuzz import fuzz
from sqlalchemy import and_, any_, case, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import breaks_constraint
from app.errors import AppError
from app.modules.audit.service import canonical_json, record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import User
from app.modules.bin.models import BinItem
from app.modules.engine.answers import RULE_LINES
from app.modules.engine.run import is_safe
from app.modules.engine.select import MAX_QUERY, cited_passages, select_rules, similar_items
from app.modules.forge.service import (
    LLM_LINES,
    MAX_LABEL,
    LlmLine,
    LlmProcedure,
    SafeTexts,
    check_lines,
)
from app.modules.jobs.models import Job
from app.modules.jobs.service import enqueue, on_failure, run_now
from app.modules.knowledge.links import create_link
from app.modules.knowledge.models import Link, Node
from app.modules.knowledge.service import create_item, new_version, role_of
from app.modules.knowledge.types import MAX_STEPS, NOT_STATED, item_lines
from app.modules.knowledge.updates import lock_reviews, propose_update
from app.modules.llm.client import (
    MAX_TIMEOUTS,
    LlmClient,
    LlmError,
    LlmTimeout,
    LlmUnavailable,
    load_prompt,
)
from app.modules.register.models import Edition, Source
from app.modules.releases.models import Release
from app.modules.releases.service import lock_library, public_passages
from app.modules.review.models import ReviewItem
from app.modules.review.service import (
    approver_role,
    area_refusal,
    decision_fields,
    not_judged,
    refusal,
    refusals,
    waiting_reviews,
)
from app.modules.search.embed import Embedder, node_text
from app.modules.search.normalize import text_key
from app.modules.study.models import (
    STUDY_LINK_TYPES,
    StudyLink,
    StudyLinkType,
    StudyProposal,
    StudyQuestion,
    StudyRun,
    StudySection,
)
from app.modules.texts.models import GONE_STATUSES, Passage, Translation

JOB = "study_section"
SECTION_SIZE = 5
MAX_CLAIMS = 3
MAX_RULES = 2
# The LLM gets this number of items from the search.
TOP = 5
# The wait before the next try, if the LLM does not answer.
WAIT = timedelta(minutes=10)
# Two proposals with this similarity of their lines say the same.
SAME_TEXT = 90
# The words that turn a text into its opposite. "t" is the end of "don't". The helper words are not
# a difference, because "speak" becomes "do not speak".
_NEGATIONS = frozenset(
    "not no never nor neither none nobody nothing without cannot dont t"
    " avoid stop refuse forbidden prohibited न ना नहीं मत बिना".split()
)
_HELPERS = frozenset(("do", "does", "don", "doesn", "didn", "can", "must", "should"))
# A shorter quote is in too many verses, so it proves nothing.
MIN_PROOF = 10
LIST_LIMIT = 200
PROMPTS = (
    "study_understanding",
    "study_questions",
    "study_answers",
    "study_proposals",
    "study_procedure",
    "study_links",
)
# The sections that wait for their study.
_PENDING = ("queued", "waiting")
# These statuses tell that a person stopped the item.
_STOPPED = ("rejected", "suspended")

QuestionDecision = Literal["approve", "correct", "reject"]
LinkDecision = Literal["accept", "reject"]


# The replies of the LLM


class _Understanding(BaseModel):
    claims: list[LlmLine]


class _Questions(BaseModel):
    what: str = NOT_STATED
    why: str = NOT_STATED
    how: str = NOT_STATED
    when: str = NOT_STATED
    where: str = NOT_STATED
    who: str = NOT_STATED
    limits: str = NOT_STATED
    exceptions: str = NOT_STATED
    doubts: str = NOT_STATED
    daily_problem: str = NOT_STATED


class _Answer(BaseModel):
    question: int
    answer: str = NOT_STATED
    label: str = "UNKNOWN"
    sources: list[int] = []


class _Answers(BaseModel):
    answers: list[_Answer]


_Item = create_model("_Item", label=(str, NOT_STATED), **LLM_LINES)


class _Proposals(BaseModel):
    claims: list[_Item] = []
    rules: list[_Item] = []
    has_steps: bool = False


class _Procedure(LlmProcedure):
    continues: bool = False


class _LinkReply(BaseModel):
    candidate: int
    proposal: int
    type: str
    basis: str = "similar"
    reason: str = NOT_STATED
    words_here: str = ""
    words_there: str = ""


class _Links(BaseModel):
    links: list[_LinkReply]


# The results of one section, before the application writes them


@dataclass(frozen=True)
class _Draft:
    kind: str
    label: str
    data: dict[str, Any]
    # The passages that the lines name. They are the evidence.
    passages: list[uuid.UUID]
    doubts: list[str] = field(default_factory=list)
    # The procedure of the section before, that this one continues.
    base: Node | None = None

    @property
    def hash(self) -> str:
        return _hash([self.kind, _said(self.data), sorted(map(str, self.passages))])


@dataclass(frozen=True)
class _LinkDraft:
    # None: the item `to` says the same as the proposal, and the proposal is not made.
    draft: _Draft | None
    from_passage: uuid.UUID
    to: Node
    to_passage: uuid.UUID | None
    type: str | None
    reason: str
    words_from: str = ""
    words_to: str = ""

    @property
    def hash(self) -> str:
        kind = "same_item" if self.draft is None else self.type
        return _hash([str(self.from_passage), str(self.to.item_id), kind])


@dataclass(frozen=True)
class _Result:
    understanding: list[dict[str, Any]]
    questions: list[dict[str, Any]]
    drafts: list[_Draft]
    links: list[_LinkDraft]
    # The persons who corrected the answers that the LLM got.
    writers: set[uuid.UUID]


def _hash(value: Any) -> str:
    return hashlib.sha256(canonical_json({"value": value}).encode("utf-8")).hexdigest()


def _said(data: dict[str, Any]) -> dict[str, str]:
    """Give the key of each stated line, by its place. The title does not count."""
    return {
        place: text_key(line["text"])
        for place, line in item_lines(data).items()
        if line["text"] != NOT_STATED
    }


# The approved text


def _passages(session: Session, item_ids: Collection[uuid.UUID]) -> list[dict[str, Any]]:
    """Give the approved or released text of each passage, in the sequence of the book.

    A released version comes before an approved one, because it is the evidence of the rules.
    """
    released_first = case((Passage.status == "released", 0), else_=1)
    newest = (
        select(Passage.id)
        .outerjoin(Release, Release.id == Passage.release_id)
        .where(Passage.item_id.in_(item_ids), _approved(Passage))
        .ext(distinct_on(Passage.item_id))
        .order_by(Passage.item_id, released_first, Passage.version.desc())
    )
    rows = session.execute(
        select(Passage).where(Passage.id.in_(newest)).order_by(*_book_order())
    ).scalars()
    translations = dict(
        session.execute(
            select(Translation.passage_item_id, Translation.text)
            .outerjoin(Release, Release.id == Translation.release_id)
            .where(Translation.passage_item_id.in_(item_ids), _approved(Translation))
            # The last row of a passage stays: a released one, and then the oldest item.
            .order_by(
                Translation.status == "released", Translation.version, Translation.item_id.desc()
            )
        ).all()
    )
    return [
        {
            "item_id": row.item_id,
            "version": row.version,
            "ref": row.ref,
            "text": row.text_dev,
            "translation": translations.get(row.item_id),
        }
        for row in rows
    ]


def _approved(model: type[Passage] | type[Translation]) -> Any:
    """Tell if a person approved the version. The query must have an outer join of the release."""
    return or_(
        model.status == "approved", and_(model.status == "released", Release.valid.is_(True))
    )


def _book_order() -> tuple[Any, ...]:
    return Passage.chapter.nulls_last(), Passage.verse.nulls_last(), Passage.item_id


def _has_gone(session: Session, item_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """Give the passages that a person deleted."""
    query = select(Passage.item_id).where(
        Passage.item_id.in_(item_ids), Passage.status.in_(GONE_STATUSES)
    )
    return set(session.execute(query).scalars())


# The run


def _record(
    session: Session, actor: User, action: str, target_type: str, target_id: uuid.UUID
) -> None:
    """Write the audit row. It has no text of the study."""
    record(
        session,
        actor_id=actor.id,
        actor_role=role_of(session, actor),
        action=f"study.{action}",
        target_type=target_type,
        target_id=str(target_id),
    )


def _run_active() -> AppError:
    return AppError(409, "run_active", "A study of this edition is active. Complete it first.")


def start_run(
    session: Session, actor: User, edition_id: uuid.UUID, chapter: int | None = None
) -> StudyRun:
    """Divide the approved text into sections, and start with the first one."""
    if session.get(Edition, edition_id) is None:
        raise AppError(404, "not_found", "The edition does not exist.")
    query = select(Passage.item_id, Passage.chapter).where(
        Passage.edition_id == edition_id, _approved(Passage)
    )
    query = query.outerjoin(Release, Release.id == Passage.release_id).order_by(*_book_order())
    if chapter is not None:
        query = query.where(Passage.chapter == chapter)
    chapters: dict[int | None, list[uuid.UUID]] = {}
    for item_id, number in session.execute(query):
        found = chapters.setdefault(number, [])
        # An item can have a released version and an approved one.
        if item_id not in found:
            found.append(item_id)
    if not chapters:
        raise AppError(409, "no_approved_text", "The edition has no approved text here.")
    run = StudyRun(
        id=uuid.uuid4(),
        edition_id=edition_id,
        chapter=chapter,
        status="running",
        model=get_settings().llm_model,
        prompt_version=_prompt_version(),
        started_by=actor.id,
    )
    _activate(session, run)
    parts = [
        verses[start : start + SECTION_SIZE]
        for verses in chapters.values()
        for start in range(0, len(verses), SECTION_SIZE)
    ]
    session.add_all(
        StudySection(run_id=run.id, position=number, passage_item_ids=part)
        for number, part in enumerate(parts, start=1)
    )
    session.flush()
    _enqueue(session, run)
    _record(session, actor, "start", "study_run", run.id)
    return run


def _prompt_version() -> str:
    """Give the version of each prompt, in the sequence of PROMPTS."""
    return ".".join(str(load_prompt(name).version) for name in PROMPTS)


def _activate(session: Session, run: StudyRun) -> None:
    """Save an active run. The database permits only one for each edition."""
    try:
        with session.begin_nested():
            session.add(run)
            run.status = "running"
            session.flush()
    except IntegrityError as error:
        if breaks_constraint(error, "study_runs_active_idx"):
            raise _run_active() from None
        raise


def _enqueue(session: Session, run: StudyRun) -> Job:
    return enqueue(session, JOB, {"run_id": str(run.id)})


def _locked_run(session: Session, run_id: uuid.UUID) -> StudyRun:
    query = select(StudyRun).where(StudyRun.id == run_id).with_for_update()
    run = session.execute(query.execution_options(populate_existing=True)).scalar_one_or_none()
    if run is None:
        raise AppError(404, "not_found", "The study does not exist.")
    return run


def _wrong_state(run: StudyRun) -> AppError:
    return AppError(409, "wrong_state", f"This step is not possible in the state {run.status}.")


def pause(session: Session, run_id: uuid.UUID, actor: User) -> StudyRun:
    """Stop after the section that the worker studies now."""
    run = _locked_run(session, run_id)
    if run.status != "running":
        raise _wrong_state(run)
    run.status = "paused"
    session.flush()
    _record(session, actor, "pause", "study_run", run.id)
    return run


def resume(session: Session, run_id: uuid.UUID, actor: User) -> StudyRun:
    run = _locked_run(session, run_id)
    if run.status != "paused":
        raise _wrong_state(run)
    run.status = "running"
    session.flush()
    # A job that runs now, or that waits for the LLM, continues the run. A second job is not needed.
    job = session.execute(
        select(Job)
        .where(Job.type == JOB, Job.status == "queued", Job.payload["run_id"].astext == str(run.id))
        .limit(1)
    ).scalar_one_or_none()
    if job is None:
        _enqueue(session, run)
    else:
        run_now(session, job)
    _record(session, actor, "continue", "study_run", run.id)
    return run


def _next_section(session: Session, run: StudyRun) -> StudySection | None:
    query = select(StudySection).where(
        StudySection.run_id == run.id, StudySection.status.in_(_PENDING)
    )
    query = query.order_by(StudySection.position, StudySection.pass_number).limit(1)
    return session.execute(query).scalar_one_or_none()


def _continue(session: Session, run_id: uuid.UUID) -> None:
    """Add the job of the next section, or complete the run. A pause at this time waits here."""
    run = _locked_run(session, run_id)
    if _next_section(session, run) is None:
        run.status = "done"
        session.flush()
    elif run.status == "running":
        _enqueue(session, run)


def _fail(session: Session, section: StudySection, error: str) -> None:
    section.status, section.error = "failed", error
    session.flush()


def _job_failed(session: Session, payload: dict[str, Any]) -> None:
    """After the last attempt of a job, continue with the section after it."""
    run = session.get(StudyRun, uuid.UUID(payload["run_id"]))
    section = None if run is None else _next_section(session, run)
    if run is not None and section is not None:
        _fail(session, section, "internal_error")
        _continue(session, run.id)


on_failure(JOB, _job_failed)


def study_section(
    session: Session, payload: dict[str, Any], llm: LlmClient, embedder: Embedder
) -> None:
    """Study the first section that is not complete. This is the handler of the job."""
    run = session.get(StudyRun, uuid.UUID(payload["run_id"]), populate_existing=True)
    if run is None:
        return
    # A person who continues the run now waits for the end of this job, and then adds a new one.
    if run.status != "running" and _locked_run(session, run.id).status != "running":
        return
    # Before the first read of a text. A purge after this line changes the number.
    purges = _purges(session)
    section = _next_section(session, run)
    if section is not None:
        passages = _passages(session, section.passage_item_ids)
        if not passages:
            _fail(session, section, "no_approved_text")
        else:
            try:
                result = _Study(session, run, section, passages, llm, embedder).result()
            except LlmUnavailable as error:
                # The job counts the time limits of its section.
                is_same = payload.get("section_id") == str(section.id)
                timeouts = payload["timeouts"] if is_same else 0
                is_slow = isinstance(error, LlmTimeout)
                section.error = "llm_timeout" if is_slow else "llm_unavailable"
                if timeouts + is_slow < MAX_TIMEOUTS:
                    section.status = "waiting"
                    count = {"section_id": str(section.id), "timeouts": timeouts + is_slow}
                    job = enqueue(session, JOB, {**payload, **count})
                    # now() is the start of the transaction, before the answers of the LLM.
                    job.run_after = func.clock_timestamp() + WAIT
                    session.flush()
                    return
                _fail(session, section, "llm_timeout")
            except LlmError:
                _fail(session, section, "llm_bad_output")
            else:
                # A delete, a purge, or a release waits from here to the end of the job.
                lock_library(session)
                # The LLM also got comments, answers, and items that can have a purged text.
                if _purges(session) == purges and _is_current(session, section, passages, result):
                    _save(session, run, section, result)
    _continue(session, run.id)


def _purges(session: Session) -> int:
    """Give the number of the purges. A purge removes a text for all time."""
    query = select(func.count()).select_from(BinItem).where(BinItem.purged_at.is_not(None))
    return session.execute(query).scalar_one()


def _is_current(
    session: Session, section: StudySection, passages: list[dict[str, Any]], result: _Result
) -> bool:
    """Tell if the text is the same as before the answers of the LLM. Else study it again."""
    if _passages(session, section.passage_item_ids) != passages:
        return False
    verses = {link.to_passage for link in result.links if link.to_passage is not None}
    if _has_gone(session, verses):
        return False
    bases = [draft.base for draft in result.drafts if draft.base is not None]
    return all(_is_open_draft(session, base.item_id, base.version) for base in bases)


# The study of one section


class _Study:
    """Ask the LLM about one section. The steps only read the database."""

    def __init__(
        self,
        session: Session,
        run: StudyRun,
        section: StudySection,
        passages: list[dict[str, Any]],
        llm: LlmClient,
        embedder: Embedder,
    ) -> None:
        self.session = session
        self.section = section
        self.passages = passages
        self.llm = llm
        self.embedder = embedder
        self.source = _source_of(session, run)
        self.texts = SafeTexts(session, passages)
        self.data: dict[str, Any] = {"passages": self.texts.shown()}
        if section.comment:
            self.data["comment"] = section.comment
        corrections, self.writers = _corrections(session, section)
        if corrections:
            self.data["corrections"] = corrections

    def ask[T: BaseModel](self, name: str, schema: type[T], **data: Any) -> T:
        return self.llm.complete_json(load_prompt(name), {**self.data, **data}, schema)

    def result(self) -> _Result:
        reply = self.ask("study_understanding", _Understanding)
        lines = [self.texts.line(claim) for claim in reply.claims[: 4 * SECTION_SIZE]]
        understanding = [line for line in lines if line["text"] != NOT_STATED]
        questions = self.questions()
        drafts, found = self.new_drafts(self.drafts(understanding, questions))
        # The LLM can also link an opposite item, but possibly with a wrong type.
        ends = {(id(link.draft), link.to.item_id) for link in found}
        links = [
            link for link in self.links(drafts) if (id(link.draft), link.to.item_id) not in ends
        ]
        return _Result(understanding, questions, drafts, [*found, *links], self.writers)

    def questions(self) -> list[dict[str, Any]]:
        """Give the questions with their answers. A label with no source becomes RECALLED."""
        reply = self.ask("study_questions", _Questions)
        asked = {kind: self.texts.text(value) for kind, value in reply.model_dump().items()}
        asked = {kind: value for kind, value in asked.items() if value != NOT_STATED}
        if not asked:
            return []
        approved = self.approved_items(list(asked.values()))
        answers = self.ask(
            "study_answers",
            _Answers,
            questions=[
                {"number": number, "text": value}
                for number, value in enumerate(asked.values(), start=1)
            ],
            approved=[
                {"number": number, "code": node.code, "text": node_text(node)}
                for number, node in enumerate(approved, start=1)
            ],
        ).answers
        by_number = {answer.question: answer for answer in reversed(answers)}
        sources = {
            "PAGE": [passage["item_id"] for passage in self.passages],
            "APPROVED": [node.item_id for node in approved],
        }
        found = []
        for number, (kind, question) in enumerate(asked.items(), start=1):
            answer = by_number.get(number) or _Answer(question=number)
            words = self.texts.text(answer.answer)
            known = sources.get(answer.label, [])
            cited = [known[n - 1] for n in dict.fromkeys(answer.sources) if 1 <= n <= len(known)]
            label = answer.label if cited or answer.label == "UNKNOWN" else "RECALLED"
            if words == NOT_STATED:
                label, cited = "UNKNOWN", []
            found.append(
                {
                    "position": number,
                    "kind": kind,
                    "question": question,
                    "answer": words,
                    "label": label,
                    "source_item_ids": cited,
                }
            )
        return found

    def approved_items(self, questions: list[str]) -> list[Node]:
        """Give the released rules that agree with the questions. A draft is never here."""
        query = " ".join(questions)[:MAX_QUERY]
        selection = select_rules(
            self.session, query, {}, user_id=None, use_graph=False, embedder=self.embedder
        )
        rules = (selection.rules[candidate.item_id] for candidate in selection.candidates)
        return self.safe(rules)

    def safe(self, nodes: Any) -> list[Node]:
        """Give the first items with no blocked topic."""
        found: list[Node] = []
        for node in nodes:
            if len(found) == TOP:
                break
            if is_safe(self.session, node):
                found.append(node)
        return found

    # The proposals

    def drafts(
        self, understanding: list[dict[str, Any]], questions: list[dict[str, Any]]
    ) -> list[_Draft]:
        # An answer from the memory of the LLM never supports a proposal.
        answers = [
            {"question": row["question"], "answer": row["answer"]}
            for row in questions
            if row["label"] in ("PAGE", "APPROVED")
        ]
        said = [line["text"] for line in understanding]
        reply = self.ask("study_proposals", _Proposals, understanding=said, answers=answers)
        found = [self.draft("claim", item, {}) for item in reply.claims[:MAX_CLAIMS]]
        for item in reply.rules[:MAX_RULES]:
            found.append(self.draft("rule", item, {"rule_type": "INTERPRETIVE"}))
        if reply.has_steps:
            found.append(self.procedure())
        return [draft for draft in found if draft is not None]

    def draft(
        self, kind: str, reply: Any, fields: dict[str, Any], doubts: Sequence[str] = ()
    ) -> _Draft | None:
        """Give a proposal with a true label for each line. None: it has no line."""
        lines = {name: self.texts.line(getattr(reply, name)) for name in RULE_LINES}
        data = {**lines, **fields}
        stated = [line for line in item_lines(data).values() if line["text"] != NOT_STATED]
        if not stated:
            return None
        label = self.texts.text(reply.label)
        if label == NOT_STATED:
            label = stated[0]["text"]
        return self.checked(_Draft(kind, label[:MAX_LABEL], data, [], list(doubts)))

    def checked(self, draft: _Draft, more: Sequence[uuid.UUID] = ()) -> _Draft:
        """Examine the lines, and give the draft its evidence: each passage that a line names.

        A verse with no release cannot support a TEXT line, but it stays in the evidence. So the
        rule becomes active only after the release of the verse. A proposal that names no verse has
        no evidence, and the engine never uses it.
        """
        named = {line["passage_item_id"] for line in item_lines(draft.data).values()}
        own = [passage["item_id"] for passage in self.passages]
        cited = [*more, *(item_id for item_id in own if str(item_id) in named)]
        data, _ = check_lines(self.session, draft.data, cited)
        data["evidence_groups"] = [[str(item_id) for item_id in cited]] if cited else []
        return replace(draft, data=data, passages=cited)

    def procedure(self) -> _Draft | None:
        base = _open_procedure(self.session, self.section)
        previous = None
        if base is not None:
            steps = [step["action"]["text"] for step in base.data["steps"]]
            previous = {"label": base.label, "steps": steps}
        reply = self.ask("study_procedure", _Procedure, previous_procedure=previous)
        first = 1
        if base is not None and reply.continues:
            first += int(base.data["steps"][-1]["id"].removeprefix("step-"))
        else:
            base = None
        fields, gaps = self.texts.procedure(reply, first)
        if not fields["steps"]:
            return None
        draft = self.draft("procedure", reply, fields, [*gaps, *self.texts.texts(reply.doubts)])
        if draft is None or base is None:
            return draft
        old = base.data
        joined = {
            # A line of the first part has priority.
            **{
                name: old[name] if old[name]["text"] != NOT_STATED else draft.data[name]
                for name in (*RULE_LINES, "purpose")
            },
            "rule_type": "PROCEDURE",
            "materials": [*old["materials"], *draft.data["materials"]][:MAX_STEPS],
            "steps": [*old["steps"], *draft.data["steps"]][:MAX_STEPS],
        }
        verses = [uuid.UUID(item) for group in old["evidence_groups"] for item in group]
        return self.checked(replace(draft, label=base.label, data=joined, base=base), verses)

    def new_drafts(self, drafts: list[_Draft]) -> tuple[list[_Draft], list[_LinkDraft]]:
        """Remove each proposal that is there, or that a person rejected.

        If a different verse says the same as a present item, the verse is possibly new evidence for
        the item. This gives a link proposal. A proposal that is the opposite of a present item
        stays, and it gets a link `contradicts` to this item.
        """
        old = {row.node_item_id for row in _replaceable(self.session, self.section)}
        rows = self.session.execute(
            select(Node).where(
                Node.type.in_(("claim", "rule")),
                Node.library == "shared",
                Node.status.not_in(("replaced", "purged")),
                Node.item_id.not_in(old),
            )
        ).scalars()
        present = [(row, _said(row.data)) for row in rows]
        new: list[_Draft] = []
        links = []
        for draft in drafts:
            if draft.base is not None:
                new.append(draft)
                continue
            words, is_claim = _said(draft.data), draft.kind == "claim"
            if any(
                (other.kind == "claim") == is_claim and _is_same(words, _said(other.data))
                for other in new
            ):
                continue
            same = [
                row
                for row, said in present
                if (row.type == "claim") == is_claim and _is_same(words, said)
            ]
            active = [row for row in same if row.status not in _STOPPED]
            if active:
                cited = cited_passages(active[0])
                verse = next((item for item in draft.passages if item not in cited), None)
                if verse is not None:
                    reason = f"This verse gives the same proposal as {active[0].code}."
                    links.append(_LinkDraft(None, verse, active[0], None, None, reason))
            elif not same and not self.is_known(draft, old):
                new.append(draft)
                for row, said in present:
                    if (
                        draft.passages
                        and row.status not in _STOPPED
                        and (row.type == "claim") == is_claim
                        and _is_opposite(words, said)
                    ):
                        cited = cited_passages(row)
                        verse = min(cited - _has_gone(self.session, cited), default=None)
                        reason = f"This proposal is the opposite of {row.code}."
                        links.append(
                            _LinkDraft(draft, draft.passages[0], row, verse, "contradicts", reason)
                        )
        return new, links

    def is_known(self, draft: _Draft, old: set[uuid.UUID]) -> bool:
        """Tell if a study made the same proposal before. A person possibly changed its text."""
        newest = (
            select(Node.status)
            .where(Node.item_id == StudyProposal.node_item_id)
            .order_by(Node.version.desc())
            .limit(1)
            .scalar_subquery()
        )
        query = select(StudyProposal.id).where(
            StudyProposal.evidence_hash == draft.hash,
            StudyProposal.node_item_id.not_in(old),
            newest != "replaced",
        )
        return self.session.execute(query.limit(1)).first() is not None

    # The links to other books

    def links(self, drafts: list[_Draft]) -> list[_LinkDraft]:
        """Let the LLM tell the relations. The search finds only the candidates."""
        if not drafts:
            return []
        found = similar_items(
            self.session,
            [passage["text"] for passage in self.passages],
            [passage["translation"] for passage in self.passages if passage["translation"]],
            self.embedder,
            self.source.id,
            collect=get_settings().study_candidates,
        )
        verse_of = {node.item_id: verse for node, verse in found}
        nodes = self.safe(node for node, _ in found)
        rows = _passages(self.session, {verse_of[node.item_id] for node in nodes})
        verses = {row["item_id"]: row for row in rows}
        candidates = [
            (node, verses[verse_of[node.item_id]])
            for node in nodes
            if verse_of[node.item_id] in verses
        ]
        if not candidates:
            return []
        reply = self.ask(
            "study_links",
            _Links,
            proposals=[
                {"number": number, "text": " ".join([draft.label, _stated(draft.data)])}
                for number, draft in enumerate(drafts, start=1)
            ],
            candidates=[
                {
                    "number": number,
                    "code": node.code,
                    "item": node_text(node),
                    **{key: verse[key] for key in ("ref", "text", "translation")},
                }
                for number, (node, verse) in enumerate(candidates, start=1)
            ],
        )
        links: dict[int, _LinkDraft] = {}
        for link in reply.links:
            if (
                link.candidate in links
                or not 1 <= link.candidate <= len(candidates)
                or not 1 <= link.proposal <= len(drafts)
            ):
                continue
            made = self.link(link, drafts[link.proposal - 1], *candidates[link.candidate - 1])
            if made is not None:
                links[link.candidate] = made
        return list(links.values())

    def link(
        self, reply: _LinkReply, draft: _Draft, node: Node, verse: dict[str, Any]
    ) -> _LinkDraft | None:
        """Examine a relation. None: there is no relation, or the words are not in the books."""
        here = next((row for row in self.passages if _has_words(reply.words_here, row)), None)
        if reply.type == "no_relation" or here is None or not _has_words(reply.words_there, verse):
            return None
        type = reply.type if reply.type in STUDY_LINK_TYPES else None
        if type is not None and reply.basis == "analogy":
            type = "bridges_to"
        if type == "supports" and reply.basis != "same_teaching":
            # A similar text is not a support. An expert decides.
            type = None
        return _LinkDraft(
            draft,
            here["item_id"],
            node,
            verse["item_id"],
            type,
            SafeTexts(self.session, [*self.passages, verse]).text(reply.reason),
            reply.words_here,
            reply.words_there,
        )


def _stated(data: dict[str, Any]) -> str:
    lines = (line["text"] for line in item_lines(data).values())
    return " ".join(line for line in lines if line != NOT_STATED)


def _negations(key: str) -> int:
    return sum(word in _NEGATIONS for word in key.split())


def _is_same(first: dict[str, str], second: dict[str, str]) -> bool:
    """Tell if two items say the same: each line agrees with the line of the same place.

    So `do` never agrees with `do_not`, and a text never agrees with its negation.
    """
    return first.keys() == second.keys() and all(
        fuzz.ratio(words, second[place]) >= SAME_TEXT
        and _negations(words) == _negations(second[place])
        for place, words in first.items()
    )


def _is_opposite(first: dict[str, str], second: dict[str, str]) -> bool:
    """Tell if two items have almost the same words, but only one of them has a negation."""

    def parts(said: dict[str, str]) -> tuple[str, int]:
        words = " ".join(said.values()).split()
        plain = " ".join(word for word in words if word not in _NEGATIONS | _HELPERS)
        return plain, sum(map(_negations, said.values())) + ("do_not" in said)

    (text_1, count_1), (text_2, count_2) = parts(first), parts(second)
    return (count_1 - count_2) % 2 == 1 and fuzz.ratio(text_1, text_2) >= SAME_TEXT


def _plain(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def _has_words(words: str, passage: dict[str, Any]) -> bool:
    """Tell if the verse or its translation has the exact words. Only the spaces can differ."""
    wanted = _plain(words)
    return len(wanted) >= MIN_PROOF and any(
        wanted in _plain(passage[key] or "") for key in ("text", "translation")
    )


def _source_of(session: Session, run: StudyRun) -> Source:
    query = select(Source).join(Edition, Edition.source_id == Source.id)
    return session.execute(query.where(Edition.id == run.edition_id)).scalar_one()


def _older_passes(section: StudySection) -> Any:
    """Select the ids of the earlier passes of a section."""
    return select(StudySection.id).where(
        StudySection.run_id == section.run_id,
        StudySection.position == section.position,
        StudySection.pass_number < section.pass_number,
    )


def _corrections(
    session: Session, section: StudySection
) -> tuple[list[dict[str, str | None]], set[uuid.UUID]]:
    """Give the corrected answers of the earlier passes, and the persons who wrote them."""
    rows = session.execute(
        select(StudyQuestion.question, StudyQuestion.correction, StudyQuestion.writer_ids)
        .join(StudySection, StudySection.id == StudyQuestion.section_id)
        .where(
            StudyQuestion.section_id.in_(_older_passes(section)),
            StudyQuestion.status == "corrected",
        )
        .order_by(StudySection.pass_number, StudyQuestion.position)
    ).all()
    corrections = [{"question": question, "answer": answer} for question, answer, _ in rows]
    return corrections, {person for *_, writers in rows for person in writers}


def _is_open_draft(session: Session, item_id: uuid.UUID, version: int) -> bool:
    """Tell if this version is the newest one, and if it waits for its review."""
    query = select(Node.version, Node.status).where(Node.item_id == item_id)
    newest = session.execute(query.order_by(Node.version.desc()).limit(1)).one()
    return tuple(newest) == (version, "draft")


def _open_procedure(session: Session, section: StudySection) -> Node | None:
    """Give the procedure of the section before this one, if no person changed or decided it."""
    row = session.execute(
        select(StudyProposal)
        .join(StudySection, StudySection.id == StudyProposal.section_id)
        .where(
            StudySection.run_id == section.run_id,
            StudySection.position == section.position - 1,
            StudyProposal.kind == "procedure",
            # An earlier pass of this section possibly added its steps before.
            StudyProposal.node_item_id.not_in(
                select(StudyProposal.node_item_id).where(
                    StudyProposal.section_id.in_(_older_passes(section))
                )
            ),
        )
        .order_by(StudySection.pass_number.desc())
        .limit(1)
    ).scalar_one_or_none()
    if row is None or not _is_open_draft(session, row.node_item_id, row.node_version):
        return None
    return _newest_nodes(session, [row.node_item_id])[row.node_item_id]


def _newest_nodes(session: Session, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Node]:
    rows = session.execute(
        select(Node)
        .where(Node.item_id.in_(item_ids))
        .ext(distinct_on(Node.item_id))
        .order_by(Node.item_id, Node.version.desc())
    ).scalars()
    return {row.item_id: row for row in rows}


# The results in the database


def _replaceable(session: Session, section: StudySection) -> list[StudyProposal]:
    """Give the proposals of the earlier passes that no person changed or decided.

    A procedure that also has the steps of a different section stays.
    """
    older = _older_passes(section)
    rows = session.execute(
        select(StudyProposal).where(StudyProposal.section_id.in_(older))
    ).scalars()
    return [
        row
        for row in rows
        if _is_open_draft(session, row.node_item_id, row.node_version)
        and session.execute(
            select(StudyProposal.id)
            .where(
                StudyProposal.node_item_id == row.node_item_id,
                StudyProposal.section_id.not_in(older),
            )
            .limit(1)
        ).first()
        is None
    ]


def _replace_old(session: Session, section: StudySection, actor: User) -> None:
    """Close the open drafts of the earlier passes. The new pass gives new ones."""
    items = {row.node_item_id for row in _replaceable(session, section)}
    if not items:
        return
    lock_reviews(session, items)
    # A person possibly decided before the lock.
    session.expire_all()
    items = {row.node_item_id for row in _replaceable(session, section)}
    links = list(
        session.execute(
            select(StudyLink).where(
                StudyLink.from_item_id.in_(items), StudyLink.status.in_(("open", "proposed"))
            )
        ).scalars()
    )
    made = {row.link_item_id for row in links if row.link_item_id is not None}
    for model, name, ids in ((Node, "node", items), (Link, "link", made)):
        reviews = session.execute(
            select(ReviewItem)
            .where(
                ReviewItem.item_type == name,
                ReviewItem.item_id.in_(ids),
                ReviewItem.status == "open",
            )
            .order_by(ReviewItem.item_id, ReviewItem.version)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalars()
        for review in list(reviews):
            review.status = "replaced"
            session.execute(
                update(model)
                .where(model.item_id == review.item_id, model.version == review.version)
                .values(status="replaced")
            )
            record(
                session,
                actor_id=actor.id,
                actor_role=role_of(session, actor),
                action="review.replace",
                target_type="review_item",
                target_id=str(review.id),
                after={"status": "replaced", "study_section": str(section.id)},
            )
    for row in links:
        row.status = "replaced"
    session.flush()


def _save(session: Session, run: StudyRun, section: StudySection, result: _Result) -> None:
    """Write the results of a section. The caller has the lock of the library."""
    actor = session.get_one(User, run.started_by)
    source = _source_of(session, run)
    model = get_settings().llm_model
    _replace_old(session, section, actor)
    section.understanding = result.understanding
    section.status, section.error = "done", None
    section.contributor_ids = sorted({*section.contributor_ids, *result.writers})
    session.add_all(StudyQuestion(section_id=section.id, **row) for row in result.questions)
    reason = f"Study run. Model: {model}. Prompt version: {_prompt_version()}."
    # Two equal proposals are never in one result. So the hash identifies the node.
    items: dict[str, uuid.UUID] = {}
    for draft in result.drafts:
        if draft.base is not None:
            base = draft.base
            node = new_version(session, base.item_id, base.version, draft.data, actor, reason)
            session.execute(
                update(StudyProposal)
                .where(StudyProposal.node_item_id == base.item_id)
                .values(node_version=node.version)
            )
        else:
            node = create_item(
                session,
                type="claim" if draft.kind == "claim" else "rule",
                label=draft.label,
                data=draft.data,
                area=source.area,
                actor=actor,
                reason=reason,
            )
        items[draft.hash] = node.item_id
        session.add(
            StudyProposal(
                section_id=section.id,
                kind=draft.kind,
                node_item_id=node.item_id,
                node_version=node.version,
                evidence_hash=draft.hash,
                doubts=draft.doubts,
            )
        )
    session.flush()
    schools = _schools(session, [link.to_passage for link in result.links if link.to_passage])
    for link in result.links:
        if _is_known_link(session, link):
            continue
        row = StudyLink(
            section_id=section.id,
            kind="same_item" if link.draft is None else "link",
            from_item_id=None if link.draft is None else items[link.draft.hash],
            from_passage_id=link.from_passage,
            to_item_id=link.to.item_id,
            to_passage_id=link.to_passage,
            type=link.type,
            reason=link.reason,
            words_from=link.words_from,
            words_to=link.words_to,
            school_from=_school(source),
            school_to=_school_of(link.to, schools.get(link.to_passage)),
            model=model,
            evidence_hash=link.hash,
            status="open",
        )
        if link.type is not None:
            try:
                made = _make_link(session, row, actor)
            except AppError as error:
                if error.code == "link_exists":
                    # A procedure of the section before has this link, and it continues here.
                    continue
                raise
            row.link_item_id, row.status = made.item_id, "proposed"
        session.add(row)
    session.flush()


def _make_link(session: Session, row: StudyLink, actor: User) -> Link:
    """Make the draft link of a relation. Its review and its release are the usual ones."""
    released = set(
        session.execute(
            public_passages(session)
            .with_only_columns(Passage.item_id)
            .where(Passage.item_id.in_((row.from_passage_id, row.to_passage_id)))
        ).scalars()
    )
    verses = (row.from_passage_id, row.to_passage_id)
    return create_link(
        session,
        actor=actor,
        from_item_id=row.from_item_id,
        to_item_id=row.to_item_id,
        type=row.type,
        evidence_passage_id=next((verse for verse in verses if verse in released), None),
        origin_source="Study run",
        origin_version=row.model,
    )


def _is_known_link(session: Session, link: _LinkDraft) -> bool:
    """Tell if a person rejected this relation. A `same_item` comes only one time."""
    refused = select(Link.id).where(
        Link.item_id == StudyLink.link_item_id, Link.status == "rejected"
    )
    query = select(StudyLink.id).where(StudyLink.evidence_hash == link.hash)
    if link.draft is not None:
        query = query.where(or_(StudyLink.status == "rejected", refused.exists()))
    return session.execute(query.limit(1)).first() is not None


def _school(source: Source | None) -> str:
    return ", ".join(source.tradition_tags) or NOT_STATED if source is not None else NOT_STATED


def _school_of(node: Node, source: Source | None) -> str:
    stated: str = node.data.get("school", NOT_STATED)
    return stated if stated != NOT_STATED else _school(source)


def _schools(
    session: Session, passage_item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID | None, Source]:
    """Give the source of each passage."""
    rows = session.execute(
        select(Passage.item_id, Source)
        .join(Edition, Edition.id == Passage.edition_id)
        .join(Source, Source.id == Edition.source_id)
        .where(Passage.item_id.in_(passage_item_ids))
    )
    return {item_id: source for item_id, source in rows}


# The decisions of a person


def _section(session: Session, section_id: uuid.UUID) -> tuple[StudySection, StudyRun]:
    section = session.get(StudySection, section_id)
    if section is None:
        raise AppError(404, "not_found", "The section does not exist.")
    return section, session.get_one(StudyRun, section.run_id)


def _waiting(session: Session, viewer: User, section: StudySection) -> set[uuid.UUID]:
    """Give the proposals of all the passes whose text the viewer must not see now (R5)."""
    passes = select(StudySection.id).where(
        StudySection.run_id == section.run_id, StudySection.position == section.position
    )
    items = session.execute(
        select(StudyProposal.node_item_id).where(StudyProposal.section_id.in_(passes))
    ).scalars()
    rows = _newest_nodes(session, set(items))
    waiting = waiting_reviews(session, viewer, "node", list(rows.values()))
    return {row.item_id for row in rows.values() if row.id in waiting}


def _link_decided() -> AppError:
    message = "This link has a decision or its own review."
    return AppError(409, "already_decided", message, {"reason": "already_decided"})


def _refusal(session: Session, run: StudyRun, actor: User) -> AppError | None:
    """Tell why the person cannot decide on an answer, or on a relation with no type."""
    if actor.id == run.started_by:
        return refusal(["study_starter"])
    if approver_role(session, actor, _source_of(session, run).area) is None:
        return area_refusal()
    return None


def _check_person(session: Session, section: StudySection, run: StudyRun, actor: User) -> None:
    """Refuse a decision of the author, or of a person who did not judge the verses."""
    error = _refusal(session, run, actor)
    if error is not None:
        raise error
    if _waiting(session, actor, section):
        raise not_judged()


def decide_question(
    session: Session,
    question_id: uuid.UUID,
    actor: User,
    decision: QuestionDecision,
    answer: str | None,
) -> StudyQuestion:
    """Approve, correct, or reject an answer. The next pass gets a corrected answer."""
    # A different decision at this time comes before the next lines. So no writer goes away.
    row = session.get(StudyQuestion, question_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise AppError(404, "not_found", "The question does not exist.")
    _check_person(session, *_section(session, row.section_id), actor)
    if (decision == "correct") != (answer is not None):
        raise AppError(422, "answer_needed", "Give an answer only with the decision correct.")
    names = {"approve": "approved", "correct": "corrected", "reject": "rejected"}
    row.status, row.correction, row.decided_by = names[decision], answer, actor.id
    if decision == "correct" and actor.id not in row.writer_ids:
        row.writer_ids = [*row.writer_ids, actor.id]
    session.flush()
    _record(session, actor, f"question_{decision}", "study_question", row.id)
    return row


def decide_link(
    session: Session,
    study_link_id: uuid.UUID,
    actor: User,
    decision: LinkDecision,
    type: StudyLinkType | None,
) -> StudyLink:
    """Decide on a relation with no type. No decision here releases a link.

    `accept` of a `link` needs a type. It makes a draft link, and a different person approves it.
    `accept` of a `same_item` records new information about the item, and needs no type.
    """
    query = select(StudyLink).where(StudyLink.id == study_link_id).with_for_update()
    row = session.execute(query.execution_options(populate_existing=True)).scalar_one_or_none()
    if row is None:
        raise AppError(404, "not_found", "The link does not exist.")
    _check_person(session, *_section(session, row.section_id), actor)
    if row.status != "open":
        raise _link_decided()
    if decision == "accept" and row.kind == "link":
        if type is None:
            raise AppError(422, "type_needed", "Give the type of the link.")
        row.type = type
        row.link_item_id = _make_link(session, row, actor).item_id
    elif decision == "accept":
        found = propose_update(
            session,
            row.to_item_id,
            trigger="new_text",
            kind="supports",
            evidence=row.reason,
            actor=actor,
            passage_item_id=row.from_passage_id,
        )
        if found is None:
            message = "A person rejected this evidence for this item."
            raise AppError(409, "evidence_rejected", message)
    row.status = "accepted" if decision == "accept" else "rejected"
    row.decided_by = actor.id
    session.flush()
    _record(session, actor, f"link_{decision}", "study_link", row.id)
    return row


def edit_proposal(
    session: Session,
    proposal_id: uuid.UUID,
    base_version: int,
    data: dict[str, Any],
    actor: User,
    reason: str | None,
) -> Node:
    """Let an SME of the area change an open proposal (Ruling K102).

    The SME becomes the author of a new version. So other persons approve it, and the approvals of
    the old version do not count.
    """
    row = session.get(StudyProposal, proposal_id)
    if row is None:
        raise AppError(404, "not_found", "The proposal does not exist.")
    # A decision or a different edit at this time comes before the next lines, or after the edit.
    lock_reviews(session, [row.node_item_id])
    query = select(Node).where(Node.item_id == row.node_item_id).order_by(Node.version)
    versions = session.execute(query.execution_options(populate_existing=True)).scalars().all()
    latest = versions[-1]
    if approver_role(session, actor, latest.area) is None:
        raise AppError(403, "forbidden", "You cannot decide on items in this area.")
    if base_version != latest.version:
        raise AppError(409, "stale_version", "A newer version of this proposal exists.")
    if waiting_reviews(session, actor, "node", [latest]):
        raise not_judged()
    if latest.status != "draft" or any(node.release_id is not None for node in versions):
        raise AppError(409, "not_open", "Only an open proposal can change here.")
    # The lines can name the verses that the LLM read, and those of the present version.
    parts = session.execute(
        select(StudySection.passage_item_ids)
        .join(StudyProposal, StudyProposal.section_id == StudySection.id)
        .where(StudyProposal.node_item_id == latest.item_id)
    ).scalars()
    verses = cited_passages(latest).union(*parts)
    checked, _ = check_lines(session, data, verses)
    groups = data.get("evidence_groups")
    if isinstance(groups, list):
        # As in the study, a verse with no release stays in the evidence.
        known = {str(verse) for verse in verses}
        checked["evidence_groups"] = [
            group
            for group in groups
            if not isinstance(group, list) or all(str(verse).lower() in known for verse in group)
        ]
    return new_version(session, latest.item_id, base_version, checked, actor, reason)


def repeat_section(
    session: Session, section_id: uuid.UUID, actor: User, comment: str | None
) -> StudySection:
    """Study a section again, with the comment and the corrected answers. The old result stays."""
    section, run = _section(session, section_id)
    held = {role for role, _ in user_roles(session, actor)}
    area = _source_of(session, run).area
    if not held & {"developer", "superadmin"} and approver_role(session, actor, area) is None:
        raise AppError(403, "forbidden", "You cannot decide on items in this area.")
    run = _locked_run(session, run.id)
    session.refresh(section)
    newer = select(StudySection.id).where(
        StudySection.run_id == run.id,
        StudySection.position == section.position,
        StudySection.pass_number > section.pass_number,
    )
    if session.execute(newer.limit(1)).first() is not None:
        raise AppError(409, "newer_pass", "This section has a newer pass.")
    if section.status in _PENDING:
        raise AppError(409, "not_studied", "The study of this section is not complete.")
    if _waiting(session, actor, section):
        raise not_judged()
    # The writer of the comment becomes an author of the result (Ruling K111). The new text can have
    # the words of the pass before it, so its writers also stay (Ruling K116).
    writers = {*section.contributor_ids, *([actor.id] if comment is not None else [])}
    if section.status == "failed" and comment is None:
        # The pass with this comment gave no result.
        comment = section.comment
    elif comment is None and not _has_correction(session, section):
        raise AppError(422, "comment_needed", "Give a comment, or correct an answer first.")
    new = StudySection(
        run_id=run.id,
        position=section.position,
        pass_number=section.pass_number + 1,
        passage_item_ids=section.passage_item_ids,
        comment=comment,
        contributor_ids=sorted(writers),
    )
    was_done = run.status == "done"
    if was_done:
        _activate(session, run)
    session.add(new)
    session.flush()
    if was_done:
        _enqueue(session, run)
    _record(session, actor, "repeat", "study_section", new.id)
    return new


def _has_correction(session: Session, section: StudySection) -> bool:
    query = select(StudyQuestion.id).where(
        StudyQuestion.section_id == section.id, StudyQuestion.status == "corrected"
    )
    return session.execute(query.limit(1)).first() is not None


# The purge


def forget_passage(session: Session, passage_item_id: uuid.UUID, keys: Sequence[str]) -> None:
    """Remove the study data about a purged passage. The nodes and the reviews have their own purge.

    All the text of its sections goes away, because the LLM made it from this passage. In the other
    sections, only a text with the content of the passage goes away.
    """
    own = select(StudySection.id).where(any_(StudySection.passage_item_ids) == passage_item_id)
    session.execute(delete(StudyQuestion).where(StudyQuestion.section_id.in_(own)))
    about = or_(
        # The reason of a link can quote each verse of its section.
        StudyLink.section_id.in_(own),
        StudyLink.from_passage_id == passage_item_id,
        StudyLink.to_passage_id == passage_item_id,
    )
    # A row with a draft link tells who cannot approve this link. So only its text goes away.
    session.execute(delete(StudyLink).where(about, StudyLink.link_item_id.is_(None)))
    session.execute(
        update(StudyLink)
        .where(about)
        .values(reason="", words_from="", words_to="")
        .execution_options(synchronize_session=False)
    )
    session.execute(
        update(StudyProposal).where(StudyProposal.section_id.in_(own)).values(doubts=[])
    )
    session.execute(
        update(StudySection)
        .where(StudySection.id.in_(own))
        .values(understanding=[], comment=None)
        .execution_options(synchronize_session=False)
    )
    has = "purge_match({}, ARRAY(SELECT purge_key(key) FROM unnest(CAST(:keys AS text[])) AS key))"
    link_text = " OR ".join(has.format(name) for name in ("reason", "words_from", "words_to"))
    for change in (
        "DELETE FROM study_questions WHERE "
        + " OR ".join(has.format(name) for name in ("question", "answer", "correction")),
        f"DELETE FROM study_links WHERE link_item_id IS NULL AND ({link_text})",
        "UPDATE study_links SET reason = '', words_from = '', words_to = ''"
        f" WHERE link_item_id IS NOT NULL AND ({link_text})",
        f"UPDATE study_sections SET comment = NULL WHERE {has.format('comment')}",
        "UPDATE study_sections SET understanding = '[]' WHERE " + has.format("understanding::text"),
        f"UPDATE study_proposals SET doubts = '[]' WHERE {has.format('doubts::text')}",
    ):
        session.execute(text(change), {"keys": list(keys)})


# The lists


def list_runs(session: Session, edition_id: uuid.UUID | None) -> list[dict[str, Any]]:
    query = select(StudyRun).order_by(StudyRun.created_at.desc(), StudyRun.id).limit(LIST_LIMIT)
    if edition_id is not None:
        query = query.where(StudyRun.edition_id == edition_id)
    return [show_run(session, run) for run in session.execute(query).scalars()]


def _newest_passes(session: Session, run: StudyRun) -> list[StudySection]:
    query = select(StudySection).where(StudySection.run_id == run.id)
    query = query.ext(distinct_on(StudySection.position)).order_by(
        StudySection.position, StudySection.pass_number.desc()
    )
    return list(session.execute(query).scalars())


def show_run(session: Session, run: StudyRun) -> dict[str, Any]:
    """Give a run with the number of its sections for each status. Only the newest pass counts."""
    counts = dict.fromkeys((*_PENDING, "done", "failed"), 0)
    sections = _newest_passes(session, run)
    for section in sections:
        counts[section.status] += 1
    edition = session.get_one(Edition, run.edition_id)
    return {
        **{
            name: getattr(run, name)
            for name in (
                "id",
                "edition_id",
                "chapter",
                "status",
                "model",
                "prompt_version",
                "started_by",
                "created_at",
            )
        },
        "edition_code": edition.code,
        "counts": counts,
    }


def show_run_sections(session: Session, run_id: uuid.UUID) -> dict[str, Any]:
    run = session.get(StudyRun, run_id)
    if run is None:
        raise AppError(404, "not_found", "The study does not exist.")
    sections = _newest_passes(session, run)
    items = {item_id for section in sections for item_id in section.passage_item_ids}
    query = select(Passage.item_id, Passage.ref).where(Passage.item_id.in_(items))
    refs = {item_id: ref for item_id, ref in session.execute(query)}
    return {
        **show_run(session, run),
        "sections": [
            {
                "id": section.id,
                "position": section.position,
                "pass_number": section.pass_number,
                "passage_item_ids": section.passage_item_ids,
                "refs": [refs[item_id] for item_id in section.passage_item_ids],
                "status": section.status,
                "error": section.error,
            }
            for section in sections
        ],
    }


def show_section(session: Session, section_id: uuid.UUID, viewer: User) -> dict[str, Any]:
    """Give the study of a section.

    A person who can decide on a proposal judges the verses first (R5). Before this, the text of
    the LLM does not show. After a delete of a verse, the text about it does not show.
    """
    section, run = _section(session, section_id)
    waiting = _waiting(session, viewer, section)
    removed = bool(_has_gone(session, section.passage_item_ids))
    hidden = bool(waiting) or removed
    can_answer = decision_fields(_refusal(session, run, viewer))
    questions = session.execute(
        select(StudyQuestion)
        .where(StudyQuestion.section_id == section.id)
        .order_by(StudyQuestion.position)
    ).scalars()
    passes = session.execute(
        select(StudySection.id, StudySection.pass_number)
        .where(StudySection.run_id == run.id, StudySection.position == section.position)
        .order_by(StudySection.pass_number)
    ).all()
    return {
        "id": section.id,
        "run_id": run.id,
        "position": section.position,
        "pass_number": section.pass_number,
        "passes": [{"id": key, "pass_number": number} for key, number in passes],
        "status": section.status,
        "error": section.error,
        "area": _source_of(session, run).area,
        "model": run.model,
        "judgement_needed": bool(waiting),
        "reference_removed": removed,
        "passages": _passages(session, section.passage_item_ids),
        "comment": None if hidden else section.comment,
        "understanding": [] if hidden else section.understanding,
        "questions": [] if hidden else [_show_question(row, can_answer) for row in questions],
        "proposals": _show_proposals(session, section, viewer, waiting, removed),
        "links": _show_links(session, section, run, viewer, bool(waiting), removed),
    }


def _show_question(row: StudyQuestion, can_answer: dict[str, Any]) -> dict[str, Any]:
    names = (
        "id",
        "kind",
        "question",
        "answer",
        "label",
        "source_item_ids",
        "status",
        "correction",
        "decided_by",
    )
    return {**{name: getattr(row, name) for name in names}, **can_answer}


def _open_reviews(session: Session, rows: Collection[Node | Link]) -> dict[uuid.UUID, ReviewItem]:
    """Give the review item of each version, by the item id."""
    versions = {(row.item_id, row.version) for row in rows}
    query = select(ReviewItem).where(
        ReviewItem.item_type.in_(("node", "link")),
        ReviewItem.item_id.in_({item_id for item_id, _ in versions}),
    )
    return {
        item.item_id: item
        for item in session.execute(query).scalars()
        if (item.item_id, item.version) in versions
    }


def _show_proposals(
    session: Session,
    section: StudySection,
    viewer: User,
    waiting: set[uuid.UUID],
    removed: bool,
) -> list[dict[str, Any]]:
    rows = list(
        session.execute(select(StudyProposal).where(StudyProposal.section_id == section.id))
        .scalars()
        .all()
    )
    nodes = _newest_nodes(session, {row.node_item_id for row in rows})
    reviews = _open_reviews(session, nodes.values())
    refused = refusals(session, reviews.values(), viewer)
    found = []
    for row in sorted(rows, key=lambda row: nodes[row.node_item_id].code):
        node, review = nodes[row.node_item_id], reviews.get(row.node_item_id)
        hidden = node.item_id in waiting or removed
        found.append(
            {
                "id": row.id,
                "kind": row.kind,
                "item_id": node.item_id,
                "code": node.code,
                "version": node.version,
                "status": node.status,
                "label": None if hidden else node.label,
                "data": None if hidden else node.data,
                "doubts": [] if hidden else row.doubts,
                "judgement_needed": node.item_id in waiting,
                "review_item_id": review.id if review else None,
                "review_status": review.status if review else None,
                **decision_fields(refused.get(review.id) if review else None),
            }
        )
    return found


def _show_links(
    session: Session,
    section: StudySection,
    run: StudyRun,
    viewer: User,
    section_waits: bool,
    removed: bool,
) -> list[dict[str, Any]]:
    query = select(StudyLink).where(StudyLink.section_id == section.id).order_by(StudyLink.id)
    rows = list(session.execute(query).scalars())
    verse_ids = {row.from_passage_id for row in rows}
    verse_ids |= {row.to_passage_id for row in rows if row.to_passage_id is not None}
    gone = _has_gone(session, verse_ids)
    rows = [row for row in rows if not gone & {row.from_passage_id, row.to_passage_id}]
    made = {
        link.item_id: link
        for link in session.execute(
            select(Link)
            .where(Link.item_id.in_({row.link_item_id for row in rows if row.link_item_id}))
            .ext(distinct_on(Link.item_id))
            .order_by(Link.item_id, Link.version.desc())
        ).scalars()
    }
    waiting = waiting_reviews(session, viewer, "link", list(made.values()))
    reviews = _open_reviews(session, made.values())
    refused = refusals(session, reviews.values(), viewer)
    # A relation with no type has no review. See decide_link.
    no_review = _refusal(session, run, viewer)
    ends = {row.to_item_id for row in rows}
    ends |= {row.from_item_id for row in rows if row.from_item_id is not None}
    nodes = _newest_nodes(session, ends)
    verses = {verse["item_id"]: verse for verse in _passages(session, verse_ids)}

    def item(item_id: uuid.UUID | None) -> dict[str, Any] | None:
        if item_id is None:
            return None
        node = nodes[item_id]
        return {"item_id": item_id, "code": node.code, "label": node.label}

    found = []
    for row in rows:
        link = made.get(row.link_item_id) if row.link_item_id else None
        review = reviews.get(link.item_id) if link else None
        waits = section_waits or (link is not None and link.id in waiting)
        text_fields = {
            "from_item": item(row.from_item_id),
            "to_item": item(row.to_item_id),
            **{
                name: getattr(row, name)
                for name in (
                    "type",
                    "reason",
                    "words_from",
                    "words_to",
                    "school_from",
                    "school_to",
                )
            },
        }
        found.append(
            {
                "id": row.id,
                "kind": row.kind,
                "status": row.status,
                "model": row.model,
                "models_agree": row.models_agree,
                "link_item_id": row.link_item_id,
                "link_status": link.status if link else None,
                # The two verses are the sources, so the reader can judge them.
                "from_passage": verses.get(row.from_passage_id),
                "to_passage": verses.get(row.to_passage_id) if row.to_passage_id else None,
                "judgement_needed": waits,
                "review_item_id": review.id if review else None,
                "review_status": review.status if review else None,
                **decision_fields(
                    refused.get(review.id)
                    if review
                    else no_review or (_link_decided() if row.status != "open" else None)
                ),
                **(dict.fromkeys(text_fields) if waits or removed else text_fields),
            }
        )
    return found
