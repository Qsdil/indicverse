from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.modules.audit.models import AuditEntry
from app.modules.auth.deps import require_roles

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


class AuditEntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    actor_id: UUID | None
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
    session: Session = Depends(get_session),
) -> list[AuditEntry]:
    query = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
    if target_type is not None:
        query = query.where(AuditEntry.target_type == target_type)
    if target_id is not None:
        query = query.where(AuditEntry.target_id == target_id)
    return list(session.execute(query).scalars())
