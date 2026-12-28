"""What ECHO is doing right now, for the status at the top of the chat.

Every piece of work that can take a while marks itself with :func:`doing`. When more than
one is running, the one that matters most to the person is shown: their own answer first,
then a tool it is using, then what ECHO does on its own.
"""

from __future__ import annotations

import functools
import itertools
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal, ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")

Kind = Literal[
    "answering", "tool", "acting", "researching", "consolidating", "dreaming",
    "drawing", "evolving", "calibrating",
]

# Higher is shown first.
_RANK: dict[str, int] = {
    "tool": 9, "answering": 8, "acting": 7, "evolving": 6, "drawing": 5,
    "researching": 4, "calibrating": 3, "dreaming": 2, "consolidating": 1,
}


@dataclass
class _Doing:
    kind: str
    detail: str
    since: float
    foreground: bool


_ids = itertools.count()
# The work this task is part of: a tool knows whether it belongs to someone's answer.
_inside: ContextVar[str | None] = ContextVar("activity_inside", default=None)
_now: dict[int, _Doing] = {}
_last_done: tuple[str, float] | None = None


@contextmanager
def doing(kind: Kind, detail: str = "", *, foreground: bool | None = None) -> Iterator[None]:
    """Mark *kind* of work as running for the duration of the block.

    *foreground* defaults to whether the block runs inside someone's answer.
    """
    global _last_done
    key = next(_ids)
    if foreground is None:
        foreground = kind == "answering" or _inside.get() == "answering"
    _now[key] = _Doing(kind, detail[:200], time.time(), foreground)
    token = _inside.set("answering" if foreground else (_inside.get() or kind))
    try:
        yield
    finally:
        _inside.reset(token)
        _now.pop(key, None)
        _last_done = (kind, time.time())


def marks(kind: Kind, detail: str = "") -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Decorator: the coroutine counts as *kind* of work while it runs."""
    def wrap(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(fn)
        async def run(*args: P.args, **kwargs: P.kwargs) -> R:
            with doing(kind, detail):
                return await fn(*args, **kwargs)
        return run
    return wrap


def current() -> dict[str, Any]:
    """The work to show now, or ``idle`` with when ECHO last did something."""
    if _now:
        # Someone's answer comes first; within it, or within background work, the tool under
        # way outranks the work that called it.
        top = max(_now.values(), key=lambda d: (d.foreground, _RANK.get(d.kind, 0), d.since))
        return {
            "state": top.kind, "detail": top.detail, "since": top.since,
            "foreground": top.foreground,
            "also": sorted({d.kind for d in _now.values()} - {top.kind}),
        }
    return {
        "state": "idle", "detail": "", "since": _last_done[1] if _last_done else None,
        "foreground": False, "also": [],
    }
