"""The Rule Forge: from released passages to a rule.

A draft is private to its owner, and it expires after 30 days. It is not a node, so the engine and
other rules cannot use it (Ruling K36). The LLM is optional: a person can write each part.

A rule always has a high risk. So an expert of the area must approve each draft before the owner
stores it, also in the personal library.
"""

import uuid
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, TypeAdapter, ValidationError, create_model
from sqlalchemy import ColumnElement, and_, delete, func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import AppError
from app.modules.audit.models import AuditEntry
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import AREAS, User
from app.modules.engine.answers import RULE_LINES
from app.modules.engine.run import check_texts, is_safe
from app.modules.engine.select import MAX_QUERY, eligible_rules, select_rules
from app.modules.forge.models import CONNECTIONS, ForgeDraft, ForgeJudgement, LlmStep, State
from app.modules.knowledge.links import public_links
from app.modules.knowledge.models import Library, Link
from app.modules.knowledge.service import checked_data, create_item, role_of
from app.modules.knowledge.types import (
    MAX_STEPS,
    NOT_STATED,
    STEP_LINES,
    Line,
    is_storable,
    item_lines,
    map_lines,
)
from app.modules.llm.client import LlmClient, LlmError, Prompt, load_prompt
from app.modules.llm.guards import guard_source_text
from app.modules.register.models import Edition, Source
from app.modules.releases.service import public_passages, public_translations
from app.modules.search.embed import Embedder
from app.modules.search.reference import parse_reference
from app.modules.texts.models import Passage, Translation

DRAFT_DAYS = 30
MAX_OPEN = 50
MAX_LABEL = 500
# The maximum length of one text of the LLM.
MAX_LLM_TEXT = 2000
MAX_LLM_ITEMS = 50
# The lines that tell the subject of a rule.
_SUBJECT_LINES = ("what", "do", "condition", "when")
_CLAIMS = TypeAdapter(list[Line])

Action = Literal[
    "ask_expert",
    "expert_approve",
    "expert_return",
    "user_approve",
    "store",
    "edit",
    "keep",
    "reject",
]
Choice = Literal["store", "edit", "reject", "keep"]
_OPEN: tuple[State, ...] = ("temp", "expert_review", "expert_approved", "user_approved")
# For each action: the states before it, and the state after it. None: the state does not change.
_CHANGES: dict[Action, tuple[tuple[State, ...], State | None]] = {
    "ask_expert": (("temp",), "expert_review"),
    "expert_approve": (("expert_review",), "expert_approved"),
    "expert_return": (("expert_review",), "temp"),
    "user_approve": (("expert_approved",), "user_approved"),
    "store": (("user_approved",), "stored"),
    "edit": (_OPEN[1:], "temp"),
    "keep": (_OPEN, None),
    "reject": (_OPEN, None),
}
# These actions use the approval of the expert, or keep it.
_NEED_SAME_CONTENT = ("expert_approve", "user_approve", "keep", "store")


class LineChange(BaseModel):
    """A line that lost its support. It has the label INFERENCE now.

    For `evidence_groups`, the group with this passage is not in the rule now. For `passages`, the
    passage has a different version now, or no release. The expert did not read this version.
    """

    line: str
    old_label: str | None = None
    passage_item_id: str | None = None


@dataclass(frozen=True)
class Conflict:
    """A rule that is possibly against the draft. A person decides."""

    item_id: uuid.UUID
    version: int
    code: str
    label: str
    # Why the search found the rule. An empty list: only a `contradicts` link leads to it.
    reasons: list[str]
    do: str
    do_not: str
    # The codes of the other rules of this list that contradict it.
    contradicts: list[str]


# The lines


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def check_lines(
    session: Session, data: Mapping[str, Any], passage_item_ids: Collection[uuid.UUID]
) -> tuple[dict[str, Any], list[LineChange]]:
    """Give the rule or the claim with a true label for each line, and tell the changes.

    A TEXT or COMMENTATOR line needs a released passage of `passage_item_ids`. Without it, the
    line becomes INFERENCE with no passage. An evidence group with a different passage goes away.
    The function does not examine the form of the data. It leaves a wrong form as it is.
    """
    query = public_passages(session).with_only_columns(Passage.item_id)
    supported = set(
        session.execute(query.where(Passage.item_id.in_(set(passage_item_ids)))).scalars()
    )
    changes: list[LineChange] = []

    def check(name: str, line: dict[str, Any]) -> dict[str, Any]:
        if not line.keys() & {"label", "passage_item_id"}:
            return line
        passage, label = line.get("passage_item_id"), line.get("label")
        claimed = label in ("TEXT", "COMMENTATOR")
        if _uuid(passage) in supported or (passage is None and not claimed):
            return line
        found = _uuid(passage)
        changes.append(
            LineChange(
                line=name,
                old_label=label if claimed else "INFERENCE",
                passage_item_id=str(found) if found else None,
            )
        )
        return {**line, "passage_item_id": None, **({"label": "INFERENCE"} if claimed else {})}

    checked = map_lines(data, check)
    groups = data.get("evidence_groups")
    if isinstance(groups, list):
        kept = []
        for group in groups:
            ids = [_uuid(item) for item in group] if isinstance(group, list) else [None]
            missing = [item for item in ids if item is not None and item not in supported]
            changes += [
                LineChange(line="evidence_groups", passage_item_id=str(item)) for item in missing
            ]
            if not missing:
                kept.append(group)
        checked["evidence_groups"] = kept
    return checked, changes


