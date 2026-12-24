"""New information about the active rules: the updates, the suspension, and the rollback.

The active version stays in the answers with the mark "update pending" (status `stale`) until a new
version is released. An update never changes a version: it opens a draft with the usual review and
release. The functions work for each type of item, because a claim also depends on a passage.
"""

import hashlib
import uuid
from collections.abc import Collection, Sequence
from typing import Any, Literal

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, aliased

from app.errors import AppError
from app.modules.audit.service import canonical_json, record
from app.modules.auth.models import User
from app.modules.bin.models import BinItem
from app.modules.engine.select import PERSONAL_STATUSES, cited_passages
from app.modules.knowledge.links import evidence_states
from app.modules.knowledge.models import (
    ACTIVE_STATUSES,
    Node,
    RuleUpdate,
    Trigger,
    UpdateDecision,
    UpdateKind,
)
from app.modules.knowledge.service import (
    LIST_LIMIT,
    check_role,
    create_item,
    has_high_risk,
    new_version,
    risk_of,
    role_of,
)
from app.modules.knowledge.types import Line, map_lines
from app.modules.releases.service import content_sha256, public_passages
from app.modules.review.models import ReviewItem
from app.modules.review.service import (
    approver_role,
    not_judged,
    open_item,
    open_questions,
    waiting_reviews,
)
from app.modules.review.service import decide as decide_review
from app.modules.texts.models import Passage

# A version with one of these statuses is not released, but it can be released later.
_OPEN_STATUSES = ("draft", "approved")
# What a delete of a passage does to an item: `suspended` if no evidence group stays complete.
Effect = Literal["suspended", "stale"]


# The active versions and their locks


def _active_versions(session: Session) -> list[Node]:
    """Give the version of each item that the engine uses, also of each personal item."""
    shared = select(Node).where(Node.library == "shared", Node.status.in_(ACTIVE_STATUSES))
    personal = (
        select(Node)
        .where(Node.library == "personal", Node.status != "draft")
        .ext(distinct_on(Node.item_id))
        .order_by(Node.item_id, Node.version.desc())
    )
    return [
        *session.execute(shared).scalars(),
        *(row for row in session.execute(personal).scalars() if row.status in PERSONAL_STATUSES),
    ]


def dependent_versions(session: Session, passage_item_ids: Collection[uuid.UUID]) -> list[Node]:
    """Give the active versions that cite one of the passages, in the sequence of the locks."""
    if not passage_item_ids:
        return []
    wanted = set(passage_item_ids)
    found = [row for row in _active_versions(session) if cited_passages(row) & wanted]
    return sorted(found, key=lambda row: str(row.item_id))


