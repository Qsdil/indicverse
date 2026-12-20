import hashlib
import secrets
import string
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import DB_SESSION, breaks_constraint
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import AREAS, ROLES, User, UserRole, UserSession
from app.modules.users.models import ApiKey

API_KEY_HEADER = "X-API-Key"
KEY_ALPHABET = string.ascii_lowercase + string.digits
AREA_ROLES = {"reviewer", "expert", "developer"}
NO_AREA_ROLES = {"superadmin", "reader"}


def validate_roles(roles: list[tuple[str, str | None]]) -> None:
    """Raise 422 if the role list is empty or a role and area do not match."""
    if not roles:
        raise AppError(422, "invalid_role", "Give at least one role.")
    for role, area in roles:
        if role not in ROLES:
            raise AppError(422, "invalid_role", f"The role {role} is not known.")
        if area is not None and area not in AREAS:
            raise AppError(422, "invalid_role", f"The area {area} is not known.")
        if role in AREA_ROLES and area is None:
            raise AppError(422, "invalid_role", f"The role {role} needs an area.")
        if role in NO_AREA_ROLES and area is not None:
            raise AppError(422, "invalid_role", f"The role {role} has no area.")
    if len(set(roles)) != len(roles):
        raise AppError(422, "invalid_role", "A role and area pair occurs two times.")


def _role_list(roles: list[tuple[str, str | None]]) -> list[dict[str, Any]]:
    return [{"role": role, "area": area} for role, area in sorted(roles, key=str)]


def replace_roles(
    session: Session,
    *,
    actor: User,
    user: User,
    roles: list[tuple[str, str | None]],
    reason: str | None,
) -> None:
    validate_roles(roles)
    if user.id == actor.id and not any(role == "superadmin" for role, _ in roles):
        raise AppError(409, "self_change", "You cannot remove your own superadmin role.")
    old = session.execute(
        select(UserRole.role, UserRole.area).where(UserRole.user_id == user.id)
    ).all()
    session.execute(delete(UserRole).where(UserRole.user_id == user.id))
    session.flush()
    for role, area in roles:
        session.add(UserRole(user_id=user.id, role=role, area=area))
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role="superadmin",
        action="user.roles_change",
        target_type="user",
        target_id=str(user.id),
        reason=reason,
        before={"roles": _role_list([(r, a) for r, a in old])},
        after={"roles": _role_list(roles)},
    )


def deactivate_user(session: Session, *, actor: User, user: User, reason: str | None) -> None:
    if user.id == actor.id:
        raise AppError(409, "self_change", "You cannot deactivate your own account.")
    _set_active(session, actor, user, False, "user.deactivate", reason)


def activate_user(session: Session, *, actor: User, user: User, reason: str | None) -> None:
    _set_active(session, actor, user, True, "user.activate", reason)


def _set_active(
    session: Session, actor: User, user: User, value: bool, action: str, reason: str | None
) -> None:
    """Change the status and write it to the audit log. The same status changes nothing."""
    session.refresh(user, with_for_update=True)
    if user.is_active == value:
        return
    user.is_active = value
    if not value:
        session.execute(delete(UserSession).where(UserSession.user_id == user.id))
    session.flush()
    record(
        session,
        actor_id=actor.id,
        actor_role="superadmin",
        action=action,
        target_type="user",
        target_id=str(user.id),
        reason=reason,
        before={"is_active": not value},
        after={"is_active": value},
    )


def hash_key(key: str) -> str:
    """Return the SHA-256 hex of a key. A key has high entropy, so a fast hash is correct."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _new_key(session: Session, actor: User, name: str) -> tuple[ApiKey, str]:
    """Add a key with a new prefix. If the prefix exists, use a different one."""
    while True:
        prefix = "".join(secrets.choice(KEY_ALPHABET) for _ in range(8))
        key = f"jg_{prefix}_{secrets.token_urlsafe(32)}"
        row = ApiKey(name=name, prefix=prefix, key_hash=hash_key(key), created_by=actor.id)
        try:
            with session.begin_nested():
                session.add(row)
        except IntegrityError as error:
            if not breaks_constraint(error, "api_keys_prefix_key"):
                raise
        else:
            return row, key


def create_api_key(
    session: Session, *, actor: User, name: str, reason: str | None
) -> tuple[ApiKey, str]:
    """Make a key. Return the row and the full key. The caller shows the key one time."""
    row, key = _new_key(session, actor, name)
    record(
        session,
        actor_id=actor.id,
        actor_role="superadmin",
        action="api_key.create",
        target_type="api_key",
        target_id=str(row.id),
        reason=reason,
        after={"name": name, "prefix": row.prefix},
    )
    return row, key


def revoke_api_key(
    session: Session, *, actor: User, key_id: uuid.UUID, reason: str | None
) -> ApiKey:
    row = session.get(ApiKey, key_id)
    if row is None:
        raise AppError(404, "not_found", "The API key does not exist.")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        session.flush()
        record(
            session,
            actor_id=actor.id,
            actor_role="superadmin",
            action="api_key.revoke",
            target_type="api_key",
            target_id=str(row.id),
            reason=reason,
            before={"revoked": False},
            after={"revoked": True},
        )
    return row


def api_key_client(request: Request, session: Session = DB_SESSION) -> ApiKey:
    """Read the X-API-Key header. Return the key row, or raise 401 for each failure."""
    error = AppError(401, "invalid_api_key", "The API key is not valid.")
    key = request.headers.get(API_KEY_HEADER, "")
    parts = key.split("_", 2)
    if len(parts) != 3 or parts[0] != "jg" or len(parts[1]) != 8:
        raise error
    row = session.execute(select(ApiKey).where(ApiKey.prefix == parts[1])).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise error
    if not secrets.compare_digest(row.key_hash, hash_key(key)):
        raise error
    return row
