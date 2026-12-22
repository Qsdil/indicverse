"""Fixtures for the intake tests."""

import io

import pytest

from app.config import get_settings
from app.modules.register.models import Edition, Source
from app.modules.register.service import add_file
from tests.conftest import make_user


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "storage_dir", str(tmp_path))
    return tmp_path


@pytest.fixture
def add(db, storage):
    """Upload a file to the edition T-1."""
    source = Source(code="T", title_en="T", period="ancient", area="gita_yoga")
    db.add(source)
    db.flush()
    edition = Edition(source_id=source.id, code="T-1", title="T")
    db.add(edition)
    db.flush()
    actor = make_user(db, "developer", totp=True)

    def upload(data, mime="application/pdf"):
        return add_file(
            db,
            actor,
            "developer",
            edition,
            stream=io.BytesIO(data),
            file_name="a",
            mime=mime,
            storage_dir=str(storage),
        )

    return upload