def dependents(session: Session, passage_item_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    return {row.item_id for row in dependent_versions(session, passage_item_ids)}


def lock_reviews(session: Session, item_ids: Collection[uuid.UUID]) -> None:
    """Lock the review items of some nodes. A decision locks its review item before the node."""
    session.execute(
        select(ReviewItem.id)
        .where(ReviewItem.item_type == "node", ReviewItem.item_id.in_(item_ids))
        .order_by(ReviewItem.item_id, ReviewItem.version)
        .with_for_update()
    )


def _lock_nodes(session: Session, item_ids: Collection[uuid.UUID]) -> None:
    for item_id in sorted(item_ids, key=str):
        session.execute(
            select(Node.id).where(Node.item_id == item_id).order_by(Node.version).with_for_update()
        )


def _versions(session: Session, item_id: uuid.UUID) -> list[Node]:
    """Read all the versions. After a lock, this query also finds a version that is new."""
    query = select(Node).where(Node.item_id == item_id).order_by(Node.version)
    return list(session.execute(query.execution_options(populate_existing=True)).scalars())


def _locked(session: Session, item_id: uuid.UUID) -> list[Node]:
    lock_reviews(session, [item_id])
    _lock_nodes(session, [item_id])
    return _versions(session, item_id)


def _active(versions: Sequence[Node]) -> Node | None:
    return next((row for row in versions if row.status in ACTIVE_STATUSES), None)


# The drafts


def _close_drafts(session: Session, versions: Sequence[Node], rule: Node, status: str) -> list[int]:
    """Close each version after the active one that could be released. Give their numbers."""
    closed = [
        row for row in versions if row.version > rule.version and row.status in _OPEN_STATUSES
    ]
    for row in closed:
        row.status = status
    numbers = [row.version for row in closed]
    session.execute(
        update(ReviewItem)
        .where(
            ReviewItem.item_type == "node",
            ReviewItem.item_id == rule.item_id,
            ReviewItem.version.in_(numbers),
        )
        .values(status=status)
    )
    session.flush()
    return numbers


def _point(session: Session, rule: Node, old: Collection[int], new: int) -> None:
    """Give the updates of the closed drafts the number of the new draft."""
    session.execute(
        update(RuleUpdate)
        .where(RuleUpdate.rule_item_id == rule.item_id, RuleUpdate.draft_version.in_(old))
        .values(draft_version=new)
    )


def _person_draft(
    session: Session, versions: Sequence[Node], rule: Node, data: dict[str, Any], *who: Any
) -> int:
    """Make a new draft with the data of a person. It has the place of each open draft."""
    closed = _close_drafts(session, versions, rule, "replaced")
    row = new_version(session, rule.item_id, versions[-1].version, data, *who)
    _point(session, rule, closed, row.version)
    return row.version


def _without(data: dict[str, Any], passage_item_id: uuid.UUID) -> dict[str, Any]:
    """Remove a passage from the evidence groups, and each line that comes from it."""
    removed = str(passage_item_id)

    def kept(_: str, line: dict[str, Any]) -> dict[str, Any]:
        if line.get("passage_item_id") == removed:
            return Line().model_dump(mode="json")
        return line

    result = map_lines(data, kept)
    if "evidence_groups" in data:
        groups = data["evidence_groups"]
        result["evidence_groups"] = [group for group in groups if removed not in group]
    return result


def _same_draft(session: Session, rule: Node, reason: str, without: uuid.UUID | None = None) -> int:
    """Open a draft with the same data, so that a person examines the rule again.

    An approval from before the change is not sufficient. So an open draft also gets a new version.
    `without` is a deleted passage. The draft does not depend on it.
    """
    versions = _versions(session, rule.item_id)
    latest = versions[-1]
    is_open = latest.version > rule.version and latest.status in _OPEN_STATUSES
    base = latest if is_open else rule
    # The new draft must not remove the request for an expert.
    asks_expert = is_open and has_high_risk(session, latest)
    closed = _close_drafts(session, versions, rule, "replaced")
    row = Node(
        item_id=rule.item_id,
        version=latest.version + 1,
        type=rule.type,
        code=rule.code,
        label=rule.label,
        data=base.data if without is None else _without(base.data, without),
        area=rule.area,
        status="draft",
        library=rule.library,
        # The author of the data stays the author. So this person cannot approve it.
        created_by=base.created_by,
        reason=reason,
    )
    session.add(row)
    session.flush()
    open_item(
        session,
        item_type="node",
        item_id=row.item_id,
        version=row.version,
        area=row.area,
        author_id=row.created_by,
        risk="high" if asks_expert else risk_of(row.type, row.area),
    )
    _point(session, rule, closed, row.version)
    return row.version


# The change of a source


def _hash(evidence: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(evidence).encode("utf-8")).hexdigest()


def _add_update(
    session: Session,
    rule: Node,
    *,
    trigger: str,
    kind: UpdateKind,
    evidence: dict[str, Any],
    draft_version: int | None,
) -> RuleUpdate:
    row = RuleUpdate(
        rule_item_id=rule.item_id,
        rule_version=rule.version,
        trigger=trigger,
        kind=kind,
        evidence=evidence,
        evidence_hash=_hash(evidence),
        draft_version=draft_version,
    )
    session.add(row)
    session.flush()
    return row


def _passage_evidence(session: Session, passage_item_id: uuid.UUID) -> dict[str, Any]:
    """Name the released text of a passage. A different text gives a different hash."""
    row = session.execute(
        public_passages(session).where(Passage.item_id == passage_item_id)
    ).scalar_one_or_none()
    if row is None:
        raise AppError(422, "passage_not_released", "The passage is not released.")
    return {
        "passage_item_id": str(passage_item_id),
        "version": row.version,
        "content_sha256": content_sha256(session, row),
    }


def mark_dependents_stale(
    session: Session,
    passage_item_id: uuid.UUID,
    reason: str,
    *,
    skip: Collection[uuid.UUID] = (),
) -> list[uuid.UUID]:
    """Mark each active item that cites a passage with a new text. Give the ids of the items.

    Each shared item gets a draft with an open review. A personal item is private, so it gets only
    the mark: its owner stops it, and makes a new draft in the Rule Forge.
    """
    ids = dependents(session, [passage_item_id]) - set(skip)
    if not ids:
        return []
    lock_reviews(session, ids)
    _lock_nodes(session, ids)
    evidence = _passage_evidence(session, passage_item_id)
    marked = []
    for rule in dependent_versions(session, [passage_item_id]):
        if rule.item_id not in ids:
            continue
        personal = rule.library == "personal"
        draft = None if personal else _same_draft(session, rule, reason)
        rule.status = "stale"
        session.flush()
        _add_update(
            session,
            rule,
            trigger="source_changed",
            kind="replaces_source_text",
            evidence=evidence,
            draft_version=draft,
        )
        marked.append((rule, draft))
    for rule, draft in marked:
        personal = rule.library == "personal"
        record(
            session,
            actor_id=None,
            actor_role=None,
            action="knowledge.stale",
            target_type="node",
            target_id=str(rule.item_id),
            reason=None if personal else reason,
            after=None if personal else {"version": rule.version, "draft_version": draft},
        )
    return [rule.item_id for rule, _ in marked]


# The delete of a source


def removal_effects(session: Session, passage_item_id: uuid.UUID) -> list[tuple[Node, Effect]]:
    """Tell what a delete of the passage does to each active item that cites it."""
    rows = dependent_versions(session, [passage_item_id])
    states = evidence_states(session, rows, without=passage_item_id)
    return [
        (row, "suspended")
        if row.type in ("rule", "claim") and states[row.item_id] == "incomplete"
        else (row, "stale")
        for row in rows
    ]


def remove_reference(session: Session, passage_item_id: uuid.UUID, bin_id: uuid.UUID) -> None:
    """Suspend or mark each active item that cites a deleted passage. The caller has the locks.

    An item with other evidence gets a draft without the passage. A suspended item stops with all
    its versions, as in `suspend`. Its update keeps the old statuses for a restore.
    """
    for rule, effect in removal_effects(session, passage_item_id):
        evidence: dict[str, Any] = {
            "passage_item_id": str(passage_item_id),
            "bin_id": str(bin_id),
        }
        draft = None
        if effect == "suspended":
            statuses = {}
            for row in _versions(session, rule.item_id):
                in_use = row.release_id is not None or row.library == "personal"
                if in_use and row.status in (*PERSONAL_STATUSES, "replaced"):
                    statuses[str(row.version)] = row.status
                    row.status = "suspended"
            evidence["statuses"] = statuses
        else:
            if rule.library == "shared":
                reason = "A person deleted a source passage of this item."
                draft = _same_draft(session, rule, reason, without=passage_item_id)
                evidence["draft"] = draft
            rule.status = "stale"
        session.flush()
        _add_update(
            session,
            rule,
            trigger="reference_removed",
            kind="replaces_source_text",
            evidence=evidence,
            draft_version=draft,
        )


def _removals(session: Session) -> list[RuleUpdate]:
    query = select(RuleUpdate).where(RuleUpdate.trigger == "reference_removed")
    return list(session.execute(query.order_by(RuleUpdate.at, RuleUpdate.id)).scalars())


def removed_items(
    session: Session, passage_item_id: uuid.UUID, bin_id: uuid.UUID
) -> set[uuid.UUID]:
    """Give the items that a restore of the passage must examine.

    A delete of a different passage possibly suspended an item that also cites this passage.
    """
    rows = _removals(session)
    found = {row.rule_item_id for row in rows if row.evidence["bin_id"] == str(bin_id)}
    for row in rows:
        if "statuses" in row.evidence and row.rule_item_id not in found:
            versions = _versions(session, row.rule_item_id)
            rule = next(v for v in versions if v.version == row.rule_version)
            if passage_item_id in cited_passages(rule):
                found.add(row.rule_item_id)
    return found


def restore_reference(session: Session, passage_item_id: uuid.UUID, bin_id: uuid.UUID) -> None:
    """Examine the evidence of the items again after a restore. The caller has the locks."""
    items = removed_items(session, passage_item_id, bin_id)
    in_bin = {
        str(row_id)
        for row_id in session.execute(
            select(BinItem.id).where(BinItem.restored_at.is_(None))
        ).scalars()
    }
    rows = _removals(session)
    for item_id in sorted(items, key=str):
        versions = _versions(session, item_id)
        own = [row for row in rows if row.rule_item_id == item_id]
        cause = next((row for row in own if "statuses" in row.evidence), None)
        if cause is not None:
            rule = next(v for v in versions if v.version == cause.rule_version)
            if evidence_states(session, [rule])[item_id] == "incomplete":
                # The item needs a different deleted passage also. So it stays suspended.
                own.remove(cause)
            else:
                _start_again(versions, cause)
        for row in own:
            if row.evidence["bin_id"] in in_bin:
                continue
            _close_unchanged_draft(session, versions, row)
            session.delete(row)
        session.flush()
        active = _active(versions)
        if active is not None:
            _refresh_mark(session, active)


def _start_again(versions: Sequence[Node], cause: RuleUpdate) -> None:
    """Give the versions the statuses from before the suspension."""
    # A person possibly released a newer version with other evidence during this time.
    has_newer = _active(versions) is not None
    for row in versions:
        status = cause.evidence["statuses"].get(str(row.version))
        if status is None or row.status != "suspended":
            continue
        row.status = "replaced" if has_newer and status in ACTIVE_STATUSES else status
    _forget_statuses(cause)


def _forget_statuses(cause: RuleUpdate) -> None:
    """Remove the old statuses. Without them, a restore starts no version."""
    cause.evidence = {key: value for key, value in cause.evidence.items() if key != "statuses"}


def _close_unchanged_draft(session: Session, versions: Sequence[Node], removal: RuleUpdate) -> None:
    """Close the draft without the passage, if no person changed it and no other update needs it."""
    draft = next((v for v in versions if v.version == removal.evidence.get("draft")), None)
    if draft is None or draft.status != "draft" or removal.draft_version != draft.version:
        return
    others = select(RuleUpdate.id).where(
        RuleUpdate.rule_item_id == draft.item_id,
        RuleUpdate.draft_version == draft.version,
        RuleUpdate.id != removal.id,
    )
    if session.execute(others.limit(1)).first() is None:
        _close_drafts(session, [draft], versions[0], "replaced")


# The updates


def _refresh_mark(session: Session, rule: Node) -> None:
    """Remove the mark if no new information waits.

    Only a release answers a new source text or a deleted source.
    """
    waits = select(RuleUpdate.id).where(
        RuleUpdate.rule_item_id == rule.item_id,
        RuleUpdate.rule_version == rule.version,
        or_(
            RuleUpdate.trigger.in_(("source_changed", "reference_removed")),
            (RuleUpdate.kind != "no_change")
            & func.coalesce(RuleUpdate.decision, "").not_in(("reject", "keep_both")),
        ),
    )
    if session.execute(waits.limit(1)).first():
        rule.status = "stale"
    else:
        rule.status = "released" if rule.library == "shared" else "approved"
    session.flush()


def propose_update(
    session: Session,
    rule_item_id: uuid.UUID,
    *,
    trigger: Trigger,
    kind: UpdateKind,
    evidence: str,
    actor: User,
    passage_item_id: uuid.UUID | None = None,
    data: dict[str, Any] | None = None,
) -> RuleUpdate | None:
    """Record new information about an active shared rule. `data` is the proposed new version.

    Give None if a person rejected an update of this rule with the same evidence.
    """
    versions = _locked(session, rule_item_id)
    if not versions or versions[0].library != "shared":
        raise AppError(404, "not_found", "The item does not exist.")
    rule = _active(versions)
    if rule is None:
        raise AppError(409, "not_active", "The item has no active version.")
    if kind == "no_change" and data is not None:
        raise AppError(422, "invalid_data", "The kind no_change has no new version.")
    found: dict[str, Any] = {"text": evidence}
    if passage_item_id is not None:
        found |= _passage_evidence(session, passage_item_id)
    same = session.execute(
        select(RuleUpdate.decision, RuleUpdate.rule_version).where(
            RuleUpdate.rule_item_id == rule_item_id, RuleUpdate.evidence_hash == _hash(found)
        )
    ).all()
    if any(decision == "reject" for decision, _ in same):
        return None
    if any(version == rule.version for _, version in same):
        raise AppError(409, "update_exists", "This version has an update with the same evidence.")
    draft = None
    if data is not None:
        draft = _person_draft(session, versions, rule, data, actor, evidence)
    row = _add_update(
        session, rule, trigger=trigger, kind=kind, evidence=found, draft_version=draft
    )
    _refresh_mark(session, rule)
    record(
        session,
        actor_id=actor.id,
        actor_role=role_of(session, actor),
        action="knowledge.update_propose",
        target_type="node",
        target_id=str(rule_item_id),
        after={"update": str(row.id), "kind": kind, "draft_version": draft},
    )
    return row


def check_draft(
    session: Session, update_id: uuid.UUID, draft_version: int | None, actor: User
) -> None:
    """Refuse a decision on a draft that the person did not read (Ruling K90).

    A person who must judge the sources first did not read the draft (R5).
    The lock stays until the end of the request. So no newer draft can come before the decision.
    """
    row = session.get(RuleUpdate, update_id)
    if row is None:
        raise AppError(404, "not_found", "The update does not exist.")
    versions = _locked(session, row.rule_item_id)
    session.refresh(row)
    if row.draft_version != draft_version:
        message = "The draft of the update changed. Read it again, then decide."
        raise AppError(409, "stale_version", message)
    # The same rule hides the text of the draft in the list. So a hidden draft takes no decision,
    # also if the review of the draft is closed and a newer draft waits.
    drafts = [node for node in versions if node.version == draft_version]
    if waiting_reviews(session, actor, "node", drafts):
        raise not_judged()


def decide_update(
    session: Session,
    update_id: uuid.UUID,
    decision: UpdateDecision,
    actor: User,
    reason: str | None = None,
    data: dict[str, Any] | None = None,
) -> RuleUpdate:
    """Decide on an update. No decision releases a version.

    `accept` leaves the draft in its review. `edit` replaces the draft with `data`. `reject` closes
    the draft, and the same evidence cannot come again. `keep_both` makes a separate rule from
    `data` or from the draft. `ask_expert` asks an expert, and the update waits for a decision.
    """
    row = session.get(RuleUpdate, update_id)
    if row is None:
        raise AppError(404, "not_found", "The update does not exist.")
    versions = _locked(session, row.rule_item_id)
    session.refresh(row)
    role = approver_role(session, actor, versions[0].area)
    if versions[0].library != "shared" or role is None:
        raise AppError(403, "forbidden", "You cannot decide on items in this area.")
    if row.decision not in (None, "ask_expert"):
        raise AppError(409, "already_decided", "The update has a decision.")
    rule = _active(versions)
    if rule is None or rule.version != row.rule_version:
        raise AppError(409, "stale_version", "The update is about a version that is not active.")
    draft = next(
        (v for v in versions if v.version == row.draft_version and v.status in _OPEN_STATUSES), None
    )
    if decision == "edit" and (data is None or row.kind == "no_change"):
        raise AppError(422, "invalid_data", "Give the data of the new version.")
    if data is not None and decision not in ("edit", "keep_both"):
        raise AppError(422, "invalid_data", "This decision has no data.")
    if draft is None and (
        (decision == "accept" and row.kind != "no_change")
        or (decision == "keep_both" and data is None)
    ):
        raise AppError(409, "no_draft", "The update has no draft. Give the data of a new version.")

    if decision == "edit" and data is not None:
        row.draft_version = _person_draft(session, versions, rule, data, actor, reason)
    elif decision == "keep_both":
        data = data if data is not None or draft is None else draft.data
        if draft is not None:
            _close_drafts(session, [draft], rule, "replaced")
        create_item(
            session,
            type=rule.type,
            label=rule.label,
            data=data or {},
            area=rule.area,
            actor=actor,
            reason=reason,
            # `data` can also be a copy. So the authors of the item stay authors (Ruling K110).
            source=draft or rule,
        )
    elif decision == "reject" and draft is not None:
        _close_drafts(session, [draft], rule, "rejected")
    elif decision == "ask_expert" and draft is not None and draft.status == "draft":
        review = session.execute(
            select(ReviewItem.id).where(
                ReviewItem.item_type == "node",
                ReviewItem.item_id == rule.item_id,
                ReviewItem.version == draft.version,
            )
        ).scalar_one()
        decide_review(session, review, actor, "ask_expert", reason)
    row.decision, row.decided_by, row.reason = decision, actor.id, reason
    session.flush()
    _refresh_mark(session, rule)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action=f"knowledge.update_{decision}",
        target_type="node",
        target_id=str(rule.item_id),
        reason=reason,
        after={"update": str(row.id), "draft_version": row.draft_version},
    )
    return row


