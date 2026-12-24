"""The everyday questions of a rule. They help the search to find the rule, and nothing more.

The worker writes the questions after the release of a rule, and never during a request of a user.
An expert of the area approves them together, in the review queue. The search uses only the newest
approved version for the active rule version. No answer shows a question.
"""

import logging
import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel
from rapidfuzz import fuzz
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import User
from app.modules.engine.run import is_safe
from app.modules.engine.select import cited_passages, eligible_rules, select_rules
from app.modules.jobs.service import JobFailed, enqueue
from app.modules.knowledge.models import Node, NodeEmbedding, RuleUpdate
from app.modules.knowledge.service import public_nodes, role_of
from app.modules.knowledge.types import NOT_STATED, is_storable
from app.modules.llm.client import (
    MAX_TIMEOUTS,
    LlmClient,
    LlmError,
    LlmTimeout,
    LlmUnavailable,
    load_prompt,
)
from app.modules.llm.guards import guard_source_text
from app.modules.questions.models import QuestionSet, RuleQuestion
from app.modules.releases.models import Release
from app.modules.releases.service import lock_library, public_passages
from app.modules.review.models import ReviewItem
from app.modules.review.service import approver_role, open_item, open_questions
from app.modules.safety.service import check_text
from app.modules.search.embed import Embedder, EmbedError, node_text
from app.modules.search.normalize import text_key
from app.modules.texts.models import GONE_STATUSES, Passage

log = logging.getLogger(__name__)

JOB = "write_questions"
EMBED_JOB = "embed_questions"
# The LLM writes this number of questions in each language.
PER_LANGUAGE = 5
MAX_QUESTIONS = 20
MAX_LENGTH = 300
# Two questions with this similarity are almost equal.
SAME_TEXT = 90
# The wait before the next try, if the LLM or the embedding service does not answer.
WAIT = timedelta(minutes=10)
# The job `embed_items` tries for about 3 hours. After this number of waits, only the words count.
MAX_WAITS = 18

Language = Literal["en", "hi"]
Reason = Literal["source_text", "blocked_topic", "duplicate", "different_rule"]


@dataclass(frozen=True)
class Question:
    language: str
    text: str


class _Reply(BaseModel):
    en: list[str]
    hi: list[str]


class _Known:
    """Give the vectors that the service made with one call. Without them, only the words count."""

    def __init__(self, asked: Sequence[Question], embedder: Embedder) -> None:
        texts = [question.text for question in asked]
        self.vectors: dict[str, list[float]] = {}
        if texts:
            try:
                self.vectors = dict(zip(texts, embedder.embed(texts), strict=True))
            except EmbedError:
                pass

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not all(text in self.vectors for text in texts):
            raise EmbedError("The embedding service failed.")
        return [self.vectors[text] for text in texts]


# The rules and their versions


def _usable_rule(session: Session, item_id: uuid.UUID) -> Node | None:
    """Give the rule if the engine can use it now."""
    rule = eligible_rules(session, None).get(item_id)
    return rule if rule is not None and is_safe(session, rule) else None


def _newest(session: Session, item_id: uuid.UUID) -> QuestionSet | None:
    query = select(QuestionSet).where(QuestionSet.item_id == item_id)
    query = query.order_by(QuestionSet.version.desc()).limit(1)
    return session.execute(query.execution_options(populate_existing=True)).scalar_one_or_none()


def _current(session: Session, item_id: uuid.UUID) -> QuestionSet | None:
    """Give the newest questions, but not if a delete or a purge of a reference removed them."""
    row = _newest(session, item_id)
    return None if row is None or row.status == "replaced" else row


def _state(rule: Node, newest: QuestionSet | None) -> tuple[Any, ...]:
    """Give the values that the job reads. A purge changes them, but not the version of the rule.

    A purge of a text that the rule does not cite removes only the questions with this text.
    """
    texts = [question.text for question in newest.questions] if newest else []
    return rule.status, node_text(rule), newest and newest.id, newest and newest.status, texts


def _has_embedding(session: Session, rule: Node) -> bool:
    return session.get(NodeEmbedding, (rule.item_id, rule.version)) is not None


def _is_done(row: QuestionSet | None, rule: Node) -> bool:
    """Tell if the rule version has its questions. A purge gives the newest ones `replaced`."""
    return row is not None and row.rule_version == rule.version and row.status != "replaced"


def rules_to_write(session: Session) -> list[Node]:
    """Give the rules of the engine whose active version has no questions."""
    return [
        rule
        for rule in eligible_rules(session, None).values()
        if not _is_done(_newest(session, rule.item_id), rule)
    ]