def _check_claims(
    session: Session, claims: Sequence[Any], passage_item_ids: Collection[uuid.UUID]
) -> tuple[list[dict[str, Any]], list[LineChange]]:
    """Examine the claims in the same way. The number of a claim starts at 1."""
    named = {f"claims.{number}": claim for number, claim in enumerate(claims, start=1)}
    checked, changes = check_lines(session, named, passage_item_ids)
    try:
        lines = _CLAIMS.validate_python(list(checked.values()))
    except ValidationError:
        raise AppError(422, "invalid_data", "The claims are not valid.") from None
    if not all(is_storable(line.text) for line in lines):
        raise AppError(422, "invalid_data", "The claims are not valid.")
    return [line.model_dump(mode="json") for line in lines], changes


def _passage_versions(session: Session, draft: ForgeDraft) -> dict[str, int]:
    query = public_passages(session).with_only_columns(Passage.item_id, Passage.version)
    rows = session.execute(query.where(Passage.item_id.in_(draft.passage_item_ids)))
    return {str(item_id): version for item_id, version in rows}


def _check_again(session: Session, draft: ForgeDraft) -> bool:
    """Examine the content again, because a passage can change after the last check.

    Tell if the content is different from the content that the expert read (Ruling K61). In the
    state `temp`, no expert reads the draft, so only a changed line counts. But a new text of a
    passage always changes the revision, because an expert can have a page with the old text.
    """
    draft.claims, changes = _check_claims(session, draft.claims, draft.passage_item_ids)
    if draft.rule is not None:
        draft.rule, more = check_lines(session, draft.rule, draft.passage_item_ids)
        changes += more
    versions = _passage_versions(session, draft)
    old = draft.passage_versions
    if draft.state != "temp":
        changes += [
            LineChange(line="passages", passage_item_id=item_id)
            for item_id in map(str, draft.passage_item_ids)
            if versions.get(item_id) != old.get(item_id)
        ]
    draft.passage_versions = versions
    if not changes:
        if old and versions != old:
            draft.revision += 1
        return False
    draft.line_changes = [*draft.line_changes, *(change.model_dump() for change in changes)]
    draft.revision += 1
    # The note is about the old content.
    draft.expert_note = None
    return True


# The draft


def _there(now: datetime) -> ColumnElement[bool]:
    """Tell if a draft exists for a user. The worker deletes an expired draft later."""
    return or_(ForgeDraft.state != "temp", ForgeDraft.expires_at > now)


def _expert_areas(session: Session, user: User) -> list[str]:
    return [area for role, area in user_roles(session, user) if role == "expert" and area]


def _in_review(session: Session, expert: User) -> ColumnElement[bool]:
    return and_(
        ForgeDraft.state == "expert_review", ForgeDraft.area.in_(_expert_areas(session, expert))
    )


