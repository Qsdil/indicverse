import uuid
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import User
from app.modules.register.models import Edition
from app.modules.review.models import Approval, ReviewItem
from app.modules.texts.models import TEXT_MODELS, Passage, Translation, select_text

LIST_LIMIT = 200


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
    model = TEXT_MODELS[item.item_type]
    row = session.execute(
        select_text(model).where(model.item_id == item.item_id, model.version == item.version)
    ).scalar_one()
    row.status = status


def decide(
    session: Session,
    review_item_id: uuid.UUID,
    approver: User,
    decision: str,
    note: str | None,
) -> ReviewItem:
    item = _lock(session, review_item_id)
    if item.author_id == approver.id:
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


def _verse(
    session: Session, passage_item_id: uuid.UUID
) -> tuple[str | None, dict[str, Any] | None]:
    """Return the ref and the text of the verse of a translation.

    Use the released version. If there is none, use the newest version that is not rejected.
    If all versions are rejected, use the newest version.
    """
    preference = case((Passage.status == "released", 0), (Passage.status == "rejected", 2), else_=1)
    row = session.execute(
        select(
            Passage.ref,
            Passage.text_dev,
            Passage.iast,
            Passage.version,
            Passage.status,
            Edition.code,
        )
        .join(Edition, Edition.id == Passage.edition_id)
        .where(Passage.item_id == passage_item_id)
        .order_by(preference, Passage.version.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        return None, None
    return row.ref, {
        "text_dev": row.text_dev,
        "iast": row.iast,
        "version": row.version,
        "status": row.status,
        "edition_code": row.code,
    }


def _text(session: Session, item: ReviewItem) -> dict[str, Any]:
    if item.item_type == "passage":
        verse = session.execute(
            select(Passage).where(Passage.item_id == item.item_id, Passage.version == item.version)
        ).scalar_one()
        return {
            "ref": verse.ref,
            "padas": verse.padas,
            "text_dev": verse.text_dev,
            "iast": verse.iast,
        }
    row = session.execute(
        select(Translation).where(
            Translation.item_id == item.item_id, Translation.version == item.version
        )
    ).scalar_one()
    ref, passage = _verse(session, row.passage_item_id)
    return {
        "ref": ref,
        "language": row.language,
        "translator": row.translator,
        "text": row.text,
        "passage": passage,
    }


def present(session: Session, item: ReviewItem) -> dict[str, Any]:
    """Return the item as a dict. The text comes first."""
    approvals = session.execute(
        select(Approval)
        .where(Approval.review_item_id == item.id)
        .order_by(Approval.at, Approval.id)
    ).scalars()
    return {
        "text": _text(session, item),
        "id": item.id,
        "item_type": item.item_type,
        "item_id": item.item_id,
        "version": item.version,
        "area": item.area,
        "risk": item.risk,
        "required_approvals": item.required_approvals,
        "status": item.status,
        "author_id": item.author_id,
        "created_at": item.created_at,
        "approvals": [
            {
                "approver_id": a.approver_id,
                "role": a.role,
                "decision": a.decision,
                "note": a.note,
                "at": a.at,
            }
            for a in approvals
        ],
    }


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


def list_items(session: Session, status: str | None, area: str | None) -> list[dict[str, Any]]:
    query = (
        select(ReviewItem).order_by(ReviewItem.created_at.desc(), ReviewItem.id).limit(LIST_LIMIT)
    )
    if status:
        query = query.where(ReviewItem.status == status)
    if area:
        query = query.where(ReviewItem.area == area)
    return [present(session, item) for item in session.execute(query).scalars()]


def get_item(session: Session, review_item_id: uuid.UUID) -> dict[str, Any]:
    item = session.get(ReviewItem, review_item_id)
    if item is None:
        raise AppError(404, "not_found", "The review item does not exist.")
    return present(session, item)