def enqueue_rules(session: Session, rules: Sequence[Node]) -> None:
    for rule in rules:
        enqueue(session, JOB, {"item_id": str(rule.item_id), "version": rule.version})


# The filter


def _examine(
    session: Session, rule: Node, asked: Sequence[Question], known: _Known
) -> tuple[list[Question], list[dict[str, Any]]]:
    """Give the good questions, and the position and the problem of each other one."""
    cited = public_passages(session).where(Passage.item_id.in_(cited_passages(rule)))
    verses = [row.text_dev for row in session.execute(cited).scalars()]
    good: list[Question] = []
    refused = []
    # Without the embedding of the rule, a different rule is the nearest one for each question.
    vectors = known if _has_embedding(session, rule) else _Known([], known)

    def problem(question: Question) -> Reason | None:
        words = question.text
        # A short Hindi question can look like Sanskrit. The last word tells the guard its language.
        marked = f"{words} है" if question.language == "hi" else words
        if guard_source_text(marked, verses).removed:
            return "source_text"
        if not check_text(session, words, None).allowed:
            return "blocked_topic"
        key = text_key(words)
        if any(fuzz.ratio(key, text_key(other.text)) >= SAME_TEXT for other in good):
            return "duplicate"
        nearest = select_rules(
            session, words, {}, user_id=None, use_graph=False, embedder=vectors, use_questions=False
        ).candidates
        return "different_rule" if nearest and nearest[0].item_id != rule.item_id else None

    for position, question in enumerate(asked):
        reason = problem(question)
        if reason is None:
            good.append(question)
        else:
            refused.append({"position": position, "reason": reason})
    return good, refused


# The job


def _ask(rule: Node, llm: LlmClient) -> list[Question]:
    reply = llm.complete_json(load_prompt("rule_questions"), {"rule": node_text(rule)}, _Reply)
    asked = [Question("en", words.strip()) for words in reply.en[:PER_LANGUAGE]]
    asked += [Question("hi", words.strip()) for words in reply.hi[:PER_LANGUAGE]]
    return [
        question
        for question in asked
        if is_storable(question.text)
        and any(char.isalnum() for char in question.text)
        and question.text != NOT_STATED
        and len(question.text) <= MAX_LENGTH
    ]


def _try_later(session: Session, payload: dict[str, Any], **count: int) -> None:
    # now() is the start of the transaction, before the answer of the LLM.
    enqueue(session, JOB, {**payload, **count}).run_after = func.clock_timestamp() + WAIT
    session.flush()


def write_questions(
    session: Session, payload: dict[str, Any], llm: LlmClient, embedder: Embedder
) -> None:
    """Write the questions of a rule version. This is the handler of the job.

    The questions of the last version stay the same, and an expert confirms them. The LLM writes
    new ones only if there are none, or if an expert rejected them.
    """
    item_id, version = uuid.UUID(payload["item_id"]), payload["version"]
    rule = _usable_rule(session, item_id)
    old = _newest(session, item_id)
    if rule is None or rule.version != version or _is_done(old, rule):
        return
    waits = payload.get("waits", 0)
    if waits < MAX_WAITS and not _has_embedding(session, rule):
        log.warning("The questions wait: %s v%s has no embedding", rule.code, version)
        _try_later(session, payload, waits=waits + 1)
        return
    before = _state(rule, old)
    asked: list[Question] = []
    if old is not None and old.status in ("draft", "approved"):
        asked = [Question(row.language, row.text) for row in old.questions]
    by_llm = not asked
    try:
        if by_llm:
            asked = _ask(rule, llm)
        known = _Known(asked, embedder)
        if asked and not known.vectors:
            raise LlmUnavailable("The embedding service failed.")
    except LlmUnavailable as error:
        timeouts = payload.get("timeouts", 0) + isinstance(error, LlmTimeout)
        if timeouts >= MAX_TIMEOUTS:
            raise JobFailed(str(error)) from error
        _try_later(session, payload, timeouts=timeouts)
        return
    except LlmError as error:
        raise JobFailed(str(error)) from error
    # A delete, a purge, or a release waits from here to the end of the job.
    lock_library(session)
    session.expire_all()
    rule = _usable_rule(session, item_id)
    newest = _newest(session, item_id)
    if rule is None or rule.version != version or _is_done(newest, rule):
        return
    if _state(rule, newest) != before:
        # A purge, a delete, or a decision came during the work. The old texts must not come back.
        log.warning("The questions start again: %s v%s changed", rule.code, version)
        enqueue(session, JOB, payload)
        return
    good, refused = _examine(session, rule, asked, known)
    if not good:
        reasons = ", ".join(sorted({row["reason"] for row in refused}))
        raise JobFailed(f"The filter kept no question of {rule.code}: {reasons or 'no question'}")
    # No person wrote the questions. The review needs an author, so it is the releaser of the rule.
    releaser = session.get_one(Release, rule.release_id).releaser_id
    row = _add(session, rule, good, known, releaser)
    if by_llm:
        row.model = get_settings().llm_model
        row.prompt_version = load_prompt("rule_questions").version
        session.flush()


