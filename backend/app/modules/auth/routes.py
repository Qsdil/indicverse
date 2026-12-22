from typing import Any

import pyotp
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import DB_SESSION
from app.errors import NO_NUL, AppError
from app.modules.audit.service import record
from app.modules.auth.attempts import active_delay, clear_attempts, start_attempt
from app.modules.auth.deps import COOKIE_NAME, current_user, user_roles
from app.modules.auth.models import User
from app.modules.auth.service import (
    audit_role,
    authenticate,
    email_digest,
    next_step,
    normalize_email,
)
from app.modules.auth.sessions import (
    SESSION_LIFETIME,
    add_totp_failure,
    create_session,
    end_other_sessions,
    lock_user,
    pass_totp,
    use_code,
)
from app.modules.auth.totp import (
    MAX_FAILURES,
    decrypt_secret,
    encrypt_secret,
    provisioning_uri,
    qr_svg,
)
from app.modules.quote.ratelimit import (
    check_rate,
    client_network_key,
    rate_limited_response,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# These responses hold a CSRF token or a TOTP secret. No cache can keep them.
NO_STORE = {"Cache-Control": "no-store"}


class LoginIn(BaseModel):
    email: str = Field(max_length=320, pattern=NO_NUL)
    password: str = Field(max_length=1024)


class TotpIn(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$")


def _delete_cookie(response: Response) -> None:
    """Delete the cookie with the flags of set_cookie. Else a browser can keep a Secure cookie."""
    response.delete_cookie(
        COOKIE_NAME,
        httponly=True,
        samesite="strict",
        secure=get_settings().cookie_secure,
        path="/",
    )


@router.post("/login", response_model=None)
def login(body: LoginIn, request: Request, session: Session = DB_SESSION) -> JSONResponse:
    # Limit online password guessing (Ruling R12). Return the 429. Do not raise it.
    if not check_rate("login:" + client_network_key(request), limit=10, window_seconds=60):
        return rate_limited_response(60)
    # Count an unknown email also. So the answers do not show if an email exists.
    # Count each client alone. So a different client cannot keep the user out (Ruling R63).
    attempt_key = f"password:{email_digest(body.email)}:{client_network_key(request)}"
    wait = start_attempt(attempt_key)
    if wait:
        return rate_limited_response(wait=wait)
    user = authenticate(session, body.email, body.password)
    # A deactivation can end between the password check and the lock. Then the login fails also.
    if user is None or not lock_user(session, user):
        known = session.execute(
            select(User).where(User.email == normalize_email(body.email))
        ).scalar_one_or_none()
        target_id = str(known.id) if known else email_digest(body.email)
        # Return the error. Do not raise it. A raised error rolls back the audit row.
        record(
            session,
            actor_id=None,
            actor_role=None,
            action="auth.login_failed",
            target_type="user",
            target_id=target_id,
        )
        delay = active_delay(attempt_key)
        if delay:
            record(
                session,
                actor_id=None,
                actor_role=None,
                action="auth.login_delayed",
                target_type="user",
                target_id=target_id,
                reason=f"The next login must wait {delay} seconds.",
            )
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "invalid_credentials", "message": "Login failed."}},
        )
    clear_attempts(attempt_key)
    roles = [role for role, _ in user_roles(session, user)]
    token, row = create_session(session, user, request.cookies.get(COOKIE_NAME))
    following = next_step(user, roles)
    # The login of a staff user is complete only after the TOTP check.
    if following == "done":
        end_other_sessions(session, row)
    record(
        session,
        actor_id=user.id,
        actor_role=audit_role(roles),
        action="auth.login",
        target_type="user",
        target_id=str(user.id),
    )
    response = JSONResponse({"next": following, "csrf_token": row.csrf_token}, headers=NO_STORE)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="strict",
        secure=get_settings().cookie_secure,
        path="/",
    )
    return response


@router.post("/logout", response_model=None)
def logout(
    request: Request,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
) -> JSONResponse:
    roles = [role for role, _ in user_roles(session, user)]
    session.delete(request.state.auth_session)
    session.flush()
    record(
        session,
        actor_id=user.id,
        actor_role=audit_role(roles),
        action="auth.logout",
        target_type="user",
        target_id=str(user.id),
    )
    response = JSONResponse({"status": "ok"})
    _delete_cookie(response)
    return response