def get_draft(
    session: Session, draft_id: uuid.UUID, actor: User, *, lock: bool = False
) -> ForgeDraft:
    """Give a draft of the actor, or a draft that waits for an expert of the area.

    A draft of another person does not exist. `lock` is for a change.
    """
    query = select(ForgeDraft).where(
        ForgeDraft.id == draft_id,
        _there(datetime.now(UTC)),
        or_(ForgeDraft.owner_id == actor.id, _in_review(session, actor)),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    draft = session.execute(query).scalar_one_or_none()
    if draft is None:
        raise AppError(404, "not_found", "The draft does not exist.")
    return draft


def list_drafts(session: Session, owner: User) -> list[ForgeDraft]:
    """List the open drafts of the user, and the newest stored ones."""
    query = select(ForgeDraft).where(ForgeDraft.owner_id == owner.id, _there(datetime.now(UTC)))
    query = query.order_by(ForgeDraft.state == "stored", ForgeDraft.created_at.desc())
    return list(session.execute(query.limit(2 * MAX_OPEN)).scalars())


def list_reviews(session: Session, expert: User) -> list[ForgeDraft]:
    """List the drafts of other persons that wait for this expert. The oldest come first."""
    query = select(ForgeDraft).where(_in_review(session, expert), ForgeDraft.owner_id != expert.id)
    query = query.order_by(ForgeDraft.created_at, ForgeDraft.id)
    return list(session.execute(query.limit(2 * MAX_OPEN)).scalars())


@dataclass(frozen=True)
class Judging:
    """What a person knows about the judgements of some drafts, by the id of the draft."""

    # The person must judge the verses first (R5). The text of the draft does not show.
    waiting: set[uuid.UUID]
    # No released verse supports the draft. So there is nothing to judge.
    no_source: set[uuid.UUID]
    # The judgement of the expert. The owner sees the newest one after the review.
    texts: dict[uuid.UUID, str]


def judging(session: Session, drafts: Sequence[ForgeDraft], viewer: User) -> Judging:
    rows = session.execute(
        select(ForgeJudgement)
        .where(ForgeJudgement.draft_id.in_([draft.id for draft in drafts]))
        .order_by(ForgeJudgement.at)
    ).scalars()
    owned = {draft.id: draft.state for draft in drafts if draft.owner_id == viewer.id}
    texts = {
        row.draft_id: row.text
        for row in rows
        if (
            owned[row.draft_id] != "expert_review"
            if row.draft_id in owned
            else row.expert_id == viewer.id
        )
    }
    used = {item_id for draft in drafts for item_id in draft.passage_item_ids}
    query = public_passages(session).with_only_columns(Passage.item_id)
    released = set(session.execute(query.where(Passage.item_id.in_(used))).scalars())
    no_source = {draft.id for draft in drafts if released.isdisjoint(draft.passage_item_ids)}
    waiting = {draft.id for draft in drafts} - owned.keys() - texts.keys() - no_source
    return Judging(waiting, no_source, texts)


def check_judged(session: Session, draft: ForgeDraft, viewer: User) -> None:
    """Refuse a step of an expert who did not judge the verses."""
    if draft.id in judging(session, [draft], viewer).waiting:
        message = "Read the verses, and record your judgement first."
        raise AppError(409, "judgement_required", message)


def judge(session: Session, draft: ForgeDraft, expert: User, text: str) -> None:
    """Keep what the expert says about the verses, before the draft shows. It cannot change."""
    _check_expert(session, draft, expert)
    found = judging(session, [draft], expert)
    if draft.id in found.texts:
        raise AppError(409, "already_judged", "You cannot change your judgement.")
    if draft.id not in found.waiting:
        raise AppError(409, "judgement_not_needed", "The draft has no released verse to judge.")
    session.add(ForgeJudgement(draft_id=draft.id, expert_id=expert.id, text=text))
    session.flush()
    _record(session, draft, "judgement", expert)


def sources(session: Session, item_ids: Sequence[uuid.UUID]) -> list[dict[str, Any]]:
    """Give the released passages, with one translation each, in the same sequence."""
    found = session.execute(public_passages(session).where(Passage.item_id.in_(item_ids)))
    rows = {row.item_id: row for row in found.scalars()}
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
            "item_id": item_id,
            "ref": rows[item_id].ref,
            "text": rows[item_id].text_dev,
            "translation": translations.get(item_id),
        }
        for item_id in item_ids
        if item_id in rows
    ]


def find_passages(session: Session, ref: str) -> list[dict[str, Any]]:
    """Give the released verse of each edition for a reference, for example "BG 2.47"."""
    parsed = parse_reference(session, ref)
    if parsed is None:
        raise AppError(422, "invalid_reference", "Write a reference, for example BG 2.47.")
    editions = {
        item_id: {"edition_code": code, "edition_title": title}
        for item_id, code, title in session.execute(
            public_passages(session)
            .join(Edition, Edition.id == Passage.edition_id)
            .join(Source, Source.id == Edition.source_id)
            .with_only_columns(Passage.item_id, Edition.code, Edition.title)
            .where(
                Source.code == parsed.source_code,
                Passage.chapter == parsed.chapter,
                Passage.verse == parsed.verse,
            )
            .order_by(Edition.code)
        )
    }
    return [{**row, **editions[row["item_id"]]} for row in sources(session, list(editions))]


def _record(session: Session, draft: ForgeDraft, action: str, actor: User) -> None:
    """Write the audit row. It shows no content, because the draft is private."""
    record(
        session,
        actor_id=actor.id,
        actor_role=role_of(session, actor),
        action=f"forge.{action}",
        target_type="forge_draft",
        target_id=str(draft.id),
    )


def _new_end() -> datetime:
    return datetime.now(UTC) + timedelta(days=DRAFT_DAYS)


