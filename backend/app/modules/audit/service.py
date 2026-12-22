import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEntry

ZERO_HASH = "0" * 64
# Fixed key for the transaction-level advisory lock that serializes writers.
AUDIT_LOCK_KEY = 7_406_201_001
VERIFY_ROWS = 1000


def _json_value(value: object) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    # A time without a time zone does not have one clear meaning.
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(UTC).isoformat()
    raise TypeError(f"This type has no canonical JSON: {type(value).__name__}")


def canonical_json(obj: Any) -> str:
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=_json_value
    )


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _hash_object(obj: dict[str, Any] | None) -> str | None:
    return None if obj is None else _sha256(canonical_json(obj))


def _row_hash(
    prev_hash: str,
    *,
    at: datetime,
    actor_id: uuid.UUID | None,
    actor_role: str | None,
    action: str,
    target_type: str,
    target_id: str,
    reason: str | None,
    before_hash: str | None,
    after_hash: str | None,
) -> str:
    fields = {
        "at": at.astimezone(UTC).isoformat(),
        "actor_id": None if actor_id is None else str(actor_id),
        "actor_role": actor_role,
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "reason": reason,
        "before_hash": before_hash,
        "after_hash": after_hash,
    }
    return _sha256(prev_hash + canonical_json(fields))


def record(
    session: Session,
    *,
    actor_id: uuid.UUID | None,
    actor_role: str | None,
    action: str,
    target_type: str,
    target_id: str,
    reason: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditEntry:
    """Add one row to the audit log and link it to the previous row."""
    # FOR UPDATE locks nothing on an empty table. The advisory lock also covers the first row.
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": AUDIT_LOCK_KEY})
    last_hash = session.execute(
        select(AuditEntry.row_hash).order_by(AuditEntry.id.desc()).limit(1).with_for_update()
    ).scalar_one_or_none()
    prev_hash = last_hash or ZERO_HASH
    at = datetime.now(UTC)
    before_hash = _hash_object(before)
    after_hash = _hash_object(after)
    entry = AuditEntry(
        at=at,
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        reason=reason,
        before_hash=before_hash,
        after_hash=after_hash,
        prev_hash=prev_hash,
        row_hash=_row_hash(
            prev_hash,
            at=at,
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            target_type=target_type,
            target_id=target_id,
            reason=reason,
            before_hash=before_hash,
            after_hash=after_hash,
        ),
    )
    session.add(entry)
    session.flush()
    return entry


def verify_chain(session: Session) -> bool:
    """Recompute each row. Return False if a hash or a link does not match.

    The function reads some rows at a time, because the table has no limit.
    """
    expected_prev = ZERO_HASH
    rows = session.execute(
        select(AuditEntry).order_by(AuditEntry.id).execution_options(yield_per=VERIFY_ROWS)
    )
    try:
        for row in rows.scalars():
            if row.prev_hash != expected_prev:
                return False
            recomputed = _row_hash(
                row.prev_hash,
                at=row.at,
                actor_id=row.actor_id,
                actor_role=row.actor_role,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                reason=row.reason,
                before_hash=row.before_hash,
                after_hash=row.after_hash,
            )
            if recomputed != row.row_hash:
                return False
            expected_prev = row.row_hash
    finally:
        # A stop before the last row leaves the cursor of the database open.
        rows.close()
    return True
