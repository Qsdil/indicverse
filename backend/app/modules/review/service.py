import uuid
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any, Literal, get_args

from sqlalchemy import case, func, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import user_roles
from app.modules.auth.models import User
from app.modules.intake.models import Page
from app.modules.knowledge.models import Link, Node
from app.modules.questions.models import QuestionSet
from app.modules.register.models import Edition, SourceFile
from app.modules.review.models import Approval, ReviewItem
from app.modules.study.models import StudyLink, StudyProposal, StudyRun, StudySection
from app.modules.texts.models import (
    GONE_STATUSES,
    Commentary,
    Passage,
    TextVersion,
    Translation,
)

LIST_LIMIT = 50

# Why a person cannot approve or release an item. The API gives the first one that applies.
Blocked = Literal["study_starter", "author", "earlier_version", "source_item", "study_comment"]
# Why the present user cannot decide. A closed item and an earlier decision are also reasons.
CannotDecide = Blocked | Literal["forbidden", "not_open", "already_decided"]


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


def open_questions(session: Session, rule_item_ids: Collection[uuid.UUID]) -> list[ReviewItem]:
    """Lock and give the open reviews of the everyday questions of some rules."""
    query = select(ReviewItem).where(
        ReviewItem.item_type == "questions",
        ReviewItem.item_id.in_(rule_item_ids),
        ReviewItem.status == "open",
    )
    query = query.order_by(ReviewItem.item_id, ReviewItem.version).with_for_update()
    return list(session.execute(query.execution_options(populate_existing=True)).scalars())


def approver_role(session: Session, user: User, area: str) -> str | None:
    """Return the approver role of the user in the area, or None."""
    return _role_in(user_roles(session, user), area)


def _role_in(roles: Collection[tuple[str, str | None]], area: str) -> str | None:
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


