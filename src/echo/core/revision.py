"""Which version of its own source this process is running."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from echo.self_modification.limits import fingerprint

ROOT = Path(__file__).resolve().parents[3]


@lru_cache(maxsize=1)
def revision() -> str:
    """Fingerprint of the source when first asked, at startup: later edits are not running."""
    return fingerprint(ROOT)
