import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Read the target column of each foreign key. This fails if the table of the target is not loaded.
CODE = """
import importlib, sys
from app.db import Base
importlib.import_module(sys.argv[1])
keys = [key.column for table in Base.metadata.tables.values() for key in table.foreign_keys]
assert keys
"""


@pytest.mark.parametrize("module", ["app.main", "app.worker", "app.cli"])
def test_each_program_loads_the_tables_that_it_needs(module):
    """Use a new process. The tests import app.main, so they hide a missing import."""
    result = subprocess.run(
        [sys.executable, "-c", CODE, module], cwd=BACKEND_DIR, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
