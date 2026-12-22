import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import case, func, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import User
from app.modules.intake.models import Page
from app.modules.register.models import Edition, SourceFile
from app.modules.review.models import Approval, ReviewItem
from app.modules.texts.models import (
    REVIEW_MODELS,
    Commentary,
    Passage,
    TextVersion,
    Translation,
    select_text,
)

LIST_LIMIT = 50


def open_item(
    session: Session,
    *,
    item_type: str,
    item_id: uuid.UUID,
    version: int,
    area: str,
    author_id: uuid.UUID,
    risk: str = "normal",
) -> ReviewItem:
    item = ReviewItem(
        item_type=item_type,
        item_id=item_id,
        version=version,
        area=area,
        author_id=author_id,
        risk=risk,
        required_approvals=2 if risk == "high" else 1,
        status="open",
    )
    session.add(item)
    session.flush()
    return item


def _approver_role(session: Session, user: User, area: str) -> str | None:
    """Return the approver role of the user in the area, or None."""
    roles = user_roles(session, user)
    in_area = {role for role, role_area in roles if role_area == area}
    for role in ("expert", "reviewer"):
        if role in in_area:
            return role
    if "superadmin" in {role for role, _ in roles}:
        return "superadmin"
    return None


def _lock(session: Session, review_item_id: uuid.UUID) -> ReviewItem:
    item = session.execute(
        select(ReviewItem)
        .where(ReviewItem.id == review_item_id)
        .with_for_update()
        # Read the row again after the lock. An old object in the session can be out of date.
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if item is None:
        raise AppError(404, "not_found", "The review item does not exist.")
    return item


def _set_text_status(session: Session, item: ReviewItem, status: str) -> None:
    model = REVIEW_MODELS[item.item_type]
    row = session.execute(
        select_text(model).where(model.item_id == item.item_id, model.version == item.version)
    ).scalar_one()
    row.status = status


def _authors(session: Session, item: ReviewItem) -> set[uuid.UUID]:
    """Return the persons who cannot decide on the item because they made its text.

    A page text also has the authors of each version after the last approved version.
    """
    authors = {item.author_id}
    if item.item_type == "page_text":
        older = (TextVersion.item_id == item.item_id, TextVersion.version < item.version)
        approved = select(func.coalesce(func.max(TextVersion.version), 0)).where(
            *older, TextVersion.status == "approved"
        )
        query = select(TextVersion.created_by).where(
            *older, TextVersion.version > approved.scalar_subquery()
        )
        authors.update(session.execute(query).scalars())
    return authors


def decide(
    session: Session,
    review_item_id: uuid.UUID,
    approver: User,
    decision: str,
    note: str | None,
) -> ReviewItem:
    item = _lock(session, review_item_id)
    if approver.id in _authors(session, item):
        raise AppError(403, "author_cannot_approve", "The author cannot decide on this item.")
    role = _approver_role(session, approver, item.area)
    if role is None:
        raise AppError(403, "forbidden", "You cannot decide on items in this area.")
    if item.status != "open":
        raise AppError(409, "not_open", "The review item is closed.")
    if decision in ("approve", "reject"):
        done = session.execute(
            select(Approval.id).where(
                Approval.review_item_id == item.id,
                Approval.approver_id == approver.id,
                Approval.decision.in_(("approve", "reject")),
            )
        ).first()
        if done is not None:
            raise AppError(409, "already_decided", "You already decided on this item.")

    session.add(
        Approval(
            review_item_id=item.id, approver_id=approver.id, role=role, decision=decision, note=note
        )
    )
    session.flush()

    if decision == "ask_expert":
        item.risk = "high"
        item.required_approvals = 2
    elif decision == "reject":
        item.status = "rejected"
        _set_text_status(session, item, "rejected")
    elif decision == "approve" and _is_final(session, item):
        item.status = "approved"
        _set_text_status(session, item, "approved")
    session.flush()

    record(
        session,
        actor_id=approver.id,
        actor_role=role,
        action=f"review.{decision}",
        target_type="review_item",
        target_id=str(item.id),
        after={"decision": decision, "note": note, "status": item.status, "risk": item.risk},
    )
    return item


def _is_final(session: Session, item: ReviewItem) -> bool:
    count = session.execute(
        select(func.count(func.distinct(Approval.approver_id))).where(
            Approval.review_item_id == item.id, Approval.decision == "approve"
        )
    ).scalar_one()
    if count < item.required_approvals:
        return False
    if item.risk != "high":
        return True
    expert = session.execute(
        select(Approval.id).where(
            Approval.review_item_id == item.id,
            Approval.decision == "approve",
            Approval.role == "expert",
        )
    ).first()
    return expert is not None


def _verses(
    session: Session, passage_item_ids: set[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, dict[str, Any]]]:
    """Return the ref and the text of the verse of each translation or commentary.

    Use the released version. If there is none, use the newest version that is not rejected.
    If all versions are rejected, use the newest version.
    """
    preference = case((Passage.status == "released", 0), (Passage.status == "rejected", 2), else_=1)
    rows = session.execute(
        select(
            Passage.item_id,
            Passage.ref,
            Passage.text_dev,
            Passage.iast,
            Passage.version,
            Passage.status,
            Edition.code,
        )
        .join(Edition, Edition.id == Passage.edition_id)
        .where(Passage.item_id.in_(passage_item_ids))
        .ext(distinct_on(Passage.item_id))
        .order_by(Passage.item_id, preference, Passage.version.desc())
    )
    return {
        row.item_id: (
            row.ref,
            {
                "text_dev": row.text_dev,
                "iast": row.iast,
                "version": row.version,
                "status": row.status,
                "edition_code": row.code,
            },
        )
        for row in rows
    }


def _page_texts(session: Session, items: Sequence[ReviewItem]) -> dict[uuid.UUID, dict[str, Any]]:
    wanted = {(i.item_id, i.version): i.id for i in items if i.item_type == "page_text"}
    if not wanted:
        return {}
    rows = session.execute(
        select(
            TextVersion.item_id,
            TextVersion.version,
            TextVersion.text,
            TextVersion.origin,
            Page.id,
            Page.number,
            SourceFile.file_name,
        )
        .join(Page, Page.id == TextVersion.page_id)
        .join(SourceFile, SourceFile.id == Page.file_id)
        .where(tuple_(TextVersion.item_id, TextVersion.version).in_(wanted))
    )
    return {
        wanted[row.item_id, row.version]: {
            "ref": None,
            "text": row.text,
            "origin": row.origin,
            "page_id": row.id,
            "page_number": row.number,
            "file_name": row.file_name,
        }
        for row in rows
    }


def _texts(session: Session, items: Sequence[ReviewItem]) -> dict[uuid.UUID, dict[str, Any]]:
    """Return the text of each item, by the id of the review item."""

    def rows_of[Row: (Passage, Translation, Commentary)](
        item_type: str, model: type[Row]
    ) -> dict[uuid.UUID, Row]:
        wanted = {(i.item_id, i.version): i.id for i in items if i.item_type == item_type}
        if not wanted:
            return {}
        rows = session.execute(
            select(model).where(tuple_(model.item_id, model.version).in_(wanted))
        ).scalars()
        return {wanted[row.item_id, row.version]: row for row in rows}

    out: dict[uuid.UUID, dict[str, Any]] = {
        key: {
            "ref": verse.ref,
            "padas": verse.padas,
            "text_dev": verse.text_dev,
            "iast": verse.iast,
        }
        for key, verse in rows_of("passage", Passage).items()
    }
    out.update(_page_texts(session, items))
    translations = rows_of("translation", Translation)
    commentaries = rows_of("commentary", Commentary)
    passage_item_ids = {row.passage_item_id for row in translations.values()}
    passage_item_ids |= {row.passage_item_id for row in commentaries.values()}
    verses: dict[uuid.UUID, tuple[str, dict[str, Any]]] = {}
    if passage_item_ids:
        verses = _verses(session, passage_item_ids)
    for key, row in translations.items():
        ref, passage = verses.get(row.passage_item_id, (None, None))
        out[key] = {
            "ref": ref,
            "language": row.language,
            "translator": row.translator,
            "text": row.text,
            "passage": passage,
        }
    for key, commentary in commentaries.items():
        ref, passage = verses.get(commentary.passage_item_id, (None, None))
        out[key] = {
            "ref": ref,
            "commentator": commentary.commentator,
            "school": commentary.school,
            "language": commentary.language,
            "text": commentary.text,
            "passage": passage,
        }
    return out


def _present_all(session: Session, items: Sequence[ReviewItem]) -> list[dict[str, Any]]:
    """Return the items as dicts. Use a constant number of queries, for a list of any length."""
    texts = _texts(session, items)
    approvals: dict[uuid.UUID, list[dict[str, Any]]] = {item.id: [] for item in items}
    rows = session.execute(
        select(Approval)
        .where(Approval.review_item_id.in_(approvals))
        .order_by(Approval.at, Approval.id)
    ).scalars()
    for row in rows:
        approvals[row.review_item_id].append(
            {
                "approver_id": row.approver_id,
                "role": row.role,
                "decision": row.decision,
                "note": row.note,
                "at": row.at,
            }
        )
    return [
        {
            "text": texts[item.id],
            "id": item.id,
            "item_type": item.item_type,
            "item_id": item.item_id,
            "version": item.version,
            "area": item.area,
            "risk": item.risk,
            "required_approvals": item.required_approvals,
            "status": item.status,
            "author_id": item.author_id,
            "issues": item.issue_codes,
            "created_at": item.created_at,
            "approvals": approvals[item.id],
        }
        for item in items
    ]


def present(session: Session, item: ReviewItem) -> dict[str, Any]:
    """Return the item as a dict. The text comes first."""
    return _present_all(session, [item])[0]


def last_decisions(session: Session, item_type: str, item_id: uuid.UUID) -> dict[int, Approval]:
    """Return the last approve or reject decision for each version of an item."""
    rows = session.execute(
        select(ReviewItem.version, Approval)
        .join(Approval, Approval.review_item_id == ReviewItem.id)
        .where(
            ReviewItem.item_type == item_type,
            ReviewItem.item_id == item_id,
            Approval.decision.in_(("approve", "reject")),
        )
        .order_by(Approval.at, Approval.id)
    )
    # A later row replaces an earlier row of the same version.
    return {version: approval for version, approval in rows}


def list_items(
    session: Session,
    status: str | None,
    area: str | None,
    item_type: str | None = None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    query = select(ReviewItem).order_by(ReviewItem.created_at.desc(), ReviewItem.id)
    query = query.offset(offset).limit(LIST_LIMIT)
    if status:
        query = query.where(ReviewItem.status == status)
    if area:
        query = query.where(ReviewItem.area == area)
    if item_type:
        query = query.where(ReviewItem.item_type == item_type)
    return _present_all(session, session.execute(query).scalars().all())


def count_items(session: Session) -> dict[str, dict[str, int]]:
    """Return the number of items for each status and each item type."""
    query = select(ReviewItem.status, ReviewItem.item_type, func.count()).group_by(
        ReviewItem.status, ReviewItem.item_type
    )
    counts: dict[str, dict[str, int]] = {}
    for status, item_type, number in session.execute(query):
        counts.setdefault(status, {})[item_type] = number
    return counts


def get_item(session: Session, review_item_id: uuid.UUID) -> dict[str, Any]:
    item = session.get(ReviewItem, review_item_id)
    if item is None:
        raise AppError(404, "not_found", "The review item does not exist.")
    return present(session, item)