def start_draft(
    session: Session,
    owner: User,
    passage_item_ids: Sequence[uuid.UUID],
    area: str,
    label: str | None = None,
) -> ForgeDraft:
    """Start a temporary draft from released passages."""
    if area not in AREAS:
        raise AppError(422, "invalid_data", "The area is not known.")
    item_ids = list(dict.fromkeys(passage_item_ids))
    found = sources(session, item_ids)
    if not item_ids or len(found) != len(item_ids):
        raise AppError(422, "passage_not_released", "Select one or more released passages.")
    # Two parallel requests must not pass the limit. The lock ends with the transaction.
    session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"forge:{owner.id}", 0)))
    )
    count = select(func.count()).where(
        ForgeDraft.owner_id == owner.id,
        ForgeDraft.state != "stored",
        _there(datetime.now(UTC)),
    )
    if session.execute(count).scalar_one() >= MAX_OPEN:
        raise AppError(
            409, "too_many_drafts", f"You have {MAX_OPEN} open drafts. Store or reject one first."
        )
    refs = ", ".join(passage["ref"] for passage in found)
    draft = ForgeDraft(
        owner_id=owner.id,
        label=label or f"Rule from {refs}"[:MAX_LABEL],
        area=area,
        passage_item_ids=item_ids,
        expires_at=_new_end(),
    )
    session.add(draft)
    session.flush()
    _record(session, draft, "start", owner)
    return draft


def _open_changes(
    old: Sequence[LineChange],
    lines: Mapping[str, Any],
    new: Sequence[LineChange],
    is_part: Callable[[LineChange], bool],
) -> list[LineChange]:
    """Join the records of the changes after an edit of one part of the draft.

    An old record of this part stays while the line has a text and no new support.
    """

    def is_open(change: LineChange) -> bool:
        if change in new:
            return False
        if change.line == "evidence_groups":
            return all(change.passage_item_id not in group for group in lines[change.line])
        line = lines.get(change.line)
        return (
            line is not None
            and line["text"] != NOT_STATED
            and line["label"] == "INFERENCE"
            and line["passage_item_id"] is None
        )

    return [change for change in old if not is_part(change) or is_open(change)] + list(new)


def edit_draft(
    session: Session, draft: ForgeDraft, actor: User, revision: int | None = None, **fields: Any
) -> ForgeDraft:
    """Change some parts of a temporary draft: label, connection, claims, rule, doubts, and
    counter_cases. The service examines the lines and the form of the rule.

    `revision` is the one that the page read. An old page must not replace a newer text.
    """
    _check_owner(draft, actor)
    if draft.state != "temp":
        raise _wrong_state(draft)
    if revision is not None and revision != draft.revision:
        raise AppError(409, "stale_version", "The draft changed. Read it again.")
    changes = [LineChange(**change) for change in draft.line_changes]
    if "claims" in fields:
        fields["claims"], more = _check_claims(session, fields["claims"], draft.passage_item_ids)
        claims = {f"claims.{number}": c for number, c in enumerate(fields["claims"], start=1)}
        changes = _open_changes(changes, claims, more, lambda c: c.line.startswith("claims."))
    if "rule" in fields:
        rule = dict(fields["rule"])
        if not rule.get("evidence_groups"):
            # The rule comes from all the passages of the draft.
            rule["evidence_groups"] = [[str(item_id) for item_id in draft.passage_item_ids]]
        rule, more = check_lines(session, rule, draft.passage_item_ids)
        rule = fields["rule"] = checked_data(session, "rule", rule)
        lines = {**rule, **item_lines(rule)}
        # The first part of the place of a line is the name of a field.
        changes = _open_changes(changes, lines, more, lambda c: c.line.split(".")[0] in rule)
    for name, value in fields.items():
        setattr(draft, name, value)
    draft.line_changes = [change.model_dump() for change in changes]
    draft.revision += 1
    # The note is about the old content.
    draft.expert_note = None
    _end_llm_step(draft)
    session.flush()
    return draft


# The states


def _wrong_state(draft: ForgeDraft) -> AppError:
    message = f"This step is not possible in the state {draft.state}."
    return AppError(409, "wrong_state", message)


def _check_owner(draft: ForgeDraft, actor: User) -> None:
    if draft.owner_id != actor.id:
        raise AppError(403, "forbidden", "Only the owner can change the draft.")


def _check_expert(session: Session, draft: ForgeDraft, actor: User) -> None:
    if draft.owner_id == actor.id:
        raise AppError(403, "author_cannot_approve", "The owner cannot approve the draft.")
    if draft.area not in _expert_areas(session, actor):
        raise AppError(403, "forbidden", "Only an expert of the area can decide on the draft.")


