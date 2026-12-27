"""Small values that must survive a restart: timers, counters, rolling windows.

Kept in SQLite as JSON. Times are wall-clock ISO strings, because ``time.monotonic()``
means nothing to the next process: with it, every restart postponed the REM cycle by
another twelve hours.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Mapped, mapped_column

from echo.core.db import Base, get_session_factory


class RuntimeStateRow(Base):
    __tablename__ = "runtime_state"

    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str]
    updated_at: Mapped[str]


async def load(key: str, default: Any = None) -> Any:
    async with get_session_factory()() as db:
        row = await db.get(RuntimeStateRow, key)
    return default if row is None else json.loads(row.value)


async def save(key: str, value: Any) -> None:
    text, now = json.dumps(value, ensure_ascii=False), datetime.now(UTC).isoformat()
    async with get_session_factory()() as db:
        await db.merge(RuntimeStateRow(key=key, value=text, updated_at=now))
        await db.commit()


async def mark(key: str) -> None:
    """Remember that *key* happened now."""
    await save(key, datetime.now(UTC).isoformat())


async def seconds_since(key: str) -> float:
    """Seconds since :func:`mark`, infinite if it never happened."""
    at = await load(key)
    if not at:
        return float("inf")
    return max(0.0, (datetime.now(UTC) - datetime.fromisoformat(at)).total_seconds())