def draft_rejected(
    session: Session, item_id: uuid.UUID, version: int, actor: User, reason: str | None
) -> None:
    """Reject the updates of a draft that a person rejected in the review."""
    rows = session.execute(
        select(RuleUpdate).where(
            RuleUpdate.rule_item_id == item_id,
            RuleUpdate.draft_version == version,
            func.coalesce(RuleUpdate.decision, "").not_in(("reject", "keep_both")),
        )
    ).scalars()
    updates = list(rows)
    if not updates:
        return
    _lock_nodes(session, [item_id])
    for row in updates:
        row.decision, row.decided_by, row.reason = "reject", actor.id, reason
    session.flush()
    rule = _active(_versions(session, item_id))
    if rule is not None:
        _refresh_mark(session, rule)


def list_updates(session: Session, offset: int, viewer: User | None = None) -> list[dict[str, Any]]:
    """List the updates that wait for a decision, with the old and the new version.

    A rule that only a delete suspended is also here. Its update still has the old statuses:
    `suspend` removes them, because then a person stopped the rule. No decision is possible on it.
    """
    old, new, active = aliased(Node), aliased(Node), aliased(Node)
    has_active = (
        select(active.id)
        .where(active.item_id == RuleUpdate.rule_item_id, active.status.in_(ACTIVE_STATUSES))
        .exists()
    )
    rows = session.execute(
        select(RuleUpdate, old, new)
        .join(
            old, (old.item_id == RuleUpdate.rule_item_id) & (old.version == RuleUpdate.rule_version)
        )
        .outerjoin(
            new,
            (new.item_id == RuleUpdate.rule_item_id) & (new.version == RuleUpdate.draft_version),
        )
        .where(
            old.library == "shared",
            or_(
                old.status.in_(ACTIVE_STATUSES),
                (old.status == "suspended") & RuleUpdate.evidence.has_key("statuses") & ~has_active,
            ),
            or_(RuleUpdate.decision.is_(None), RuleUpdate.decision == "ask_expert"),
        )
        .order_by(RuleUpdate.at.desc(), RuleUpdate.id)
        .offset(offset)
        .limit(LIST_LIMIT)
    )
    return _present_all(session, [(row, rule, draft) for row, rule, draft in rows], viewer)