def _add(
    session: Session, rule: Node, asked: Sequence[Question], known: _Known, author_id: uuid.UUID
) -> QuestionSet:
    """Add a version with its review. An open older version leaves the review queue."""
    for review in open_questions(session, [rule.item_id]):
        review.status = "replaced"
    # After the lock of the review, read the result of a decision.
    old = _newest(session, rule.item_id)
    if old is not None and old.status == "draft":
        old.status = "replaced"
    row = QuestionSet(
        item_id=rule.item_id,
        version=old.version + 1 if old else 1,
        rule_version=rule.version,
        status="draft",
        created_by=author_id,
    )
    row.questions = [
        RuleQuestion(
            position=position,
            language=question.language,
            text=question.text,
            key=text_key(question.text),
            embedding=known.vectors.get(question.text),
        )
        for position, question in enumerate(asked, start=1)
    ]
    session.add(row)
    session.flush()
    review = open_item(
        session,
        item_type="questions",
        item_id=row.item_id,
        version=row.version,
        area=rule.area,
        author_id=author_id,
        # Only the approval of an expert completes a review with this risk.
        risk="high",
    )
    review.required_approvals = 1
    session.flush()
    return row


def embed_questions(session: Session, payload: dict[str, Any], embedder: Embedder) -> None:
    """Make the embeddings of the questions that a person wrote while the service was off."""
    query = select(RuleQuestion).where(RuleQuestion.set_id == uuid.UUID(payload["set_id"]))
    rows = list(session.execute(query).scalars())
    if not rows:
        return
    for row, vector in zip(rows, embedder.embed([row.text for row in rows]), strict=True):
        # A purge can remove the question while the service works.
        session.execute(
            update(RuleQuestion).where(RuleQuestion.id == row.id).values(embedding=vector)
        )


# The person


def _public_rule(session: Session, code: str) -> Node:
    query = public_nodes(session).where(Node.code == code, Node.type == "rule")
    rule = session.execute(query).scalar_one_or_none()
    if rule is None:
        raise AppError(404, "not_found", "The rule does not exist, or it is not active.")
    return rule


def save_questions(
    session: Session,
    code: str,
    actor: User,
    asked: Sequence[Question],
    base_version: int | None,
    *,
    embedder: Embedder,
) -> QuestionSet:
    """Add a version that a person of the area wrote or changed. A different expert approves it.

    `base_version` is the version that the person changed. None: the rule has no questions, or a
    delete or a purge of a reference removed them.
    """
    rule = _public_rule(session, code)
    if approver_role(session, actor, rule.area) is None:
        raise AppError(403, "forbidden", "You cannot write questions in this area.")
    known = _Known(asked, embedder)
    lock_library(session)
    session.expire_all()
    usable = _usable_rule(session, rule.item_id)
    if usable is None:
        raise AppError(409, "rule_not_active", "The answers do not use this rule now.")
    newest = _current(session, usable.item_id)
    if base_version != (newest.version if newest else None):
        raise AppError(409, "stale_version", "A newer version of the questions exists.")
    good, refused = _examine(session, usable, asked, known)
    if refused:
        message = "The search cannot use some of the questions. Change them or remove them."
        raise AppError(422, "question_refused", message, {"questions": refused})
    row = _add(session, usable, good, known, actor.id)
    if good and not known.vectors:
        enqueue(session, EMBED_JOB, {"set_id": str(row.id)})
    record(
        session,
        actor_id=actor.id,
        actor_role=role_of(session, actor),
        action="questions.write",
        target_type="questions",
        target_id=str(row.item_id),
        after={"code": usable.code, "version": row.version, "questions": len(good)},
    )
    return row


