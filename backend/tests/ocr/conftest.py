import shutil

import pytest


def pytest_collection_modifyitems(items):
    """Skip the tests that need the program tesseract if it is not there."""
    if shutil.which("tesseract") is None:
        skip = pytest.mark.skip(reason="The program tesseract is missing. Use the Docker target.")
        for item in items:
            if "tesseract" in item.keywords:
                item.add_marker(skip)