type _Tests = dict[tuple[uuid.UUID, int], list[dict[str, Any]]]


def _test_results(session: Session, nodes: Collection[Node]) -> _Tests:
    """Give the newest run of each engine set in which the engine examined a version.

    The engine examines only released versions. So a draft has no results.
    """
    rows = session.execute(
        text(
            """
            WITH used AS (
                SELECT rule.key AS item_id, rule.value::integer AS version, test_results.run_id,
                    count(*) AS cases,
                    count(*) FILTER (WHERE passed) AS passed,
                    coalesce(array_agg(test_cases.key ORDER BY position)
                        FILTER (WHERE passed IS FALSE), '{}') AS failed
                FROM test_results
                JOIN test_cases ON test_cases.id = case_id,
                    jsonb_each_text(actual->'rule_versions') AS rule
                WHERE rule.key = ANY (:ids)
                GROUP BY rule.key, rule.value, test_results.run_id
            )
            SELECT DISTINCT ON (used.item_id, used.version, test_sets.name)
                CAST(used.item_id AS uuid) AS item_id, used.version AS rule_version, used.run_id,
                test_sets.name, test_sets.version AS set_version, test_runs.status,
                test_runs.created_at, used.cases, used.passed, used.failed
            FROM used
            JOIN test_runs ON test_runs.id = used.run_id
            JOIN test_sets ON test_sets.id = test_runs.set_id
            ORDER BY used.item_id, used.version, test_sets.name, test_runs.created_at DESC
            """
        ),
        {"ids": list({str(node.item_id) for node in nodes})},
    )
    found: _Tests = {}
    for row in rows:
        found.setdefault((row.item_id, row.rule_version), []).append(
            {
                "run_id": row.run_id,
                "set": row.name,
                "set_version": row.set_version,
                "status": row.status,
                "at": row.created_at,
                "cases": row.cases,
                "passed": row.passed,
                "failed": row.failed,
            }
        )
    return found