def show(session: Session, code: str) -> dict[str, Any]:
    """Give the newest questions of a rule, and tell which version the search uses."""
    rule = _public_rule(session, code)
    row = _current(session, rule.item_id)
    used = session.execute(
        select(func.max(QuestionSet.version)).where(
            QuestionSet.item_id == rule.item_id,
            QuestionSet.rule_version == rule.version,
            QuestionSet.status == "approved",
        )
    ).scalar_one()
    review = None
    if row is not None:
        query = select(ReviewItem).where(
            ReviewItem.item_type == "questions",
            ReviewItem.item_id == row.item_id,
            ReviewItem.version == row.version,
        )
        review = session.execute(query).scalar_one()
    return {
        "code": rule.code,
        "item_id": rule.item_id,
        "rule_version": rule.version,
        "rule_label": rule.label,
        "version": row and row.version,
        "status": row and row.status,
        "stale": row is not None and row.rule_version != rule.version,
        "used_version": used,
        "model": row and row.model,
        "created_by": row and row.created_by,
        "review_item_id": review and review.id,
        "review_status": review and review.status,
        "questions": row.questions if row else [],
    }


# The delete and the purge


def remove_questions(
    session: Session, rule_item_ids: Collection[uuid.UUID]
) -> tuple[dict[str, str], dict[str, str]]:
    """Stop the questions of the rules that cite a deleted passage (Ruling K109).

    Give the old status of each version and of each open review, for restore_questions.
    """
    # A decision locks its review first. After the wait, read its result.
    reviews = {}
    for review in open_questions(session, rule_item_ids):
        reviews[str(review.id)] = review.status
        review.status = "replaced"
    rows = session.execute(
        select(QuestionSet)
        .where(QuestionSet.item_id.in_(rule_item_ids), QuestionSet.status != "replaced")
        .execution_options(populate_existing=True)
    ).scalars()
    old = {}
    for row in rows:
        old[str(row.id)] = row.status
        row.status = "replaced"
    session.flush()
    return old, reviews


def restore_questions(session: Session, old: dict[str, str], reviews: dict[str, str]) -> None:
    """Start the questions again after a restore of the passage.

    Only a review that was open before the delete opens again. The stop of a rule closes the review
    of its draft questions, and a restore of a passage must not change this.

    Questions stay removed if a newer version came, if a purge emptied them, or if a different
    reference of the rule is still deleted.
    """
    query = select(QuestionSet).where(QuestionSet.id.in_([uuid.UUID(key) for key in old]))
    for row in list(session.execute(query).scalars()):
        newest = _newest(session, row.item_id)
        rule = session.execute(
            select(Node).where(Node.item_id == row.item_id, Node.version == row.rule_version)
        ).scalar_one()
        gone = select(Passage.id).where(
            Passage.item_id.in_(cited_passages(rule)), Passage.status.in_(GONE_STATUSES)
        )
        if (
            (newest is not None and str(newest.id) not in old)
            or not row.questions
            or session.execute(gone.limit(1)).first() is not None
        ):
            continue
        row.status = old[str(row.id)]
        session.execute(
            update(ReviewItem)
            .where(
                ReviewItem.id.in_([uuid.UUID(key) for key in reviews]),
                ReviewItem.item_id == row.item_id,
                ReviewItem.version == row.version,
            )
            .values(status="open")
        )
    session.flush()


def forget_questions(
    session: Session, item_type: str, passage_item_id: uuid.UUID, keys: Sequence[str]
) -> None:
    """Remove the questions that a purged text has a part in.

    The LLM made the questions from a rule. So the purge of a passage removes all the questions of
    each rule that cites it, or that cited it before. The other texts are not a source of a rule.
    """
    has_text = text(
        "purge_match(rule_questions.text, ARRAY(SELECT purge_key(key)"
        " FROM unnest(CAST(:keys AS text[])) AS key))"
    ).bindparams(keys=list(keys))
    gone: Any = has_text
    if item_type == "passage":
        cites = "nodes.data::text LIKE '%' || CAST(:source AS text) || '%'"
        citing = select(Node.item_id).where(text(cites).bindparams(source=str(passage_item_id)))
        updated = select(RuleUpdate.rule_item_id).where(
            RuleUpdate.evidence["passage_item_id"].astext == str(passage_item_id)
        )
        rules = list(session.execute(citing.union(updated)).scalars())
        for review in open_questions(session, rules):
            review.status = "replaced"
        session.flush()
        session.execute(
            update(QuestionSet)
            .where(QuestionSet.item_id.in_(rules))
            .values(status="replaced")
            .execution_options(synchronize_session=False)
        )
        own = select(QuestionSet.id).where(QuestionSet.item_id.in_(rules))
        gone = or_(has_text, RuleQuestion.set_id.in_(own))
    session.execute(delete(RuleQuestion).where(gone).execution_options(synchronize_session=False))
