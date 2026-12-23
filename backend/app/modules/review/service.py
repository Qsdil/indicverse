import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import case, func, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import User
from app.modules.intake.models import Page
from app.modules.knowledge.models import Link, Node
from app.modules.register.models import Edition, SourceFile
from app.modules.review.models import Approval, ReviewItem
from app.modules.texts.models import Commentary, Passage, TextVersion, Translation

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


def approver_role(session: Session, user: User, area: str) -> str | None:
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


def _set_status(session: Session, item: ReviewItem, status: str) -> None:
    model = REVIEWABLE[item.item_type].model
    row = session.execute(
        select(model).where(model.item_id == item.item_id, model.version == item.version)
    ).scalar_one()
    row.status = status


def _item_author(session: Session, item: ReviewItem) -> set[uuid.UUID]:
    return {item.author_id}


def _page_text_authors(session: Session, item: ReviewItem) -> set[uuid.UUID]:
    """A page text also has the authors of each version after the last approved version."""
    older = (TextVersion.item_id == item.item_id, TextVersion.version < item.version)
    approved = select(func.coalesce(func.max(TextVersion.version), 0)).where(
        *older, TextVersion.status == "approved"
    )
    query = select(TextVersion.created_by).where(
        *older, TextVersion.version > approved.scalar_subquery()
    )
    return {item.author_id, *session.execute(query).scalars()}


def _released_authors(session: Session, item: ReviewItem) -> set[uuid.UUID]:
    """A node or a link also has the authors of each version after the last released version.

    A new version can have the data of an older draft. So its authors are also authors of the data.
    """
    model = REVIEWABLE[item.item_type].model
    older = (model.item_id == item.item_id, model.version < item.version)
    released = select(func.coalesce(func.max(model.version), 0)).where(
        *older, model.release_id.is_not(None)
    )
    query = select(model.created_by).where(*older, model.version > released.scalar_subquery())
    return {item.author_id, *session.execute(query).scalars()}


def authors(session: Session, item: ReviewItem) -> set[uuid.UUID]:
    """Return the persons who cannot decide on the item because they made its content."""
    return REVIEWABLE[item.item_type].authors(session, item)


def decide(
    session: Session,
    review_item_id: uuid.UUID,
    approver: User,
    decision: str,
    note: str | None,
) -> ReviewItem:
    item = _lock(session, review_item_id)
    if approver.id in authors(session, item):
        raise AppError(403, "author_cannot_approve", "The author cannot decide on this item.")
    role = approver_role(session, approver, item.area)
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
        if item.item_type == "node":
            # The module knowledge uses this module, so this import cannot be at the start.
            from app.modules.knowledge.updates import draft_rejected

            draft_rejected(session, item.item_id, item.version, approver, note)
        item.status = "rejected"
        _set_status(session, item, "rejected")
    elif decision == "approve" and _is_final(session, item):
        item.status = "approved"
        _set_status(session, item, "approved")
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


type Verses = dict[uuid.UUID, tuple[str, dict[str, Any]]]


@dataclass
class Related:
    """The data of other tables that the review list needs. _texts reads it for all items."""

    verses: Verses
    # The number of the page and the name of its file, by the id of the page.
    pages: dict[uuid.UUID, tuple[int, str]]
    # The code of each node at an end of a link, by its item_id.
    codes: dict[uuid.UUID, str]


def _show_passage(session: Session, row: Passage, related: Related) -> dict[str, Any]:
    return {"ref": row.ref, "padas": row.padas, "text_dev": row.text_dev, "iast": row.iast}


def _show_translation(session: Session, row: Translation, related: Related) -> dict[str, Any]:
    ref, passage = related.verses.get(row.passage_item_id, (None, None))
    return {
        "ref": ref,
        "language": row.language,
        "translator": row.translator,
        "text": row.text,
        "passage": passage,
    }


def _show_commentary(session: Session, row: Commentary, related: Related) -> dict[str, Any]:
    ref, passage = related.verses.get(row.passage_item_id, (None, None))
    return {
        "ref": ref,
        "commentator": row.commentator,
        "school": row.school,
        "language": row.language,
        "text": row.text,
        "passage": passage,
    }


def _show_node(session: Session, row: Node, related: Related) -> dict[str, Any]:
    # The staff page shows "ref", "text", and "passage" for a type that it does not know.
    return {
        "ref": row.code,
        "type": row.type,
        "label": row.label,
        "text": row.label,
        "data": row.data,
        "passage": None,
    }


