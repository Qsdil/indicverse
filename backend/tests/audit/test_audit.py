import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.modules.audit.service import record, verify_chain
from tests.conftest import login_as, make_user


def _record(db, action="create", target_id="1", **kwargs):
    return record(
        db,
        actor_id=None,
        actor_role="developer",
        action=action,
        target_type="passage",
        target_id=target_id,
        **kwargs,
    )


def test_record_links_to_previous_row(db):
    first = _record(db, "one")
    second = _record(db, "two")
    assert second.prev_hash == first.row_hash


def test_first_row_uses_zero_hash(db):
    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
    db.execute(text("DELETE FROM audit_log"))
    db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change"))
    assert _record(db).prev_hash == "0" * 64


def test_verify_chain_detects_change(db):
    for name in ("a", "b", "c"):
        _record(db, name, before={"x": 1}, after={"x": 2})
    assert verify_chain(db) is True
    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
    db.execute(text("UPDATE audit_log SET action = 'changed' WHERE action = 'b'"))
    db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change"))
    assert verify_chain(db) is False


def test_update_and_delete_are_rejected(db):
    _record(db)
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE audit_log SET action = 'x'"))
    db.rollback()
    _record(db)
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM audit_log"))


def test_truncate_is_rejected(db):
    _record(db)
    with pytest.raises(DBAPIError, match="cannot be changed or deleted"):
        db.execute(text("TRUNCATE audit_log"))


def test_audit_route_lists_entries(client, db):
    login_as(client, make_user(db, "developer", totp=True))
    _record(db, "one", target_id="7")
    _record(db, "two", target_id="8")
    response = client.get("/api/v1/audit", params={"target_type": "passage", "target_id": "7"})
    assert response.status_code == 200
    items = response.json()
    assert [item["action"] for item in items] == ["one"]
