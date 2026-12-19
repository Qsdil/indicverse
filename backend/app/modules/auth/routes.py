from typing import Any

import pyotp
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session
from app.errors import AppError
from app.modules.audit.service import record
from app.modules.auth.deps import COOKIE_NAME, current_user, user_roles
from app.modules.auth.models import User
from app.modules.auth.service import (
    audit_role,
    authenticate,
    email_digest,
    next_step,
    normalize_email,
)
from app.modules.auth.sessions import SESSION_LIFETIME, add_totp_failure, create_session
from app.modules.auth.totp import (
    MAX_FAILURES,
    decrypt_secret,
    encrypt_secret,
    provisioning_uri,
    qr_svg,
    verify_code,
)
from app.modules.quote.ratelimit import check_rate, client_key, rate_limited_response

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# These responses hold a CSRF token or a TOTP secret. No cache can keep them.
NO_STORE = {"Cache-Control": "no-store"}


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


class TotpIn(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


@router.post("/login", response_model=None)
def login(body: LoginIn, request: Request, session: Session = Depends(get_session)) -> JSONResponse:
    # Limit online password guessing (Ruling R12). Return the 429. Do not raise it.
    if not check_rate("login:" + client_key(request), limit=10, window_seconds=60):
        return rate_limited_response(60)
    user = authenticate(session, body.email, body.password)
    if user is None:
        known = session.execute(
            select(User).where(User.email == normalize_email(body.email))
        ).scalar_one_or_none()
        # Return the error. Do not raise it. A raised error rolls back the audit row.
        record(
            session,
            actor_id=None,
            actor_role=None,
            action="auth.login_failed",
            target_type="user",
            target_id=str(known.id) if known else email_digest(body.email),
        )
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "invalid_credentials", "message": "Login failed."}},
        )
    roles = [role for role, _ in user_roles(session, user)]
    token, row = create_session(session, user)
    record(
        session,
        actor_id=user.id,
        actor_role=audit_role(roles),
        action="auth.login",
        target_type="user",
        target_id=str(user.id),
    )
    response = JSONResponse(
        {"next": next_step(user, roles), "csrf_token": row.csrf_token}, headers=NO_STORE
    )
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
    session: Session = Depends(get_session),
) -> JSONResponse:
    roles = [role for role, _ in user_roles(session, user)]
    session.delete(request.state.auth_session)
    record(
        session,
        actor_id=user.id,
        actor_role=audit_role(roles),
        action="auth.logout",
        target_type="user",
        target_id=str(user.id),
    )
    response = JSONResponse({"status": "ok"})
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


@router.get("/me")
def me(
    request: Request,
    response: Response,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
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


def _wrong_code(request: Request, user: User, session: Session, roles: list[str]) -> JSONResponse:
    """Count one wrong code. Return the error. A raised error would roll back the count."""
    row = request.state.auth_session
    if add_totp_failure(session, row) < MAX_FAILURES:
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
    response = _error(401, "session_closed", "The session is closed.")
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


def _passed(
    request: Request, user: User, session: Session, roles: list[str], action: str
) -> dict[str, str]:
    request.state.auth_session.totp_passed = True
    request.state.auth_session.totp_failures = 0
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
    session: Session = Depends(get_session),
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
    session: Session = Depends(get_session),
) -> dict[str, str] | JSONResponse:
    if user.totp_enabled:
        raise AppError(409, "already_enrolled", "TOTP is already set up.")
    if not user.totp_secret_enc:
        raise AppError(409, "not_enrolled", "Start the TOTP set-up first.")
    roles = [role for role, _ in user_roles(session, user)]
    if not verify_code(decrypt_secret(user.totp_secret_enc), body.code):
        return _wrong_code(request, user, session, roles)
    user.totp_enabled = True
    record(
        session,
        actor_id=user.id,
        actor_role=audit_role(roles),
        action="auth.totp_enrolled",
        target_type="user",
        target_id=str(user.id),
    )
    return _passed(request, user, session, roles, "auth.totp_passed")


@router.post("/totp/verify", response_model=None)
def totp_verify(
    body: TotpIn,
    request: Request,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict[str, str] | JSONResponse:
    if not user.totp_enabled or not user.totp_secret_enc:
        raise AppError(409, "not_enrolled", "TOTP is not set up.")
    roles = [role for role, _ in user_roles(session, user)]
    if not verify_code(decrypt_secret(user.totp_secret_enc), body.code):
        return _wrong_code(request, user, session, roles)
    return _passed(request, user, session, roles, "auth.totp_passed")
