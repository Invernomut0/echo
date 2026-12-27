"""What ECHO may never change by itself. Standard library only: the guard loads it too.

An agent that can edit its own yardstick improves by moving the yardstick. So the
evaluation, the existing tests, the guard, the budget, the permissions and this file are
out of reach, whatever the reason given.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath

PROTECTED = (
    "src/echo/evolution",
    "src/echo/self_modification",
    "src/echo/evaluation",
    "src/echo/calibration",
    "src/echo/api/security.py",
    "src/echo/api/routers/evolution.py",
    "src/echo/api/server.py",
    "src/echo/core/config.py",
    "src/echo/core/db.py",
    "src/echo/core/subprocess_env.py",
    "src/echo/core/background_budget.py",
    "src/echo/core/runtime_state.py",
    "src/echo/core/turn_metrics.py",
    "src/echo/mcp/client.py",
    "src/echo/memory/goal_metrics.py",
)
EDITABLE = ("src/echo", "frontend/src", "docs")
NEW_TESTS = "tests/autonomous"  # it may add tests here, never touch an existing one
SUFFIXES = frozenset({".py", ".ts", ".tsx", ".css", ".md"})

MAX_FILES = 5
MAX_CHANGED_LINES = 240


def fingerprint(root: Path) -> str:
    """Identifies the Python source on disk, committed or not."""
    digest = hashlib.sha256()
    for path in sorted((root / "src" / "echo").rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]


def _under(path: str, parent: str) -> bool:
    # On macOS and Windows "Evaluation/" and "evaluation/" are the same folder.
    path, parent = path.casefold(), parent.casefold()
    return path == parent or path.startswith(parent + "/")


def why_forbidden(path: str, *, is_new: bool = False) -> str | None:
    """The reason *path* (relative, POSIX) may not be changed, None if it may."""
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts or str(pure) != path:
        return "not a plain path inside the repository"
    if any(part.startswith(".") for part in pure.parts):
        return "hidden file"
    if pure.suffix not in SUFFIXES:
        return f"files of type '{pure.suffix}' are not editable"
    if _under(path, NEW_TESTS):
        # Tests only: a conftest.py there could switch off all the others.
        if str(pure.parent) != NEW_TESTS or not re.fullmatch(r"test_\w+\.py", pure.name):
            return f"a test goes in {NEW_TESTS}/test_<topic>.py"
        return None if is_new else "existing tests are not editable"
    if any(_under(path, p) for p in PROTECTED):
        return "protected: it is part of what keeps ECHO in check"
    if not any(_under(path, p) for p in EDITABLE):
        return "outside the editable folders"
    return None
