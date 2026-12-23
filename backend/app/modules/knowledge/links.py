"""Links between knowledge items, and the evidence groups of rules and claims.

The evidence groups are in the data of the rule or claim version. So the release signs them.
"""

import uuid
from collections.abc import Collection
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Select, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import breaks_constraint
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import User
from app.modules.knowledge.models import ACTIVE_STATUSES, Link, LinkType, Node
from app.modules.knowledge.service import get_released, public_nodes, risk_of, role_of
from app.modules.knowledge.types import NOT_STATED, Storable
from app.modules.releases.models import Release
from app.modules.releases.service import public_passages
from app.modules.review.models import ReviewItem
from app.modules.review.service import open_item
from app.modules.texts.importer import Text
from app.modules.texts.models import Passage

LINK_LIMIT = 200
EvidenceState = Literal["complete", "incomplete"]
Origin = Annotated[Text, Field(max_length=500), Storable]


class _LinkFields(BaseModel):
    type: LinkType
    # The weight of a path is the product of the weights of its links.
    weight: float = Field(gt=0, le=1, allow_inf_nan=False)
    origin_source: Origin
    origin_version: Origin


def _checked(
    session: Session,
    item_id: uuid.UUID,
    *,
    from_item_id: uuid.UUID,
    to_item_id: uuid.UUID,
    type: str,
    weight: float = 1.0,
    evidence_passage_id: uuid.UUID | None = None,
    origin_source: str = NOT_STATED,
    origin_version: str = NOT_STATED,
) -> tuple[dict[str, Any], str, str]:
    """Examine the fields of a version. Give the fields, the risk, and the review area."""
    try:
        fields = _LinkFields.model_validate(
            {
                "type": type,
                "weight": weight,
                "origin_source": origin_source,
                "origin_version": origin_version,
            }
        )
    except ValidationError:
        raise AppError(422, "invalid_data", "The data is not valid.") from None
    if from_item_id == to_item_id:
        raise AppError(422, "invalid_data", "A link needs two different items.")
    ends = {
        row.item_id: row
        for row in session.execute(
            select(Node.item_id, Node.type, Node.area)
            .where(Node.item_id.in_((from_item_id, to_item_id)), Node.library == "shared")
            .ext(distinct_on(Node.item_id))
        )
    }
    if len(ends) != 2:
        raise AppError(404, "not_found", "The item does not exist.")
    if evidence_passage_id is not None:
        released = public_passages(session).where(Passage.item_id == evidence_passage_id).limit(1)
        if session.execute(released).first() is None:
            raise AppError(422, "passage_not_released", "The evidence passage is not released.")

    # Two parallel requests must not make the same link. The lock ends with the transaction.
    key = f"link:{fields.type}:{from_item_id}:{to_item_id}"
    session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0))))
    same = select(Link.id).where(
        Link.type == fields.type,
        Link.from_item_id == from_item_id,
        Link.to_item_id == to_item_id,
        Link.status.not_in(("rejected", "replaced")),
        Link.item_id != item_id,
    )
    if session.execute(same.limit(1)).first() is not None:
        raise AppError(409, "link_exists", "This link exists.")

    # The link has the risk and the area of its end with the higher risk.
    start, end = ends[from_item_id], ends[to_item_id]
    high = [node for node in (start, end) if risk_of(node.type, node.area) == "high"]
    return (
        {
            "from_item_id": from_item_id,
            "to_item_id": to_item_id,
            "evidence_passage_id": evidence_passage_id,
            # The values have the form that the database gives back. So the signature stays.
            **fields.model_dump(),
        },
        "high" if high else "normal",
        (high or [start])[0].area,
    )


def _add(
    session: Session,
    row: Link,
    actor: User,
    action: str,
    risk: str,
    area: str,
    reason: str | None = None,
) -> Link:
    """Save the new version. Open its review, and write the audit row."""
    session.add(row)
    session.flush()
    open_item(
        session,
        item_type="link",
        item_id=row.item_id,
        version=row.version,
        area=area,
        author_id=actor.id,
        risk=risk,
    )
    record(
        session,
        actor_id=actor.id,
        actor_role=role_of(session, actor),
        action=action,
        target_type="link",
        target_id=str(row.item_id),
        reason=reason,
        after={
            "version": row.version,
            "type": row.type,
            "from": str(row.from_item_id),
            "to": str(row.to_item_id),
        },
    )
    return row


def create_link(session: Session, *, actor: User, **fields: Any) -> Link:
    """Add a draft link between two shared items, and open its review.

    The fields are those of _checked.
    """
    item_id = uuid.uuid4()
    values, risk, area = _checked(session, item_id, **fields)
    row = Link(item_id=item_id, version=1, status="draft", created_by=actor.id, **values)
    return _add(session, row, actor, "knowledge.link", risk, area)


