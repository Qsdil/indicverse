import secrets
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DB_SESSION
from app.errors import AppError
from app.modules.auth.models import TOTP_ROLES, Role, User, UserRole, UserSession
from app.modules.auth.sessions import hash_token

COOKIE_NAME = "jg_session"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def user_roles(session: Session, user: User) -> list[tuple[str, str | None]]:
    rows = session.execute(
        select(UserRole.role, UserRole.area).where(UserRole.user_id == user.id)
    ).all()
    return [(role, area) for role, area in rows]


def current_user(request: Request, session: Session = DB_SESSION) -> User:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise AppError(401, "not_authenticated", "You must log in.")
    row = session.execute(
        select(UserSession).where(UserSession.token_hash == hash_token(token))
    ).scalar_one_or_none()
    if row is None or row.expires_at < datetime.now(UTC):
        raise AppError(401, "not_authenticated", "You must log in.")
    user = session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise AppError(401, "not_authenticated", "You must log in.")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not secrets.compare_digest(sent, row.csrf_token):
            raise AppError(403, "csrf", "The CSRF token is not correct.")
    request.state.auth_session = row
    return user


def require_roles(*roles: Role) -> Callable[[Request, User, Session], User]:
    """Make a dependency. It needs one of the roles. Staff roles also need a passed TOTP check."""

    def dependency(
        request: Request,
        user: User = Depends(current_user),
        session: Session = DB_SESSION,
    ) -> User:
        held = {role for role, _ in user_roles(session, user)}
        # current_user sets request.state.auth_session. Depends(current_user) makes it run first.
        if not held & set(roles):
            raise AppError(403, "forbidden", "You do not have the necessary role.")
        if held & TOTP_ROLES and not request.state.auth_session.totp_passed:
            raise AppError(403, "totp_required", "You must pass the TOTP check.")
        return user

    return dependency
