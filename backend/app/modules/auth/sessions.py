import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.modules.auth.models import User, UserSession

SESSION_LIFETIME = timedelta(hours=12)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(session: Session, user: User) -> tuple[str, UserSession]:
    """Make a session. Return the raw token and the row. The row holds only the token hash."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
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


def add_totp_failure(session: Session, row: UserSession) -> int:
    """Add one wrong code in the database. Return the new count. No parallel count is lost."""
    count = session.execute(
        update(UserSession)
        .where(UserSession.id == row.id)
        .values(totp_failures=UserSession.totp_failures + 1)
        .returning(UserSession.totp_failures)
    ).scalar_one()
    row.totp_failures = count
    return count
