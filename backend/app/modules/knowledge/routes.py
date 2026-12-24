import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.errors import AppError
from app.modules.auth.deps import require_roles, user_roles
from app.modules.auth.models import TOTP_ROLES, Area, User
from app.modules.engine.run import SafetyFlag, safety_flags
from app.modules.knowledge import links, service, updates
from app.modules.knowledge.models import (
    Library,
    Link,
    LinkType,
    Node,
    NodeType,
    Trigger,
    UpdateDecision,
    UpdateKind,
)
from app.modules.knowledge.types import NOT_STATED, RuleType, Storable
from app.modules.review.service import source_ids, waiting_reviews
from app.modules.safety.service import load_patterns
from app.modules.texts.importer import NoNul, Text

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])
links_router = APIRouter(prefix="/api/v1/links", tags=["knowledge"])
updates_router = APIRouter(prefix="/api/v1/rule-updates", tags=["knowledge"])
writer = Depends(require_roles("developer", "superadmin"))
superadmin = Depends(require_roles("superadmin"))
staff = Depends(require_roles("reviewer", "expert", "developer", "superadmin"))
# A reader can have personal items. The service decides which items the user can see.
any_user = Depends(require_roles("reader", "reviewer", "expert", "developer", "superadmin"))

Reason = Annotated[NoNul, Field(max_length=2000), Storable] | None
NeededReason = Annotated[Text, Field(max_length=2000), Storable]


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: NodeType
    label: Annotated[Text, Field(max_length=500), Storable]
    area: Area
    data: dict[str, Any]
    library: Library = "shared"
    reason: Reason = None


class ChangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: int
    data: dict[str, Any]
    reason: Reason = None


class NodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_id: uuid.UUID
    version: int
    type: str
    code: str
    # The label, the data, and the reason are null before the judgement of the reader.
    label: str | None
    data: dict[str, Any] | None
    area: str
    status: str
    library: str
    owner_id: uuid.UUID | None
    created_by: uuid.UUID
    created_at: datetime
    reason: str | None
    # A rollback needs a version that had a release.
    had_release: bool
    # The reader must judge the sources first (R5), with the route of the review item.
    judgement_needed: bool = False
    review_item_id: uuid.UUID | None = None
    source_passage_ids: list[uuid.UUID] = []


class VersionOut(NodeOut):
    # The lines that stop the use of a rule or a claim. The engine does not use such an item.
    safety_flags: list[SafetyFlag] = []


class LinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_item_id: uuid.UUID
    to_item_id: uuid.UUID
    type: LinkType
    weight: float = 1.0
    evidence_passage_id: uuid.UUID | None = None
    origin_source: str = NOT_STATED
    origin_version: str = NOT_STATED


class LinkVersionBody(LinkBody):
    base_version: int
    # A change of a link needs a reason.
    reason: NeededReason


class LinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_id: uuid.UUID
    version: int
    # These fields are null before the judgement of the reader, as in NodeOut.
    from_item_id: uuid.UUID | None
    to_item_id: uuid.UUID | None
    type: str | None
    weight: float | None
    origin_source: str | None
    origin_version: str | None
    evidence_passage_id: uuid.UUID | None
    status: str
    created_by: uuid.UUID
    created_at: datetime
    judgement_needed: bool = False
    review_item_id: uuid.UUID | None = None


class ItemOut(BaseModel):
    code: str
    item_id: uuid.UUID
    versions: list[VersionOut]
    # Only staff see links. A personal item has none.
    links: list[LinkOut] = []


class SuspendBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: NeededReason


class RollbackBody(SuspendBody):
    to_version: int


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_item_id: uuid.UUID
    trigger: Trigger
    kind: UpdateKind
    evidence: Annotated[Text, Field(max_length=2000), Storable]
    passage_item_id: uuid.UUID | None = None
    # The proposed new version. Without it, a person can only write one with the decision edit.
    data: dict[str, Any] | None = None


class UpdateDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: UpdateDecision
    # `new.version` that the page read. None: the update has no draft.
    draft_version: int | None
    reason: Reason = None
    data: dict[str, Any] | None = None


def _is_staff(session: Session, user: User) -> bool:
    return any(role in TOTP_ROLES for role, _ in user_roles(session, user))


def _show_nodes[T: NodeOut](
    session: Session, actor: User, rows: list[Node], model: type[T]
) -> list[T]:
    """Give the versions. Hide the text of each one that waits for a judgement of the actor."""
    waiting = waiting_reviews(session, actor, "node", rows)
    sources = source_ids(session, [row for row in rows if row.id in waiting])
    found = []
    for row in rows:
        shown = model.model_validate(row)
        if row.id in waiting:
            shown.label = shown.data = shown.reason = None
            shown.judgement_needed, shown.review_item_id = True, waiting[row.id]
            shown.source_passage_ids = sorted(sources[row.id])
        found.append(shown)
    return found