def _make_temporary(draft: ForgeDraft) -> None:
    """Give the draft back to its owner. A changed draft needs a new approval."""
    draft.state = "temp"
    draft.expert_id = None
    draft.expires_at = _new_end()


def advance(session: Session, draft: ForgeDraft, action: Action, actor: User) -> ForgeDraft:
    """Change the state of a draft. Examine its content again. `reject` deletes the draft.

    An approval is only for the content that the expert read (Ruling K61). If the content changed,
    the action does not occur. An expert must read the new content first: the draft stays in
    `expert_review`, or it becomes `temp` again with no approval. The function returns this draft
    and raises no error, because an error would remove the change. The caller examines the state.
    """
    if action in ("expert_approve", "expert_return"):
        _check_expert(session, draft, actor)
    else:
        _check_owner(draft, actor)
    before, after = _CHANGES[action]
    if draft.state not in before:
        raise _wrong_state(draft)
    if action == "reject":
        _record(session, draft, action, actor)
        session.delete(draft)
        session.flush()
        return draft
    if _check_again(session, draft) and action in _NEED_SAME_CONTENT and draft.state != "temp":
        _record(session, draft, "content_changed", actor)
        if action != "expert_approve":
            _make_temporary(draft)
        session.flush()
        return draft
    _record(session, draft, action, actor)
    draft.state = after or draft.state
    if after:
        _end_llm_step(draft)
    if action == "expert_approve":
        draft.expert_id = actor.id
    if after == "temp":
        _make_temporary(draft)
    if action == "keep":
        draft.expires_at = _new_end()
    session.flush()
    return draft


def ask_expert(
    session: Session, draft: ForgeDraft, owner: User, questions: Sequence[str]
) -> ForgeDraft:
    """Show the draft to the experts of its area, with the questions of the owner."""
    if draft.rule is None:
        raise _no_rule()
    advance(session, draft, "ask_expert", owner)
    draft.questions = list(questions)
    # The expert reads the present versions. So an old record of a new version tells nothing.
    draft.line_changes = [c for c in draft.line_changes if c["line"] != "passages"]
    session.flush()
    return draft


def expert_decision(
    session: Session,
    draft: ForgeDraft,
    expert: User,
    approve: bool,
    note: str | None,
    revision: int,
) -> ForgeDraft:
    """Approve the draft, or give it back to the owner. `revision` is the one the expert read.

    If a passage changed, there is no decision: the draft stays in `expert_review`. See advance.
    """
    if revision != draft.revision:
        raise AppError(409, "stale_version", "The owner changed the draft. Read it again.")
    advance(session, draft, "expert_approve" if approve else "expert_return", expert)
    if draft.state == "expert_review":
        return draft
    draft.expert_note = note
    session.flush()
    return draft


def _check_library(session: Session, actor: User, library: Library) -> None:
    held = {role for role, _ in user_roles(session, actor)}
    if library == "shared" and not held & {"developer", "superadmin"}:
        raise AppError(403, "forbidden", "You can store a rule only in your personal library.")


def store(session: Session, draft: ForgeDraft, owner: User, library: Library) -> ForgeDraft:
    """Make a rule from a draft that the owner approved.

    A personal rule is active immediately, only for its owner. Its status `approved` shows the
    approval of the expert. A shared rule is a new draft item with the usual review and release.
    If the content changed after the approval, there is no rule, and the draft is temporary.
    """
    _check_library(session, owner, library)
    advance(session, draft, "store", owner)
    if draft.state != "stored":
        return draft
    if draft.rule is None:
        raise _no_rule()
    if not draft.rule["evidence_groups"]:
        raise AppError(409, "no_evidence", "No released passage supports this rule now.")
    node = create_item(
        session,
        type="rule",
        label=draft.label,
        data=draft.rule,
        area=draft.area,
        actor=owner,
        library=library,
        reason="From the Rule Forge.",
    )
    if library == "personal":
        node.status = "approved"
    draft.node_code = node.code
    session.flush()
    return draft


def decide(
    session: Session,
    draft: ForgeDraft,
    owner: User,
    choice: Choice,
    library: Library = "personal",
) -> ForgeDraft:
    """Do what the owner selects: store the rule, change the draft, reject it, or keep it.

    `edit` makes the draft temporary again. `keep` gives 30 more days. If the content changed after
    the approval, `store` and `keep` also make the draft temporary. See advance.
    """
    if choice != "store":
        return advance(session, draft, choice, owner)
    _check_library(session, owner, library)
    advance(session, draft, "user_approve", owner)
    if draft.state != "user_approved":
        return draft
    return store(session, draft, owner, library)


