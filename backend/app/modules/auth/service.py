import hashlib
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import breaks_constraint
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.models import ROLES, TOTP_ROLES, User, UserRole
from app.modules.auth.passwords import DUMMY_HASH, hash_password, verify_password


def normalize_email(email: str) -> str:
    return email.strip().lower()


def email_digest(email: str) -> str:
    """Return the SHA-256 hex of the normalized email. The audit log never holds the raw email."""
    return hashlib.sha256(normalize_email(email).encode("utf-8")).hexdigest()


def authenticate(session: Session, email: str, password: str) -> User | None:
    """Return the user if the password is correct. Use one code path for each failure."""
    user = session.execute(
        select(User).where(User.email == normalize_email(email))
    ).scalar_one_or_none()
    valid = verify_password(password, user.password_hash if user else DUMMY_HASH)
    if user is None or not valid or not user.is_active:
        return None
    return user


def next_step(user: User, roles: list[str]) -> str:
    if set(roles) & TOTP_ROLES:
        return "totp" if user.totp_enabled else "totp_enroll"
    return "done"


def audit_role(roles: list[str]) -> str | None:
    """Give the role with the most rights. The audit log shows one role for each action."""
    return max(roles, key=ROLES.index, default=None)


def create_user(
    session: Session,
    *,
    email: str,
    display_name: str,
    password: str,
    role: str,
    area: str | None = None,
    more_roles: list[tuple[str, str | None]] | None = None,
    actor_id: uuid.UUID | None = None,
    actor_role: str | None = None,
    reason: str | None = None,
) -> User:
    """Add a user with the roles. Raise 409 if the email exists."""
    email = normalize_email(email)
    user = User(email=email, display_name=display_name, password_hash=hash_password(password))
    try:
        with session.begin_nested():
            session.add(user)
    except IntegrityError as error:
        if breaks_constraint(error, "users_email_key"):
            raise AppError(409, "email_exists", "A user with this email exists.") from None
        raise
    session.add(UserRole(user_id=user.id, role=role, area=area))
    for extra_role, extra_area in more_roles or []:
        session.add(UserRole(user_id=user.id, role=extra_role, area=extra_area))
    session.flush()
    after: dict[str, Any] = {"email": email, "role": role, "area": area}
    if more_roles:
        after["more_roles"] = [{"role": r, "area": a} for r, a in more_roles]
    record(
        session,
        actor_id=actor_id,
        actor_role=actor_role,
        action="user.create",
        target_type="user",
        target_id=str(user.id),
        reason=reason,
        after=after,
    )
    return user
