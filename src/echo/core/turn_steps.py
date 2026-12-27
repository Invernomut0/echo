"""The visible steps of a turn: what ECHO recalls, whom it asks, which tools it runs.

A step is announced with ``{"_step": {...}}`` when it starts and again, with the same id,
when it ends. The chat draws them as a sequence diagram. The text of ECHO's own reasoning
travels separately, as ``{"_thinking": {"id": ..., "text": ...}}``, because it streams.
"""

from __future__ import annotations

import time
import uuid
from contextvars import ContextVar
from typing import Any

# Enough to see what happened; whole files and web pages do not belong in the chat.
_MAX_TEXT = 4000

# Reasoning of the calls made by the running agent; None when nobody collects it.
agent_thinking: ContextVar[list[str] | None] = ContextVar("agent_thinking", default=None)


def clip(text: str) -> str:
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "…"


class Step:
    """One arrow of the diagram and its answer."""

    def __init__(self, kind: str, name: str, **detail: Any) -> None:
        self.id = uuid.uuid4().hex[:12]
        self._base = {"id": self.id, "kind": kind, "name": name, **detail}
        self._started = time.monotonic()

    def start(self) -> dict[str, Any]:
        return {"_step": {**self._base, "state": "running"}}

    def end(self, *, failed: bool = False, **detail: Any) -> dict[str, Any]:
        return {"_step": {
            **self._base,
            "state": "failed" if failed else "done",
            "ms": round((time.monotonic() - self._started) * 1000),
            **detail,
        }}