def _show_link(session: Session, row: Link, related: Related) -> dict[str, Any]:
    start, end = related.codes.get(row.from_item_id), related.codes.get(row.to_item_id)
    return {
        "ref": None,
        "type": row.type,
        "text": f"{start} {row.type} {end}",
        "from_item_id": row.from_item_id,
        "to_item_id": row.to_item_id,
        "weight": row.weight,
        "evidence_passage_id": row.evidence_passage_id,
        "origin_source": row.origin_source,
        "origin_version": row.origin_version,
        "passage": None,
    }


def _show_page_text(session: Session, row: TextVersion, related: Related) -> dict[str, Any]:
    number, file_name = related.pages[row.page_id]
    return {
        "ref": None,
        "text": row.text,
        "origin": row.origin,
        "page_id": row.page_id,
        "page_number": number,
        "file_name": file_name,
    }


def _related(session: Session, rows: Sequence[Any]) -> Related:
    passage_item_ids = {
        row.passage_item_id for row in rows if isinstance(row, Translation | Commentary)
    }
    page_ids = {row.page_id for row in rows if isinstance(row, TextVersion)}
    pages = {}
    if page_ids:
        query = select(Page.id, Page.number, SourceFile.file_name).join(
            SourceFile, SourceFile.id == Page.file_id
        )
        pages = {
            page_id: (number, file_name)
            for page_id, number, file_name in session.execute(query.where(Page.id.in_(page_ids)))
        }
    ends = {i for row in rows if isinstance(row, Link) for i in (row.from_item_id, row.to_item_id)}
    codes = {}
    if ends:
        # Each version of a node has the same code.
        found = select(Node.item_id, Node.code).where(Node.item_id.in_(ends)).distinct()
        codes = {item_id: code for item_id, code in session.execute(found)}
    return Related(_verses(session, passage_item_ids) if passage_item_ids else {}, pages, codes)


def _texts(session: Session, items: Sequence[ReviewItem]) -> dict[uuid.UUID, dict[str, Any]]:
    """Return the text of each item, by the id of the review item."""
    found: list[tuple[uuid.UUID, str, Any]] = []
    for item_type, kind in REVIEWABLE.items():
        wanted = {(i.item_id, i.version): i.id for i in items if i.item_type == item_type}
        if not wanted:
            continue
        model = kind.model
        rows = session.execute(
            select(model).where(tuple_(model.item_id, model.version).in_(wanted))
        ).scalars()
        found += [(wanted[row.item_id, row.version], item_type, row) for row in rows]
    related = _related(session, [row for _, _, row in found])
    return {key: REVIEWABLE[item_type].show(session, row, related) for key, item_type, row in found}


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


# The signed content of each type. A change of a form makes each old release not valid.
def _passage_content(row: Passage, refs: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {"ref": row.ref, "padas": row.padas, "text_dev": row.text_dev}


def _translation_content(row: Translation, refs: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "ref": refs.get(row.passage_item_id),
        "language": row.language,
        "translator": row.translator,
        "text": row.text,
    }


def _commentary_content(row: Commentary, refs: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "ref": refs.get(row.passage_item_id),
        "commentator": row.commentator,
        "school": row.school,
        "language": row.language,
        "text": row.text,
    }


def _node_content(row: Node, refs: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "type": row.type,
        "code": row.code,
        "label": row.label,
        "area": row.area,
        "library": row.library,
        "data": row.data,
    }


def _link_content(row: Link, refs: dict[uuid.UUID, str]) -> dict[str, Any]:
    evidence = row.evidence_passage_id
    return {
        "type": row.type,
        "from_item_id": str(row.from_item_id),
        "to_item_id": str(row.to_item_id),
        "weight": row.weight,
        "evidence_passage_id": None if evidence is None else str(evidence),
        "origin_source": row.origin_source,
        "origin_version": row.origin_version,
    }


@dataclass(frozen=True)
class ReviewableType:
    """One item type of the review queue. Each row has item_id, version, status, and created_by."""

    # A model class. The models have no common base with these columns, so the type is Any.
    model: Any
    # The text that the review list shows.
    show: Callable[[Session, Any, Related], dict[str, Any]]
    authors: Callable[[Session, ReviewItem], set[uuid.UUID]]
    # The content that a release signs. It is None for a type that cannot be released.
    content: Callable[[Any, dict[uuid.UUID, str]], dict[str, Any]] | None = None


REVIEWABLE: dict[str, ReviewableType] = {
    "passage": ReviewableType(Passage, _show_passage, _item_author, _passage_content),
    "translation": ReviewableType(
        Translation, _show_translation, _item_author, _translation_content
    ),
    "commentary": ReviewableType(Commentary, _show_commentary, _item_author, _commentary_content),
    "page_text": ReviewableType(TextVersion, _show_page_text, _page_text_authors),
    "node": ReviewableType(Node, _show_node, _released_authors, _node_content),
    "link": ReviewableType(Link, _show_link, _released_authors, _link_content),
}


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
