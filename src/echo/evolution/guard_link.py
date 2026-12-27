"""The other end of ``scripts/echo_guard.py``: requests go out, outcomes come back, as files.

Files and not HTTP, because one of the two is usually restarting.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from echo.core.revision import ROOT

_ALIVE_S = 30.0


class GuardLink:
    def __init__(self, box: Path = ROOT / "data" / "evolution") -> None:
        self.box = box

    def alive(self) -> bool:
        try:
            beat = json.loads((self.box / "guard.json").read_text(encoding="utf-8"))
            return time.time() - float(beat["at"]) < _ALIVE_S or (self.box / "request.json").exists()
        except (OSError, ValueError, KeyError):
            return False

    def ask(self, action: str, trial: str, commit: str, *, push: bool) -> None:
        self.box.mkdir(parents=True, exist_ok=True)
        part = self.box / "request.part"
        part.write_text(json.dumps(
            {"action": action, "trial": trial, "commit": commit, "push": push}
        ), encoding="utf-8")
        part.replace(self.box / "request.json")

    def outcomes(self) -> list[tuple[Path, dict[str, Any]]]:
        """What the guard did, oldest first. Delete each file once it has been recorded."""
        found = []
        for path in sorted((self.box / "outcomes").glob("*.json")):
            try:
                found.append((path, json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                path.unlink(missing_ok=True)  # nothing to learn from it
        return found

    def busy(self) -> bool:
        """Whether a request, or its outcome, is still on its way."""
        return (self.box / "request.json").exists() or any((self.box / "outcomes").glob("*.json"))


guard_link = GuardLink()