def expire_drafts(session: Session, now: datetime | None = None) -> int | None:
    """Delete the expired temporary drafts. Give their number, or None if the job ran today.

    The audit row keeps the time of the last run, so a restart of the worker changes nothing.
    """
    now = now or datetime.now(UTC)
    last = select(func.max(AuditEntry.at)).where(AuditEntry.action == "forge.expire")
    done = session.execute(last).scalar_one()
    if done is not None and now - done < timedelta(days=1):
        return None
    deleted = session.execute(
        delete(ForgeDraft)
        .where(ForgeDraft.state == "temp", ForgeDraft.expires_at <= now)
        .returning(ForgeDraft.id)
    )
    count = len(deleted.all())
    record(
        session,
        actor_id=None,
        actor_role=None,
        action="forge.expire",
        target_type="forge_draft",
        target_id="expired",
        reason=f"Expired drafts: {count}",
    )
    return count


# The conflicts


def _no_rule() -> AppError:
    return AppError(409, "no_rule", "Write the rule of the draft first.")


def find_conflicts(
    session: Session, draft: ForgeDraft, actor: User, embedder: Embedder | None = None
) -> list[Conflict]:
    """Give the rules about the same subject, and the rules that contradict one of them.

    These are only candidates. Only the owner sees their personal rules in the list. The list does
    not show a rule with a blocked topic, because the engine also hides it.
    """
    if draft.rule is None:
        raise _no_rule()
    user_id = actor.id if actor.id == draft.owner_id else None
    texts = [draft.rule[name]["text"] for name in _SUBJECT_LINES]
    query = " ".join([draft.label, *(text for text in texts if text != NOT_STATED)])[:MAX_QUERY]
    selection = select_rules(
        session, query, {}, user_id=user_id, use_graph=False, embedder=embedder
    )
    reasons = {candidate.item_id: candidate.reasons for candidate in selection.candidates}
    rules = eligible_rules(session, user_id)
    links = session.execute(
        public_links(session)
        .where(
            Link.type == "contradicts",
            or_(Link.from_item_id.in_(reasons), Link.to_item_id.in_(reasons)),
        )
        .order_by(Link.created_at, Link.item_id)
    ).scalars()
    against: dict[uuid.UUID, list[str]] = {item_id: [] for item_id in reasons}
    for row in links:
        for start, end in (
            (row.from_item_id, row.to_item_id),
            (row.to_item_id, row.from_item_id),
        ):
            if start in rules and end in rules:
                against.setdefault(start, []).append(rules[end].code)
    safe = {item_id for item_id in against if is_safe(session, rules[item_id])}
    safe_codes = {rules[item_id].code for item_id in safe}
    return [
        Conflict(
            item_id=item_id,
            version=rules[item_id].version,
            code=rules[item_id].code,
            label=rules[item_id].label,
            reasons=reasons.get(item_id, []),
            do=rules[item_id].data["do"]["text"],
            do_not=rules[item_id].data["do_not"]["text"],
            contradicts=[code for code in codes if code in safe_codes],
        )
        for item_id, codes in against.items()
        if item_id in safe
    ]


# The LLM


class LlmLine(BaseModel):
    text: str = NOT_STATED
    # The number of the passage in the prompt. A small LLM cannot copy an id without errors.
    passage: int | None = None
    label: str = "INFERENCE"


class _LlmClaims(BaseModel):
    claims: list[LlmLine]
    connection: str | None = None


class _LlmRule(BaseModel):
    label: str = NOT_STATED
    doubts: list[str] = []
    counter_cases: list[str] = []


LLM_LINES: dict[str, Any] = {name: (LlmLine, LlmLine()) for name in RULE_LINES}
LlmRuleLines = create_model("LlmRuleLines", __base__=_LlmRule, **LLM_LINES)


class LlmStepLines(BaseModel):
    action: LlmLine
    why: LlmLine = LlmLine()
    when: LlmLine = LlmLine()
    where: LlmLine = LlmLine()
    how: LlmLine = LlmLine()
    use: LlmLine = LlmLine()
    result: LlmLine = LlmLine()
    caution: LlmLine = LlmLine()


class LlmProcedure(LlmRuleLines):
    purpose: LlmLine = LlmLine()
    materials: list[LlmLine] = []
    steps: list[LlmStepLines] = []


def _no_llm_draft() -> AppError:
    message = "The LLM gave no draft. Write this part by hand, or try again later."
    return AppError(503, "llm_unavailable", message)


def llm_step_limit() -> timedelta:
    """Give the longest time of a step: two calls of the LLM, and the work before and after."""
    return timedelta(seconds=2 * get_settings().llm_timeout + 60)