def new_link_version(
    session: Session,
    item_id: uuid.UUID,
    base_version: int,
    actor: User,
    reason: str,
    **fields: Any,
) -> Link:
    """Add a new draft version with all the fields. base_version is the version that changed.

    The two ends of a link stay the same in all its versions. A released version stays public.
    An open draft gets the status replaced.
    """
    latest = session.execute(
        select(Link).where(Link.item_id == item_id).order_by(Link.version.desc()).limit(1)
    ).scalar_one_or_none()
    if latest is None:
        raise AppError(404, "not_found", "The link does not exist.")
    stale = AppError(409, "stale_version", "A newer version of this link exists.")
    if base_version != latest.version:
        raise stale
    if (fields["from_item_id"], fields["to_item_id"]) != (latest.from_item_id, latest.to_item_id):
        raise AppError(422, "link_ends_changed", "The two ends of a link cannot change.")
    values, risk, area = _checked(session, item_id, **fields)
    review = session.execute(
        select(ReviewItem)
        .where(
            ReviewItem.item_type == "link",
            ReviewItem.item_id == item_id,
            ReviewItem.version == latest.version,
        )
        # A decision holds the same lock. After the wait, read the result of the decision.
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    replaced = None
    if review is not None and review.status != "approved":
        # A new version must not remove the request for an expert.
        risk = "high" if review.risk == "high" else risk
        if review.status == "open":
            review.status = latest.status = "replaced"
            replaced = review
    released_risk = session.execute(
        select(ReviewItem.risk)
        .join(Link, (Link.item_id == ReviewItem.item_id) & (Link.version == ReviewItem.version))
        .where(
            ReviewItem.item_type == "link",
            Link.item_id == item_id,
            Link.status.in_(ACTIVE_STATUSES),
        )
    ).scalars()
    # The risk is never lower than the risk of the released version.
    if "high" in released_risk:
        risk = "high"
    row = Link(
        item_id=item_id,
        version=latest.version + 1,
        status="draft",
        created_by=actor.id,
        **values,
    )
    try:
        with session.begin_nested():
            _add(session, row, actor, "knowledge.link_version", risk, area, reason)
    except IntegrityError as error:
        # A parallel request made the same version.
        if breaks_constraint(error, "links_item_id_version_key"):
            raise stale from None
        raise
    if replaced is not None:
        record(
            session,
            actor_id=actor.id,
            actor_role=role_of(session, actor),
            action="review.replace",
            target_type="review_item",
            target_id=str(replaced.id),
            after={"status": replaced.status, "new_version": row.version},
        )
    return row


def links_of(session: Session, node_item_id: uuid.UUID) -> list[Link]:
    """Give each version of the links that have the item at one end. The newest come first.

    This is for staff.
    """
    touching = select(Link.item_id).where(
        or_(Link.from_item_id == node_item_id, Link.to_item_id == node_item_id)
    )
    query = select(Link).where(Link.item_id.in_(touching))
    return list(
        session.execute(
            query.order_by(Link.created_at.desc(), Link.item_id, Link.version.desc()).limit(
                LINK_LIMIT
            )
        ).scalars()
    )


def public_links(session: Session) -> Select[Link]:
    """Select the links of a shared answer: released, and between two public items."""
    public_ids = public_nodes(session).with_only_columns(Node.item_id).correlate(None)
    return (
        select(Link)
        .join(Release, Release.id == Link.release_id)
        .where(
            Link.status.in_(ACTIVE_STATUSES),
            Release.valid.is_(True),
            Link.from_item_id.in_(public_ids),
            Link.to_item_id.in_(public_ids),
        )
    )


def evidence_states(
    session: Session, rules: Collection[Node], *, without: uuid.UUID | None = None
) -> dict[uuid.UUID, EvidenceState]:
    """Give the state of the evidence of each rule or claim version, by its item_id.

    A version is complete if each passage of one of its groups is released. The function uses
    one query for all the versions. `without` is a passage that a person wants to delete.
    """
    groups = {
        rule.item_id: [
            {uuid.UUID(passage) for passage in group}
            for group in rule.data.get("evidence_groups", [])
        ]
        for rule in rules
    }
    wanted = {passage for found in groups.values() for group in found for passage in group}
    released: set[uuid.UUID] = set()
    if wanted:
        query = public_passages(session).with_only_columns(Passage.item_id)
        released = set(session.execute(query.where(Passage.item_id.in_(wanted))).scalars())
        released.discard(without)
    return {
        item_id: "complete" if any(group <= released for group in found) else "incomplete"
        for item_id, found in groups.items()
    }


def evidence_state(session: Session, rule_item_id: uuid.UUID) -> EvidenceState:
    """Give the state of the public version. An item with no public version is incomplete."""
    rule = get_released(session, rule_item_id)
    return "incomplete" if rule is None else evidence_states(session, [rule])[rule_item_id]