def _present_all(
    session: Session, rows: Sequence[tuple[RuleUpdate, Node, Node | None]], viewer: User | None
) -> list[dict[str, Any]]:
    """Give the updates. The number of queries does not depend on the number of updates."""
    drafts = [draft for _, _, draft in rows if draft is not None]
    # The drafts that the viewer must judge first (R5).
    waiting = waiting_reviews(session, viewer, "node", drafts)
    tests = _test_results(session, [*drafts, *(rule for _, rule, _ in rows)])
    ids = {uuid.UUID(row.evidence["bin_id"]) for row, _, _ in rows if "bin_id" in row.evidence}
    deletes = {
        str(item.id): item
        for item in session.execute(select(BinItem).where(BinItem.id.in_(ids))).scalars()
    }
    return [
        _present(row, rule, draft, waiting, tests, deletes.get(row.evidence.get("bin_id", "")))
        for row, rule, draft in rows
    ]


def _present(
    row: RuleUpdate,
    rule: Node,
    draft: Node | None,
    waiting: dict[uuid.UUID, uuid.UUID],
    tests: _Tests,
    removal: BinItem | None,
) -> dict[str, Any]:
    review = waiting.get(draft.id) if draft else None
    return {
        "id": row.id,
        "code": rule.code,
        "area": rule.area,
        "trigger": row.trigger,
        "kind": row.kind,
        # The text and the reason can tell the content of a draft that waits for a judgement.
        "evidence": {**row.evidence, "text": None}
        if review and "text" in row.evidence
        else row.evidence,
        "decision": row.decision,
        "reason": None if review else row.reason,
        "at": row.at,
        # The delete of a source that caused the update.
        "removal": removal
        and {
            "bin_id": removal.id,
            "ref": removal.ref,
            "reason": removal.reason,
            "at": removal.deleted_at,
        },
        "old": {
            "version": rule.version,
            "label": rule.label,
            "data": rule.data,
            "status": rule.status,
            "tests": tests.get((rule.item_id, rule.version), []),
        },
        "new": draft
        and {
            "version": draft.version,
            "label": None if review else draft.label,
            "data": None if review else draft.data,
            "status": draft.status,
            "tests": tests.get((draft.item_id, draft.version), []),
            "judgement_needed": review is not None,
            "review_item_id": review,
            "source_passage_ids": sorted(cited_passages(draft)) if review else [],
        },
    }