def study_items(session: Session, item_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """Give the items that are proposals of a book study."""
    query = select(StudyProposal.node_item_id).where(StudyProposal.node_item_id.in_(item_ids))
    return set(session.execute(query).scalars())


def _origins(session: Session, item_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Give the items that each node comes from with `keep_both`, also the ones before them."""
    found: dict[uuid.UUID, set[uuid.UUID]] = {item_id: set() for item_id in item_ids}
    base = (
        select(Node.item_id.label("item"), Node.source_item_id.label("origin"))
        .where(Node.item_id.in_(item_ids), Node.source_item_id.is_not(None))
        .cte("origins", recursive=True)
    )
    more = select(base.c.item, Node.source_item_id).where(
        Node.item_id == base.c.origin, Node.source_item_id.is_not(None)
    )
    for item_id, origin in session.execute(select(base.union(more))):
        found[item_id].add(origin)
    return found


def _study_people(
    session: Session, item_type: str, item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[uuid.UUID, str]]:
    """Give the persons behind each item of a book study: the starter, and who wrote for the LLM."""
    made: Any = StudyProposal if item_type == "node" else StudyLink
    key = made.node_item_id if item_type == "node" else made.link_item_id
    found: dict[uuid.UUID, dict[uuid.UUID, str]] = {}
    rows = session.execute(
        select(key, StudyRun.started_by, StudySection.contributor_ids)
        .join(StudySection, StudySection.id == made.section_id)
        .join(StudyRun, StudyRun.id == StudySection.run_id)
        .where(key.in_(item_ids))
    )
    for item_id, starter, writers in rows:
        people = found.setdefault(item_id, {})
        people |= dict.fromkeys(writers, "study_comment")
        people[starter] = "study_starter"
    return found


def _authors_of(
    session: Session, items: Collection[ReviewItem]
) -> dict[uuid.UUID, dict[uuid.UUID, set[Blocked]]]:
    """Give the persons who cannot approve or release each item, and why. The key is the review id.

    A new version can have the data of an older draft. So the authors of each version after the last
    released (or approved) one are also authors. A study item has the authors of all its versions,
    the person who started the study (K102), and the persons whose comment or corrected answer went
    to the LLM (K111). A copy has the authors of all the versions of its source (K110).
    The number of queries is constant.
    """
    found: dict[uuid.UUID, dict[uuid.UUID, set[Any]]] = {
        item.id: {item.author_id: {"author"}} for item in items
    }
    for item_type, kind in REVIEWABLE.items():
        own = [item for item in items if item.item_type == item_type]
        if not own or kind.free_after is None:
            continue
        ids = {item.item_id for item in own}
        origins = _origins(session, ids) if item_type == "node" else {}
        every = ids.union(*origins.values())
        study = _study_people(session, item_type, every) if item_type in _JUDGED_TYPES else {}
        is_free = (
            kind.model.release_id.is_not(None)
            if kind.free_after == "release"
            else kind.model.status == "approved"
        )
        versions: dict[uuid.UUID, list[tuple[int, uuid.UUID, bool]]] = {}
        for item_id, version, writer, free in session.execute(
            select(kind.model.item_id, kind.model.version, kind.model.created_by, is_free)
            .where(kind.model.item_id.in_(every))
            .order_by(kind.model.version)
        ):
            versions.setdefault(item_id, []).append((version, writer, free))
        for item in own:
            in_study = not study.keys().isdisjoint(
                {item.item_id} | origins.get(item.item_id, set())
            )
            writers: set[uuid.UUID] = set()
            for version, writer, free in versions.get(item.item_id, []):
                if version < item.version:
                    writers = set() if free and not in_study else writers | {writer}
            people = found[item.id]
            for writer in writers - {item.author_id}:
                people.setdefault(writer, set()).add("earlier_version")
            for origin in origins.get(item.item_id, ()):
                for _, writer, _ in versions.get(origin, []):
                    people.setdefault(writer, set()).add("source_item")
            for item_id in {item.item_id} | origins.get(item.item_id, set()):
                for person, why in study.get(item_id, {}).items():
                    people.setdefault(person, set()).add(why)
    return found


def authors(session: Session, item: ReviewItem) -> dict[uuid.UUID, set[Blocked]]:
    """Return the persons who cannot decide on the item because they made its content."""
    return _authors_of(session, [item])[item.id]


def refusal(why: Collection[Blocked]) -> AppError:
    """Give the error for a person who made the content. The first reason of the list counts."""
    reason = next(each for each in get_args(Blocked) if each in why)
    message = "The author cannot decide on this item."
    return AppError(403, "author_cannot_approve", message, {"reason": reason})


def area_refusal() -> AppError:
    message = "You cannot decide on items in this area."
    return AppError(403, "forbidden", message, {"reason": "forbidden"})


def refusals(
    session: Session,
    items: Collection[ReviewItem],
    user: User,
    roles: Collection[tuple[str, str | None]] | None = None,
) -> dict[uuid.UUID, AppError]:
    """Tell why the user cannot approve or reject. An item that is not here has no refusal.

    A decision raises this error, and the read API shows its reason. So the two always agree.
    The judgement of the sources (R5) is separate.
    """
    blocked = _authors_of(session, items)
    if roles is None:
        roles = user_roles(session, user)
    decided = set(
        session.execute(
            select(Approval.review_item_id).where(
                Approval.review_item_id.in_({item.id for item in items}),
                Approval.approver_id == user.id,
                Approval.decision.in_(("approve", "reject")),
            )
        ).scalars()
    )
    found = {}
    for item in items:
        if user.id in blocked[item.id]:
            found[item.id] = refusal(blocked[item.id][user.id])
        elif _role_in(roles, item.area) is None:
            found[item.id] = area_refusal()
        elif item.status != "open":
            message = "The review item is closed."
            found[item.id] = AppError(409, "not_open", message, {"reason": "not_open"})
        elif item.id in decided:
            message = "You already decided on this item."
            extra = {"reason": "already_decided"}
            found[item.id] = AppError(409, "already_decided", message, extra)
    return found


def decision_fields(error: AppError | None) -> dict[str, Any]:
    """Give the fields that tell the present user if a decision is possible."""
    reason = error.extra["reason"] if error is not None and error.extra else None
    return {"can_decide": error is None, "cannot_decide_reason": reason}


def _check_approver(session: Session, item: ReviewItem, user: User, *, again: bool) -> str:
    """Give the role in which the user can decide on an open item. Raise AppError if none.

    `again`: the user can also do this after their approval.
    """
    roles = user_roles(session, user)
    error = refusals(session, [item], user, roles).get(item.id)
    if error is not None and not (again and error.code == "already_decided"):
        raise error
    role = _role_in(roles, item.area)
    if role is None:
        raise area_refusal()
    return role


def decide(
    session: Session,
    review_item_id: uuid.UUID,
    approver: User,
    decision: str,
    note: str | None,
) -> ReviewItem:
    item = _lock(session, review_item_id)
    is_final = decision in ("approve", "reject")
    role = _check_approver(session, item, approver, again=not is_final)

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
    # The code of each node at an end of a link, and of each rule with questions, by its item_id.
    codes: dict[uuid.UUID, str]
    # The passages that support each node and each link, by the id of the row.
    sources: dict[uuid.UUID, set[uuid.UUID]]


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
        "reason": row.reason,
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


def _show_questions(session: Session, row: QuestionSet, related: Related) -> dict[str, Any]:
    return {
        "ref": related.codes.get(row.item_id),
        "text": "\n".join(question.text for question in row.questions),
        # A question is never a text of a source.
        "label": "INFERENCE",
        "rule_version": row.rule_version,
        "questions": [
            {"language": question.language, "text": question.text} for question in row.questions
        ],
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
    sources = source_ids(session, [row for row in rows if isinstance(row, Node | Link)])
    passage_item_ids = passage_item_ids.union(*sources.values())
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
    ends |= {row.item_id for row in rows if isinstance(row, QuestionSet)}
    codes = {}
    if ends:
        # Each version of a node has the same code.
        found = select(Node.item_id, Node.code).where(Node.item_id.in_(ends)).distinct()
        codes = {item_id: code for item_id, code in session.execute(found)}
    verses = _verses(session, passage_item_ids) if passage_item_ids else {}
    return Related(verses, pages, codes, sources)


# The judgement of the sources (R5)

# A person or an LLM made the content of these types from sources. A text of the other types is a
# source, or it shows with its verse.
_JUDGED_TYPES = ("node", "link")
# The parts of the text that show before the judgement.
_SHOWN_FIRST = {"node": ("ref", "type"), "link": ("evidence_passage_id",)}
# A person who did one of these has judged the sources, or decided before the judgements came.
_KNOWS_TEXT = ("judgement", "approve", "reject")


def _cited(row: Node | Link) -> set[uuid.UUID]:
    if isinstance(row, Link):
        return {row.evidence_passage_id} if row.evidence_passage_id else set()
    # The module engine uses this module, so this import cannot be at the start.
    from app.modules.engine.select import cited_passages

    return cited_passages(row)


def source_ids(session: Session, rows: Sequence[Node | Link]) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Give the passages that support each item, by the id of its row.

    A proposal or a link of a study that cites no verse has the verses of its section, and so does a
    copy of a proposal. So a change that removes the evidence does not remove the judgement of the
    next approver.
    """
    found = {row.id: _cited(row) for row in rows}
    empty = [row for row in rows if not found[row.id]]
    if empty:
        origins = _origins(session, {row.item_id for row in empty if isinstance(row, Node)})
        ids = {row.item_id for row in empty}.union(*origins.values())
        verses: dict[uuid.UUID, set[uuid.UUID]] = {}
        made: Any
        key: Any
        for made, key in (
            (StudyProposal, StudyProposal.node_item_id),
            (StudyLink, StudyLink.link_item_id),
        ):
            parts = session.execute(
                select(key, StudySection.passage_item_ids)
                .join_from(made, StudySection, StudySection.id == made.section_id)
                .where(key.in_(ids))
            )
            for item_id, passages in parts:
                verses.setdefault(item_id, set()).update(passages)
        for row in empty:
            for item_id in {row.item_id} | origins.get(row.item_id, set()):
                found[row.id] |= verses.get(item_id, set())
    return found


def _sources(item_ids: Collection[uuid.UUID], verses: Verses) -> list[dict[str, Any]]:
    """Give the verses of an item, with the text. A deleted verse is not a source."""
    found = [(item_id, *verses[item_id]) for item_id in item_ids if item_id in verses]
    return [
        {"item_id": item_id, "ref": ref, **verse}
        for item_id, ref, verse in sorted(found, key=lambda source: source[1])
        if verse["status"] not in GONE_STATUSES
    ]


def waiting_reviews(
    session: Session, viewer: User | None, item_type: str, rows: Sequence[Any]
) -> dict[uuid.UUID, uuid.UUID]:
    """Give the versions whose text the viewer must not see now, each with its open review item.

    A person who can decide on an open item with a high risk judges the sources first. So the text
    of the AI cannot lead the judgement. An item with no source has nothing to judge.
    An older draft has almost the same text as the draft in the review. So it also waits, also if
    `rows` does not have the draft in the review.
    """
    if viewer is None or not rows or item_type not in _JUDGED_TYPES:
        return {}
    roles = user_roles(session, viewer)
    areas = {area for role, area in roles if role in ("reviewer", "expert")}
    every_area = "superadmin" in {role for role, _ in roles}
    if not areas and not every_area:
        return {}
    knows = select(Approval.review_item_id).where(
        Approval.approver_id == viewer.id, Approval.decision.in_(_KNOWS_TEXT)
    )
    items = [
        item
        for item in session.execute(
            select(ReviewItem).where(
                ReviewItem.item_type == item_type,
                ReviewItem.item_id.in_({row.item_id for row in rows}),
                ReviewItem.status == "open",
                ReviewItem.risk == "high",
                ReviewItem.author_id != viewer.id,
                ReviewItem.id.not_in(knows),
            )
        ).scalars()
        if every_area or item.area in areas
    ]
    if not items:
        return {}
    blocked = _authors_of(session, items)
    reviewed = _rows(session, items)
    sources = source_ids(session, list(reviewed.values()))
    verses = _verses(session, set().union(*sources.values()))
    waiting = {
        item.item_id: item.id
        for item in items
        if viewer.id not in blocked[item.id] and _sources(sources[reviewed[item.id].id], verses)
    }
    return {
        row.id: waiting[row.item_id]
        for row in rows
        if row.item_id in waiting and row.release_id is None
    }


def _is_waiting(session: Session, item: ReviewItem, viewer: User) -> bool:
    row = _rows(session, [item])[item.id]
    return waiting_reviews(session, viewer, item.item_type, [row]).get(row.id) == item.id


def not_judged() -> AppError:
    message = "Read the verses, and record your judgement first."
    return AppError(409, "judgement_required", message)


def check_judged(session: Session, review_item_id: uuid.UUID, user: User) -> None:
    """Refuse a decision of a user who did not judge the sources."""
    item = session.get(ReviewItem, review_item_id)
    if item is not None and _is_waiting(session, item, user):
        raise not_judged()


def judge(session: Session, review_item_id: uuid.UUID, user: User, text: str) -> ReviewItem:
    """Keep what a reviewer says about the sources, before the text shows. It cannot change."""
    item = _lock(session, review_item_id)
    role = _check_approver(session, item, user, again=True)
    if not _is_waiting(session, item, user):
        judged = select(Approval.id).where(
            Approval.review_item_id == item.id,
            Approval.approver_id == user.id,
            Approval.decision == "judgement",
        )
        if session.execute(judged).first() is not None:
            raise AppError(409, "already_judged", "You cannot change your judgement.")
        raise AppError(409, "judgement_not_needed", "This item needs no judgement from you.")
    session.add(
        Approval(
            review_item_id=item.id, approver_id=user.id, role=role, decision="judgement", note=text
        )
    )
    session.flush()
    # The text is not in the permanent audit log, because it can quote a verse.
    record(
        session,
        actor_id=user.id,
        actor_role=role,
        action="review.judgement",
        target_type="review_item",
        target_id=str(item.id),
    )
    return item


def _rows(session: Session, items: Sequence[ReviewItem]) -> dict[uuid.UUID, Any]:
    """Return the version of each item, by the id of the review item."""
    found: dict[uuid.UUID, Any] = {}
    for item_type, kind in REVIEWABLE.items():
        wanted = {(i.item_id, i.version): i.id for i in items if i.item_type == item_type}
        if not wanted:
            continue
        model = kind.model
        rows = session.execute(
            select(model).where(tuple_(model.item_id, model.version).in_(wanted))
        ).scalars()
        found |= {wanted[row.item_id, row.version]: row for row in rows}
    return found


def _present_all(
    session: Session, items: Sequence[ReviewItem], viewer: User | None
) -> list[dict[str, Any]]:
    """Return the items as dicts. Use a constant number of queries, for a list of any length.

    The text of an item that waits for the judgement of the viewer is null.
    """
    rows = _rows(session, items)
    related = _related(session, list(rows.values()))
    refused = refusals(session, items, viewer) if viewer else {}
    texts, sources = {}, {}
    for item in items:
        row = rows[item.id]
        texts[item.id] = REVIEWABLE[item.item_type].show(session, row, related)
        sources[item.id] = _sources(related.sources.get(row.id, ()), related.verses)
    # Each item that waits, with the open item that takes the judgement.
    hidden: dict[uuid.UUID, uuid.UUID] = {}
    for name in _JUDGED_TYPES:
        same = {rows[item.id].id: item.id for item in items if item.item_type == name}
        found = waiting_reviews(session, viewer, name, [rows[key] for key in same.values()])
        hidden |= {same[row_id]: open_id for row_id, open_id in found.items()}
    for item in items:
        if item.id in hidden:
            first = _SHOWN_FIRST[item.item_type]
            text = texts[item.id]
            texts[item.id] = {name: text[name] if name in first else None for name in text}
    approvals: dict[uuid.UUID, list[dict[str, Any]]] = {item.id: [] for item in items}
    judgements: dict[uuid.UUID, list[dict[str, Any]]] = {item.id: [] for item in items}
    decisions = session.execute(
        select(Approval)
        .where(Approval.review_item_id.in_(approvals))
        .order_by(Approval.at, Approval.id)
    ).scalars()
    for row in decisions:
        key = row.review_item_id
        who = {"approver_id": row.approver_id, "role": row.role, "at": row.at}
        if row.decision != "judgement":
            # A note of a different person can tell the text.
            note = None if key in hidden else row.note
            approvals[key].append({**who, "decision": row.decision, "note": note})
        elif key not in hidden:
            judgements[key].append({**who, "text": row.note})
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
            # For the present user. Before a decision, `judgement_needed` can also be true.
            **decision_fields(refused.get(item.id)),
            "issues": item.issue_codes,
            "created_at": item.created_at,
            "approvals": approvals[item.id],
            # The viewer must read the sources and judge them. Before this, the text is null.
            "judgement_needed": item.id in hidden,
            # The item that takes the judgement. For an older draft, it is a different item.
            "judgement_item_id": hidden.get(item.id),
            "judgements": judgements[item.id],
            "sources": sources[item.id],
            # A person must know that no verse supports the item.
            "no_source": item.risk == "high"
            and item.item_type in _JUDGED_TYPES
            and not sources[item.id],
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
    # The authors of the older versions are also authors, back to the last version with this event.
    # None: only the author of the version counts.
    free_after: Literal["release", "approval"] | None = None
    # The content that a release signs. It is None for a type that cannot be released.
    content: Callable[[Any, dict[uuid.UUID, str]], dict[str, Any]] | None = None


REVIEWABLE: dict[str, ReviewableType] = {
    "passage": ReviewableType(Passage, _show_passage, None, _passage_content),
    "translation": ReviewableType(Translation, _show_translation, None, _translation_content),
    "commentary": ReviewableType(Commentary, _show_commentary, None, _commentary_content),
    "page_text": ReviewableType(TextVersion, _show_page_text, "approval"),
    "node": ReviewableType(Node, _show_node, "release", _node_content),
    "link": ReviewableType(Link, _show_link, "release", _link_content),
    "questions": ReviewableType(QuestionSet, _show_questions, "approval"),
}


def present(session: Session, item: ReviewItem, viewer: User | None = None) -> dict[str, Any]:
    """Return the item as a dict. The text comes first."""
    return _present_all(session, [item], viewer)[0]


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
    viewer: User | None = None,
) -> list[dict[str, Any]]:
    query = select(ReviewItem).order_by(ReviewItem.created_at.desc(), ReviewItem.id)
    query = query.offset(offset).limit(LIST_LIMIT)
    if status:
        query = query.where(ReviewItem.status == status)
    if area:
        query = query.where(ReviewItem.area == area)
    if item_type:
        query = query.where(ReviewItem.item_type == item_type)
    return _present_all(session, session.execute(query).scalars().all(), viewer)


def count_items(session: Session) -> dict[str, dict[str, int]]:
    """Return the number of items for each status and each item type."""
    query = select(ReviewItem.status, ReviewItem.item_type, func.count()).group_by(
        ReviewItem.status, ReviewItem.item_type
    )
    counts: dict[str, dict[str, int]] = {}
    for status, item_type, number in session.execute(query):
        counts.setdefault(status, {})[item_type] = number
    return counts


def get_item(
    session: Session, review_item_id: uuid.UUID, viewer: User | None = None
) -> dict[str, Any]:
    item = session.get(ReviewItem, review_item_id)
    if item is None:
        raise AppError(404, "not_found", "The review item does not exist.")
    return present(session, item, viewer)
