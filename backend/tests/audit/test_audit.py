import gc
import uuid
import warnings
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from app.modules.audit.service import canonical_json, record, verify_chain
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


def test_verify_chain_detects_a_broken_link(db):
    for name in ("a", "b", "c"):
        _record(db, name)
    assert verify_chain(db) is True
    # The rows a and c stay as they were. Only the link between them breaks.
    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
    db.execute(text("DELETE FROM audit_log WHERE action = 'b'"))
    db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change"))
    assert verify_chain(db) is False


def test_verify_chain_closes_its_cursor_when_it_stops_early(db):
    for name in ("a", "b", "c"):
        _record(db, name)
    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"))
    db.execute(text("UPDATE audit_log SET action = 'changed' WHERE action = 'a'"))
    db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_no_change"))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert verify_chain(db) is False
        gc.collect()
    assert [str(w.message) for w in caught if w.category is ResourceWarning] == []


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


def test_canonical_json_writes_ids_and_times():
    number = uuid.UUID(int=1)
    time = datetime(2026, 12, 20, 5, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    text = '{"at":"2026-12-20T00:00:00+00:00","id":"00000000-0000-0000-0000-000000000001"}'
    assert canonical_json({"id": number, "at": time}) == text
    assert canonical_json({"at": time.astimezone(UTC), "id": number}) == text
    # The result for plain values does not change. The old hashes depend on it.
    assert canonical_json({"b": [1, None, True], "a": "é"}) == '{"a":"é","b":[1,null,true]}'
    for value in (datetime(2026, 12, 20), {1, 2}):
        with pytest.raises(TypeError):
            canonical_json({"x": value})


def test_the_audit_shows_the_name_of_the_user(client, db):
    user = make_user(db, "superadmin", totp=True)
    login_as(client, user)
    _record(db, "by-the-system", target_id="name-1")
    values = {"actor_role": "developer", "target_type": "passage", "target_id": "name-1"}
    record(db, actor_id=user.id, action="by-a-user", **values)
    record(db, actor_id=uuid.uuid4(), action="by-an-unknown-user", **values)
    items = client.get("/api/v1/audit", params={"target_id": "name-1"}).json()
    assert [(item["action"], item["actor_name"]) for item in items] == [
        ("by-an-unknown-user", None),
        ("by-a-user", "Test superadmin"),
        ("by-the-system", None),
    ]


def test_verify_chain_reads_the_rows_in_parts(db):
    """The table has no limit. A check must not hold all the rows in memory."""
    _record(db)
    cursors = []

    def note(connection, cursor, *rest):
        cursors.append(type(cursor).__name__)

    connection = db.connection()
    event.listen(connection, "after_cursor_execute", note)
    try:
        assert verify_chain(db) is True
    finally:
        event.remove(connection, "after_cursor_execute", note)
    # A server cursor gives some rows at a time. The usual cursor reads all the rows at once.
    assert cursors == ["ServerCursor"]
