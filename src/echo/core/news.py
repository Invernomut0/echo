"""What is new in each section of the UI since the person last opened it.

The sidebar shows a badge with the count next to each section; the browser remembers when
each one was last opened and asks here how many things appeared since.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from echo.core import runtime_state
from echo.core.db import get_session_factory

logger = logging.getLogger(__name__)

CAP = 99


def parse_since(value: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


async def _count(db: AsyncSession, column: Any, since: datetime, *extra: Any) -> int:
    """Rows whose *column* is after *since*: ISO text columns compare as text, DateTime ones as dates."""
    as_text = getattr(column.type, "python_type", None) is str
    value = since.astimezone(UTC).isoformat() if as_text else since.astimezone(UTC).replace(tzinfo=None)
    query = select(func.count()).select_from(column.class_).where(column > value, *extra)
    return int((await db.execute(query)).scalar_one())


# A row is news from when it is finished: a beat or a run is written, or settles, at its end.
async def _autonomy(db: AsyncSession, since: datetime) -> int:
    from echo.autonomy.store import BeatRow  # noqa: PLC0415

    return await _count(db, BeatRow.finished_at, since, BeatRow.status == "acted")


async def _evolution(db: AsyncSession, since: datetime) -> int:
    from echo.evolution.store import TrialRow  # noqa: PLC0415

    return await _count(db, TrialRow.created_at, since)


async def _goals(db: AsyncSession, since: datetime) -> int:
    from echo.memory.goals import GoalRow  # noqa: PLC0415

    naive = since.astimezone(UTC).replace(tzinfo=None)
    query = select(func.count()).select_from(GoalRow).where(
        or_(GoalRow.created_at > naive, GoalRow.achieved_at > naive))
    return int((await db.execute(query)).scalar_one())


async def _tools(db: AsyncSession, since: datetime) -> int:
    from echo.pytools.store import PythonToolRow  # noqa: PLC0415

    return await _count(db, PythonToolRow.created_at, since)


async def _cron(db: AsyncSession, since: datetime) -> int:
    from echo.cron.models import CronRunRow  # noqa: PLC0415

    # Routine runs are many and expected: only failures are news.
    return await _count(db, CronRunRow.finished_at, since, CronRunRow.status == "error")


async def _gallery(db: AsyncSession, since: datetime) -> int:
    from echo.gallery.store import ArtworkRow  # noqa: PLC0415

    return await _count(db, ArtworkRow.created_at, since)


async def _consolidation(db: AsyncSession, since: datetime) -> int:
    from echo.memory.dream_store import DreamRow  # noqa: PLC0415

    return await _count(db, DreamRow.created_at, since)


async def _calibration(db: AsyncSession, since: datetime) -> int:
    from echo.calibration.store import CalibrationSessionRow  # noqa: PLC0415

    return await _count(db, CalibrationSessionRow.created_at, since)


async def _curiosity(since: datetime) -> int:
    from echo.curiosity import engine  # noqa: PLC0415

    cycles = engine._activity_log or await runtime_state.load("curiosity_activity", [])
    found = 0
    for cycle in cycles:
        done = parse_since(cycle.get("finished_at") or "")
        if cycle.get("status") == "completed" and done and done > since:
            found += int(cycle.get("total_stored") or 0)
    return found


async def _growth(since: datetime) -> int:
    at = parse_since(await runtime_state.load("growth_journal_at", "") or "")
    return int(bool(at and at > since))


def _changed_after(path: Path, since: datetime) -> int:
    return int(path.exists() and datetime.fromtimestamp(path.stat().st_mtime, UTC) > since)


async def _personality(since: datetime) -> int:
    return await asyncio.to_thread(_changed_after, Path("data/echo.md"), since)


async def _wiki(since: datetime) -> int:
    from echo.memory.wiki import wiki  # noqa: PLC0415

    def count() -> int:
        pages = wiki._pages
        return sum(_changed_after(p, since) for p in pages.rglob("*.md")) if pages.exists() else 0

    return await asyncio.to_thread(count)


DB_SECTIONS: dict[str, Callable[[AsyncSession, datetime], Awaitable[int]]] = {
    "autonomy": _autonomy, "evolution": _evolution, "goals": _goals, "tools": _tools, "cron": _cron,
    "gallery": _gallery, "consolidation": _consolidation, "calibration": _calibration,
}
OTHER_SECTIONS: dict[str, Callable[[datetime], Awaitable[int]]] = {
    "curiosity": _curiosity, "growth": _growth, "personality": _personality, "wiki": _wiki,
}


async def counts(seen: dict[str, str]) -> dict[str, int]:
    """How many new things each section in *seen* has since the time given for it.

    The database counts share one session, one after the other: they are cheap indexed counts, and
    a session each would take a pool connection per section on every poll of every open tab.
    """
    out: dict[str, int] = {}
    wanted = {s: parse_since(v) for s, v in seen.items() if s in DB_SECTIONS or s in OTHER_SECTIONS}

    async def safely(section: str, work: Awaitable[int]) -> None:
        try:
            out[section] = min(await work, CAP)
        except Exception as exc:  # noqa: BLE001 — one broken section must not hide the others
            logger.debug("News for %s unavailable: %s", section, exc)
            out[section] = 0

    async with get_session_factory()() as db:
        for section, since in wanted.items():
            if section in DB_SECTIONS:
                if since is None:
                    out[section] = 0
                else:
                    await safely(section, DB_SECTIONS[section](db, since))
    await asyncio.gather(*(
        safely(section, OTHER_SECTIONS[section](since)) for section, since in wanted.items()
        if section in OTHER_SECTIONS and since is not None
    ))
    return {section: out.get(section, 0) for section in wanted}
