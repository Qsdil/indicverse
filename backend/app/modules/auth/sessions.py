import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.modules.auth.models import User, UserSession
from app.modules.auth.totp import matching_step

SESSION_LIFETIME = timedelta(hours=12)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def lock_user(session: Session, user: User) -> bool:
    """Let one login of a user wait for the other one. Then it can end the session of it.

    Return False if a parallel request deactivated the user.
    """
    # With key_share, a different transaction can still add a row that refers to the user.
    return session.execute(
        select(User.is_active).where(User.id == user.id).with_for_update(key_share=True)
    ).scalar_one()


def create_session(
    session: Session, user: User, old_token: str | None = None
) -> tuple[str, UserSession]:
    """Make a session. Return the raw token and the row. The row holds only the token hash.

    Delete the old session of the same browser, and each session that expired.
    """
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    ended = UserSession.expires_at < now
    if old_token:
        ended = or_(ended, UserSession.token_hash == hash_token(old_token))
    session.execute(delete(UserSession).where(ended))
    row = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        csrf_token=secrets.token_urlsafe(32),
        totp_passed=False,
        expires_at=now + SESSION_LIFETIME,
        created_at=now,
    )
    session.add(row)
    session.flush()
    return token, row


def add_totp_failure(session: Session, row: UserSession) -> int | None:
    """Add one wrong code in the database. Return the new count. No parallel count is lost.

    Return None if a parallel login ended this session.
    """
    count = session.execute(
        update(UserSession)
        .where(UserSession.id == row.id)
        .values(totp_failures=UserSession.totp_failures + 1)
        .returning(UserSession.totp_failures)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if count is not None:
        session.refresh(row)
    return count


def pass_totp(session: Session, row: UserSession) -> bool:
    """Mark the session as complete. Return False if a parallel login ended this session."""
    passed = session.execute(
        update(UserSession)
        .where(UserSession.id == row.id)
        .values(totp_passed=True, totp_failures=0)
        .returning(UserSession.id)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if passed is None:
        return False
    session.refresh(row)
    return True


def end_other_sessions(session: Session, row: UserSession) -> None:
    """Keep only this session of the user. Call this only after the login is complete."""
    session.execute(
        delete(UserSession).where(UserSession.user_id == row.user_id, UserSession.id != row.id)
    )


def use_code(session: Session, user: User, secret: str, code: str) -> bool:
    """Return True if the code is correct and its time step is new. A code works one time."""
    step = matching_step(secret, code)
    if step is None:
        return False
    # One statement does the check and the change, so two parallel requests cannot use one code.
    used = session.execute(
        update(User)
        .where(User.id == user.id, or_(User.totp_last_step.is_(None), User.totp_last_step < step))
        .values(totp_last_step=step)
        .returning(User.id)
    )
    return used.scalar_one_or_none() is not None
