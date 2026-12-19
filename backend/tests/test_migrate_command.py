import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


def test_the_alembic_command_finds_the_app_package(engine):
    """The api container runs the alembic program from the backend directory."""
    result = subprocess.run(
        [Path(sys.executable).parent / "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=os.environ,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "Warning" not in result.stderr
