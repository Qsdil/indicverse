from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.modules.audit.models import AuditEntry
from app.modules.auth.deps import require_roles
from app.modules.auth.models import User

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


class AuditEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    actor_id: UUID | None
    # The present name of the user. The audit chain does not have it.
    actor_name: str | None = None
    actor_role: str | None
    action: str
    target_type: str
    target_id: str
    reason: str | None
    before_hash: str | None
    after_hash: str | None
    prev_hash: str
    row_hash: str


@router.get(
    "",
    response_model=list[AuditEntryOut],
    dependencies=[Depends(require_roles("developer", "superadmin"))],
)
def list_audit(
    target_type: str | None = None,
    target_id: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    session: Session = DB_SESSION,
) -> list[AuditEntryOut]:
    query = (
        select(AuditEntry, User.display_name)
        .outerjoin(User, User.id == AuditEntry.actor_id)
        .order_by(AuditEntry.id.desc())
        .limit(limit)
    )
    if target_type is not None:
        query = query.where(AuditEntry.target_type == target_type)
    if target_id is not None:
        query = query.where(AuditEntry.target_id == target_id)
    return [
        AuditEntryOut.model_validate(entry).model_copy(update={"actor_name": name})
        for entry, name in session.execute(query)
    ]