@router.get("/me")
def me(
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    response.headers.update(NO_STORE)
    return {
        "id": str(user.id),
        "email": user.email,
        "display_name": user.display_name,
        "roles": [{"role": r, "area": a} for r, a in user_roles(session, user)],
        "totp_enabled": user.totp_enabled,
        "totp_passed": request.state.auth_session.totp_passed,
        # The web app keeps this token only in memory. It reads the token again after a reload.
        "csrf_token": request.state.auth_session.csrf_token,
    }


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _session_closed() -> JSONResponse:
    response = _error(401, "session_closed", "The session is closed.")
    _delete_cookie(response)
    return response


def _wrong_code(request: Request, user: User, session: Session, roles: list[str]) -> JSONResponse:
    """Count one wrong code. Return the error. A raised error would roll back the count."""
    row = request.state.auth_session
    failures = add_totp_failure(session, row)
    if failures is None:
        return _session_closed()
    if failures < MAX_FAILURES:
        return _error(400, "invalid_code", "The code is not correct.")
    session.delete(row)
    record(
        session,
        actor_id=user.id,
        actor_role=audit_role(roles),
        action="auth.totp_failed",
        target_type="user",
        target_id=str(user.id),
        reason="Too many wrong codes. The session is closed.",
    )
    return _session_closed()


def _check_code(
    request: Request, user: User, session: Session, roles: list[str], secret: str, code: str
) -> JSONResponse | None:
    """Return None for a correct code, else the error. Count the wrong codes of the user.

    A new login makes a new session. So the count of one session is not sufficient.
    """
    attempt_key = f"totp:{user.id}"
    wait = start_attempt(attempt_key)
    if wait:
        return rate_limited_response(wait=wait)
    if not use_code(session, user, secret, code):
        # Change the session before the audit log. The audit lock must be the last lock.
        response = _wrong_code(request, user, session, roles)
        delay = active_delay(attempt_key)
        if delay:
            record(
                session,
                actor_id=user.id,
                actor_role=audit_role(roles),
                action="auth.totp_delayed",
                target_type="user",
                target_id=str(user.id),
                reason=f"The next code must wait {delay} seconds.",
            )
        return response
    clear_attempts(attempt_key)
    return None


def _passed(
    request: Request, user: User, session: Session, roles: list[str], *actions: str
) -> dict[str, str] | JSONResponse:
    # Change the sessions before the audit log. The audit lock must be the last lock.
    if not pass_totp(session, request.state.auth_session):
        return _session_closed()
    # Only a session that is open can complete the set-up. A verification changes nothing here.
    user.totp_enabled = True
    end_other_sessions(session, request.state.auth_session)
    for action in actions:
        record(
            session,
            actor_id=user.id,
            actor_role=audit_role(roles),
            action=action,
            target_type="user",
            target_id=str(user.id),
        )
    return {"status": "ok"}


@router.post("/totp/enroll")
def totp_enroll(
    response: Response,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
) -> dict[str, Any]:
    if user.totp_enabled:
        raise AppError(409, "already_enrolled", "TOTP is already set up.")
    secret = pyotp.random_base32()
    user.totp_secret_enc = encrypt_secret(secret)
    session.flush()
    uri = provisioning_uri(secret, user.email)
    response.headers.update(NO_STORE)
    return {"otpauth_uri": uri, "qr_svg": qr_svg(uri)}


@router.post("/totp/confirm", response_model=None)
def totp_confirm(
    body: TotpIn,
    request: Request,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
) -> dict[str, str] | JSONResponse:
    if user.totp_enabled:
        raise AppError(409, "already_enrolled", "TOTP is already set up.")
    if not user.totp_secret_enc:
        raise AppError(409, "not_enrolled", "Start the TOTP set-up first.")
    roles = [role for role, _ in user_roles(session, user)]
    secret = decrypt_secret(user.totp_secret_enc)
    error = _check_code(request, user, session, roles, secret, body.code)
    if error is not None:
        return error
    return _passed(request, user, session, roles, "auth.totp_enrolled", "auth.totp_passed")


@router.post("/totp/verify", response_model=None)
def totp_verify(
    body: TotpIn,
    request: Request,
    user: User = Depends(current_user),
    session: Session = DB_SESSION,
) -> dict[str, str] | JSONResponse:
    if not user.totp_enabled or not user.totp_secret_enc:
        raise AppError(409, "not_enrolled", "TOTP is not set up.")
    roles = [role for role, _ in user_roles(session, user)]
    secret = decrypt_secret(user.totp_secret_enc)
    error = _check_code(request, user, session, roles, secret, body.code)
    if error is not None:
        return error
    return _passed(request, user, session, roles, "auth.totp_passed")