def _show_links(session: Session, actor: User, rows: list[Link]) -> list[LinkOut]:
    waiting = waiting_reviews(session, actor, "link", rows)
    found = []
    for row in rows:
        shown = LinkOut.model_validate(row)
        if row.id in waiting:
            shown.from_item_id = shown.to_item_id = shown.type = shown.weight = None
            shown.origin_source = shown.origin_version = None
            shown.judgement_needed, shown.review_item_id = True, waiting[row.id]
        found.append(shown)
    return found


@router.get("", response_model=list[NodeOut])
def list_route(
    type: NodeType | None = None,
    rule_type: RuleType | None = None,
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: User = any_user,
    session: Session = DB_SESSION,
) -> list[NodeOut]:
    rows = service.list_items(session, actor, type, offset, _is_staff(session, actor), rule_type)
    return _show_nodes(session, actor, rows, NodeOut)


@router.post("", status_code=201, response_model=NodeOut)
def create_route(body: CreateBody, actor: User = writer, session: Session = DB_SESSION) -> Node:
    return service.create_item(session, actor=actor, **body.model_dump())


@router.get("/{code}", response_model=ItemOut)
def get_route(code: NoNul, actor: User = any_user, session: Session = DB_SESSION) -> dict[str, Any]:
    rows = service.list_versions(session, code, actor)
    staff = _is_staff(session, actor)
    if rows[0].library == "shared" and not staff:
        raise AppError(403, "forbidden", "You do not have the necessary role.")
    versions = _show_nodes(session, actor, rows, VersionOut)
    # The engine examines the text of rules and claims only.
    if rows[0].type in ("rule", "claim"):
        patterns = load_patterns(session)
        for row, shown in zip(rows, versions, strict=True):
            if not shown.judgement_needed:
                shown.safety_flags = safety_flags(
                    session, row.type, row.label, row.data, patterns, library=row.library
                )
    return {
        "code": code,
        "item_id": rows[0].item_id,
        "versions": versions,
        "links": _show_links(session, actor, links.links_of(session, rows[0].item_id))
        if staff
        else [],
    }


@links_router.post("", status_code=201, response_model=LinkOut)
def create_link_route(body: LinkBody, actor: User = writer, session: Session = DB_SESSION) -> Link:
    return links.create_link(session, actor=actor, **body.model_dump())


@links_router.post("/{item_id}/versions", status_code=201, response_model=LinkOut)
def link_version_route(
    item_id: uuid.UUID,
    body: LinkVersionBody,
    actor: User = writer,
    session: Session = DB_SESSION,
) -> Link:
    fields = body.model_dump()
    base_version, reason = fields.pop("base_version"), fields.pop("reason")
    return links.new_link_version(session, item_id, base_version, actor, reason, **fields)


@router.put("/{code}", response_model=NodeOut)
def change_route(
    code: NoNul, body: ChangeBody, actor: User = writer, session: Session = DB_SESSION
) -> Node:
    versions = service.list_versions(session, code, actor)
    service.check_can_change(versions)
    return service.new_version(
        session, versions[0].item_id, body.base_version, body.data, actor, body.reason
    )


@router.post("/{code}/stop", response_model=list[NodeOut])
def stop_route(code: NoNul, actor: User = any_user, session: Session = DB_SESSION) -> list[Node]:
    """Stop a personal rule. Only its owner can do this. For all other persons, it gives 404."""
    return service.stop_personal_rule(session, code, actor)


@router.post("/{code}/suspend", response_model=NodeOut)
def suspend_route(
    code: NoNul, body: SuspendBody, actor: User = superadmin, session: Session = DB_SESSION
) -> Node:
    return updates.suspend(session, code, body.reason, actor)


@router.post("/{code}/rollback", status_code=201, response_model=NodeOut)
def rollback_route(
    code: NoNul, body: RollbackBody, actor: User = superadmin, session: Session = DB_SESSION
) -> Node:
    return updates.rollback(session, code, body.to_version, body.reason, actor)


@updates_router.get("", response_model=None)
def list_updates_route(
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: User = staff,
    session: Session = DB_SESSION,
) -> list[dict[str, Any]]:
    return updates.list_updates(session, offset, actor)


@updates_router.post("", status_code=201, response_model=None)
def propose_route(
    body: UpdateBody, actor: User = writer, session: Session = DB_SESSION
) -> dict[str, Any]:
    row = updates.propose_update(session, actor=actor, **body.model_dump())
    if row is None:
        message = "A person rejected this evidence for this rule. Give different evidence."
        raise AppError(409, "evidence_rejected", message)
    return updates.show_update(session, row, actor)


@updates_router.post("/{update_id}/decision", response_model=None)
def decide_update_route(
    update_id: uuid.UUID,
    body: UpdateDecisionBody,
    actor: User = Depends(require_roles("reviewer", "expert", "superadmin")),
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    updates.check_draft(session, update_id, body.draft_version, actor)
    row = updates.decide_update(session, update_id, body.decision, actor, body.reason, body.data)
    return updates.show_update(session, row, actor)
