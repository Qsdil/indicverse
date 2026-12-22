import pytest


@pytest.fixture(autouse=True)
def clean_rate_counters():
    """Replace the fixture of tests/conftest.py. The engine tests need no database."""
    yield
