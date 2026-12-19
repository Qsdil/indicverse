from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from tests.conftest import publish_fixture

SAMPLE = Path(__file__).resolve().parents[2] / "seed" / "gita_sample.json"


@pytest.fixture(scope="module")
def sample(engine):
    """Publish the sample one time for all the tests of a module."""
    with engine.connect() as connection:
        outer = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            publish_fixture(session, SAMPLE)
            yield session
        outer.rollback()
