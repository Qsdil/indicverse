import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.errors import AppError
from app.modules.auth.deps import require_roles, user_roles
from app.modules.auth.models import User
from app.modules.auth.service import create_user, normalize_email
from app.modules.users import service
from app.modules.users.models import ApiKey

router = APIRouter(prefix="/api/v1", tags=["users"])
superadmin = Depends(require_roles("superadmin"))


class RoleIn(BaseModel):
    role: str
    area: str | None = None


class UserIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=200)
    roles: list[RoleIn]
    reason: str | None = None


class RolesIn(BaseModel):
    roles: list[RoleIn]
    reason: str | None = None


class ReasonIn(BaseModel):
    reason: str | None = None


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    reason: str | None = None


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    is_active: bool
    roles: list[RoleIn]


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    revoked_at: datetime | None


def _out(session: Session, user: User) -> UserOut:
    roles = sorted(user_roles(session, user), key=str)
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_active=user.is_active,
        roles=[RoleIn(role=role, area=area) for role, area in roles],
    )


def _get_user(session: Session, user_id: uuid.UUID) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise AppError(404, "not_found", "The user does not exist.")
    return user


def _pairs(roles: list[RoleIn]) -> list[tuple[str, str | None]]:
    return [(item.role, item.area) for item in roles]


@router.get("/users", response_model=list[UserOut])
def list_users(actor: User = superadmin, session: Session = DB_SESSION) -> list[UserOut]:
    users = session.execute(select(User).order_by(User.created_at, User.email)).scalars()
    return [_out(session, user) for user in users]


@router.post("/users", status_code=201, response_model=UserOut)
def add_user(body: UserIn, actor: User = superadmin, session: Session = DB_SESSION) -> UserOut:
    roles = _pairs(body.roles)
    service.validate_roles(roles)
    email = normalize_email(body.email)
    if session.execute(select(User.id).where(User.email == email)).first():
        raise AppError(409, "email_exists", "A user with this email exists.")
    first, *others = roles
    user = create_user(
        session,
        email=email,
        display_name=body.display_name,
        password=body.password,
        role=first[0],
        area=first[1],
        more_roles=others,
        actor_id=actor.id,
        actor_role="superadmin",
        reason=body.reason,
    )
    return _out(session, user)


@router.put("/users/{user_id}/roles", response_model=UserOut)
def change_roles(
    user_id: uuid.UUID,
    body: RolesIn,
    actor: User = superadmin,
    session: Session = DB_SESSION,
) -> UserOut:
    user = _get_user(session, user_id)
    service.replace_roles(
        session, actor=actor, user=user, roles=_pairs(body.roles), reason=body.reason
    )
    return _out(session, user)


@router.post("/users/{user_id}/deactivate", response_model=UserOut)
def deactivate(
    user_id: uuid.UUID,
    body: ReasonIn | None = None,
    actor: User = superadmin,
    session: Session = DB_SESSION,
) -> UserOut:
    user = _get_user(session, user_id)
    service.deactivate_user(session, actor=actor, user=user, reason=body.reason if body else None)
    return _out(session, user)


@router.post("/users/{user_id}/activate", response_model=UserOut)
def activate(
    user_id: uuid.UUID,
    body: ReasonIn | None = None,
    actor: User = superadmin,
    session: Session = DB_SESSION,
) -> UserOut:
    user = _get_user(session, user_id)
    service.activate_user(session, actor=actor, user=user, reason=body.reason if body else None)
    return _out(session, user)


@router.get("/api-keys", response_model=list[ApiKeyOut])
def list_api_keys(actor: User = superadmin, session: Session = DB_SESSION) -> list[ApiKey]:
    return list(session.execute(select(ApiKey).order_by(ApiKey.created_at)).scalars())


@router.post("/api-keys", status_code=201, response_model=None)
def add_api_key(
    body: ApiKeyIn, actor: User = superadmin, session: Session = DB_SESSION
) -> dict[str, str]:
    row, key = service.create_api_key(session, actor=actor, name=body.name, reason=body.reason)
    return {"id": str(row.id), "key": key}


@router.post("/api-keys/{key_id}/revoke", response_model=ApiKeyOut)
def revoke_api_key(
    key_id: uuid.UUID,
    body: ReasonIn | None = None,
    actor: User = superadmin,
    session: Session = DB_SESSION,
) -> ApiKey:
    return service.revoke_api_key(
        session, actor=actor, key_id=key_id, reason=body.reason if body else None
    )