def llm_state(draft: ForgeDraft) -> tuple[LlmStep, datetime] | str | None:
    """Give the step that runs now with its start, or the error code of the last step."""
    if draft.llm_step is None or draft.llm_started_at is None:
        return draft.llm_error
    if datetime.now(UTC) - draft.llm_started_at >= llm_step_limit():
        # The process stopped during the step.
        return _no_llm_draft().code
    return ("claims" if draft.llm_step == "claims" else "rule"), draft.llm_started_at


def _end_llm_step(draft: ForgeDraft, error: str | None = None) -> None:
    draft.llm_step = draft.llm_started_at = None
    draft.llm_error = error


class SafeTexts:
    """Make the texts of the LLM about some passages safe. Each passage has the form of sources."""

    def __init__(self, session: Session, passages: Sequence[Mapping[str, Any]]) -> None:
        self.session = session
        self.passages = passages
        self.verses = [passage["text"] for passage in passages]

    def shown(self) -> list[dict[str, Any]]:
        """Give the passages for the prompt. The LLM names a passage with its number."""
        return [
            {"number": number, **{key: row[key] for key in ("ref", "text", "translation")}}
            for number, row in enumerate(self.passages, start=1)
        ]

    def text(self, value: str) -> str:
        """Remove each verse that is not a verse of the draft, and each text with a blocked topic.

        Only the locked patterns examine the text (Ruling K60).
        """
        if not is_storable(value):
            return NOT_STATED
        text = guard_source_text(value[:MAX_LLM_TEXT], self.verses).text.strip()
        # Only a verse end can stay after the guard.
        if not any(char.isalnum() for char in text):
            return NOT_STATED
        return text if check_texts(self.session, [text], None).allowed else NOT_STATED

    def texts(self, values: Sequence[str]) -> list[str]:
        found = [self.text(value) for value in values[:MAX_LLM_ITEMS]]
        return [text for text in found if text != NOT_STATED]

    def line(self, line: LlmLine) -> dict[str, Any]:
        text = self.text(line.text)
        if text == NOT_STATED:
            return Line().model_dump(mode="json")
        known = line.passage is not None and 1 <= line.passage <= len(self.passages)
        return {
            "text": text,
            "label": line.label if line.label in ("TEXT", "COMMENTATOR") else "INFERENCE",
            "passage_item_id": str(self.passages[line.passage - 1]["item_id"])
            if known and line.passage
            else None,
        }

    def steps(
        self, steps: Sequence[LlmStepLines], first: int = 1
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Give the safe steps. Tell also which texts are not there. `first` is the first number.

        The id of a step has its number in the reply. So a gap in the sequence shows.
        """
        found, gaps = [], []
        for number, step in enumerate(steps[:MAX_STEPS], start=first):
            lines = {name: self.line(getattr(step, name)) for name in STEP_LINES}
            if lines["action"]["text"] == NOT_STATED:
                gaps.append(
                    f"The step {number} is not in the draft, because its action is empty or is"
                    " not permitted. Read the passages, and write this step."
                )
                continue
            gaps += [
                f"The line '{name}' of the step {number} is not in the draft, because its text is"
                " not permitted. Read the passages, and write this line."
                for name, line in lines.items()
                if line["text"] == NOT_STATED
                and getattr(step, name).text.strip() not in ("", NOT_STATED)
            ]
            found.append({"id": f"step-{number}", **lines})
        return found, gaps

    def procedure(self, reply: LlmProcedure, first: int = 1) -> tuple[dict[str, Any], list[str]]:
        """Give the fields that only a procedure has. Tell also which texts are not there."""
        steps, gaps = self.steps(reply.steps, first)
        materials = [self.line(line) for line in reply.materials[:MAX_LLM_ITEMS]]
        return {
            "rule_type": "PROCEDURE",
            "purpose": self.line(reply.purpose),
            "materials": [line for line in materials if line["text"] != NOT_STATED],
            "steps": steps,
        }, gaps


class _Writer(SafeTexts):
    """Ask the LLM about the passages of a draft, and make its texts safe.

    The LLM can need some minutes. So `ask` ends the transaction first, and the step holds no lock
    and no connection of the database. After it, `lock` examines that the draft is the same.
    The draft tells that the step runs. So a page that did not get the answer reads the draft again.
    """

    def __init__(
        self, session: Session, draft: ForgeDraft, owner: User, llm: LlmClient, step: LlmStep
    ) -> None:
        _check_owner(draft, owner)
        # Two requests at the same time must not start two steps.
        draft = get_draft(session, draft.id, owner, lock=True)
        if draft.state != "temp":
            raise _wrong_state(draft)
        if isinstance(llm_state(draft), tuple):
            message = "The LLM writes a part of this draft now. Wait for the result."
            raise AppError(409, "llm_step_runs", message)
        self.draft_id = draft.id
        self.revision = draft.revision
        self.llm = llm
        super().__init__(session, sources(session, draft.passage_item_ids))
        if not self.passages:
            message = "The draft has no released passage now. The LLM needs one."
            raise AppError(409, "passage_not_released", message)
        self.started = datetime.now(UTC)
        draft.llm_step, draft.llm_started_at, draft.llm_error = step, self.started, None
        session.flush()

    def lock(self, owner: User) -> ForgeDraft:
        """Lock the draft for the change. A text for an old revision must not replace a new one."""
        draft = get_draft(self.session, self.draft_id, owner, lock=True)
        same = (draft.revision, draft.state, draft.llm_started_at)
        if same != (self.revision, "temp", self.started):
            message = "The draft changed while the LLM wrote this part. Read it again."
            raise AppError(409, "stale_version", message)
        return draft

    def fail(self, error: str) -> None:
        """End the step with an error, if no other action ended it."""
        query = select(ForgeDraft).where(
            ForgeDraft.id == self.draft_id, ForgeDraft.llm_started_at == self.started
        )
        draft = self.session.execute(query.with_for_update()).scalar_one_or_none()
        if draft is not None:
            _end_llm_step(draft, error)

    def ask[T: BaseModel](self, prompt: Prompt, data: dict[str, Any], schema: type[T]) -> T:
        shown = self.shown()
        self.session.commit()
        try:
            return self.llm.complete_json(prompt, {"passages": shown, **data}, schema)
        except LlmError:
            raise _no_llm_draft() from None


@contextmanager
def _llm_step(
    session: Session, draft: ForgeDraft, owner: User, llm: LlmClient, step: LlmStep
) -> Iterator[_Writer]:
    """Do one step of the LLM. After an error, the draft keeps the error code for the page."""
    writer = _Writer(session, draft, owner, llm, step)
    try:
        yield writer
    except Exception as error:
        session.rollback()
        writer.fail(error.code if isinstance(error, AppError) else _no_llm_draft().code)
        # The request rolls back after the error.
        session.commit()
        raise


def draft_claims(session: Session, draft: ForgeDraft, owner: User, llm: LlmClient) -> ForgeDraft:
    """Let the LLM tell what each verse says, and why the verses belong together."""
    with _llm_step(session, draft, owner, llm, "claims") as writer:
        reply = writer.ask(load_prompt("forge_claims"), {}, _LlmClaims)
        draft = writer.lock(owner)
        lines = [writer.line(claim) for claim in reply.claims[:MAX_LLM_ITEMS]]
        claims = [line for line in lines if line["text"] != NOT_STATED]
        if not claims:
            # An empty reply must not replace the claims of the user.
            raise _no_llm_draft()
        fields: dict[str, Any] = {"claims": claims}
        if reply.connection in CONNECTIONS:
            fields["connection"] = reply.connection
        return edit_draft(session, draft, owner, **fields)


def draft_rule(
    session: Session, draft: ForgeDraft, owner: User, llm: LlmClient, *, procedure: bool = False
) -> ForgeDraft:
    """Let the LLM write the lines of the rule, the doubts, and the counter-cases.

    The LLM writes no condition expression. The type and the expressions of the user stay.
    With `procedure`, the draft becomes a PROCEDURE, and the LLM also writes its steps, materials,
    and purpose. If the draft has steps, these three parts stay as the person wrote them.
    """
    new_steps = procedure and not (draft.rule or {}).get("steps")
    with _llm_step(session, draft, owner, llm, "rule") as writer:
        data = {
            "connection": draft.connection,
            "claims": [{"text": claim["text"], "label": claim["label"]} for claim in draft.claims],
        }
        reply: Any = (
            writer.ask(load_prompt("forge_procedure"), data, LlmProcedure)
            if new_steps
            else writer.ask(load_prompt("forge_rule"), data, LlmRuleLines)
        )
        draft = writer.lock(owner)
        lines = {name: writer.line(getattr(reply, name)) for name in RULE_LINES}
        procedure_fields, gaps = writer.procedure(reply) if new_steps else ({}, [])
        if (
            not procedure_fields["steps"]
            if new_steps
            else all(line["text"] == NOT_STATED for line in lines.values())
        ):
            # An empty reply must not replace the lines of the user.
            raise _no_llm_draft()
        rule = {**(draft.rule or {"rule_type": "INTERPRETIVE"}), **lines, **procedure_fields}
        fields: dict[str, Any] = {
            "rule": rule,
            "doubts": [*gaps, *writer.texts(reply.doubts)][:MAX_LLM_ITEMS],
            "counter_cases": writer.texts(reply.counter_cases),
        }
        label = writer.text(reply.label)[:MAX_LABEL]
        if label != NOT_STATED:
            fields["label"] = label
        return edit_draft(session, draft, owner, **fields)