def show_update(session: Session, row: RuleUpdate, viewer: User | None = None) -> dict[str, Any]:
    versions = {node.version: node for node in _versions(session, row.rule_item_id)}
    shown = (row, versions[row.rule_version], versions.get(row.draft_version or 0))
    return _present_all(session, [shown], viewer)[0]


# The suspension and the rollback


def _shared_versions(session: Session, code: str) -> list[Node]:
    """Lock the versions of a shared item. A personal item does not exist here."""
    query = select(Node.item_id).where(Node.code == code, Node.library == "shared").limit(1)
    item_id = session.execute(query).scalar_one_or_none()
    if item_id is None:
        raise AppError(404, "not_found", "The item does not exist.")
    return _locked(session, item_id)


def suspend(session: Session, code: str, reason: str, actor: User) -> Node:
    """Remove a shared rule from the answers. The next request does not use it.

    As in stop_personal_rule, no version stays in use: each version that had a release becomes
    `suspended`. So an old answer also does not show the rule. Only a new release starts it again:
    the restore of a deleted reference does not start it, because its old statuses go away
    (Ruling K67). For this reason, a rule that a delete suspended can also be suspended.
    """
    role = check_role(session, actor, "superadmin")
    versions = _shared_versions(session, code)
    causes = [
        row
        for row in _removals(session)
        if row.rule_item_id == versions[0].item_id and "statuses" in row.evidence
    ]
    rule = _active(versions)
    if rule is None and causes:
        rule = next(row for row in versions if row.version == causes[-1].rule_version)
    if rule is None:
        raise AppError(409, "not_active", "The item has no active version.")
    before = rule.status
    for cause in causes:
        _forget_statuses(cause)
    for row in versions:
        if row.release_id is not None and row.status != "purged":
            row.status = "suspended"
    for review in open_questions(session, [rule.item_id]):
        review.status = "replaced"
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="knowledge.suspend",
        target_type="node",
        target_id=str(rule.item_id),
        reason=reason,
        before={"version": rule.version, "status": before},
        after={"version": rule.version, "status": rule.status},
    )
    return rule


def rollback(session: Session, code: str, to_version: int, reason: str, actor: User) -> Node:
    """Make a new draft with the data of an old version that had a release.

    The history stays. The draft has the usual review and release.
    """
    role = check_role(session, actor, "superadmin")
    versions = _shared_versions(session, code)
    old = next((row for row in versions if row.version == to_version), None)
    if old is None or old.release_id is None or old.status == "purged":
        raise AppError(404, "not_found", "The item has no released version with this number.")
    if old.status in ACTIVE_STATUSES:
        raise AppError(409, "already_active", "This version is the active one.")
    row = new_version(session, old.item_id, versions[-1].version, old.data, actor, reason)
    record(
        session,
        actor_id=actor.id,
        actor_role=role,
        action="knowledge.rollback",
        target_type="node",
        target_id=str(row.item_id),
        reason=reason,
        after={"to_version": to_version, "version": row.version},
    )
    return row
