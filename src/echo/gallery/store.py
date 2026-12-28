"""The gallery's artworks, in SQLite."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Mapped, mapped_column

from echo.core.db import Base, get_session_factory

Kind = Literal["self_portrait", "idea", "painting"]
Origin = Literal["chat", "studio", "cron", "heartbeat"]
KINDS: tuple[str, ...] = ("self_portrait", "idea", "painting")


class ArtworkRow(Base):
    __tablename__ = "artworks"

    id: Mapped[str] = mapped_column(primary_key=True)
    created_at: Mapped[str] = mapped_column(index=True)
    title: Mapped[str]
    explanation: Mapped[str]
    kind: Mapped[str]
    svg: Mapped[str]
    # What it was asked to draw, empty when the idea was its own
    theme: Mapped[str] = mapped_column(default="")
    origin: Mapped[str] = mapped_column(default="studio")
    # Mood and drives when it drew, a short line
    mood: Mapped[str] = mapped_column(default="")
    model: Mapped[str] = mapped_column(default="")


def to_dict(row: ArtworkRow) -> dict[str, Any]:
    return {
        "id": row.id, "created_at": row.created_at, "title": row.title,
        "explanation": row.explanation, "kind": row.kind, "svg": row.svg, "theme": row.theme,
        "origin": row.origin, "mood": row.mood, "model": row.model,
    }


async def add(
    *, title: str, explanation: str, kind: str, svg: str,
    theme: str = "", origin: str = "studio", mood: str = "", model: str = "",
) -> ArtworkRow:
    row = ArtworkRow(
        id=uuid.uuid4().hex, created_at=datetime.now(UTC).isoformat(),
        title=title.strip()[:200] or "Senza titolo", explanation=explanation.strip(),
        kind=kind if kind in KINDS else "painting", svg=svg, theme=theme.strip()[:500],
        origin=origin, mood=mood, model=model,
    )
    async with get_session_factory()() as db:
        db.add(row)
        await db.commit()
    return row


async def recent(limit: int = 60, kind: str | None = None) -> tuple[Sequence[ArtworkRow], int]:
    async with get_session_factory()() as db:
        query = select(ArtworkRow)
        count = select(func.count()).select_from(ArtworkRow)
        if kind:
            query, count = query.where(ArtworkRow.kind == kind), count.where(ArtworkRow.kind == kind)
        rows = (await db.execute(query.order_by(ArtworkRow.created_at.desc()).limit(limit))).scalars().all()
        return rows, (await db.execute(count)).scalar_one()


async def get(artwork_id: str) -> ArtworkRow | None:
    async with get_session_factory()() as db:
        return await db.get(ArtworkRow, artwork_id)


async def remove(artwork_id: str) -> bool:
    async with get_session_factory()() as db:
        result = await db.execute(delete(ArtworkRow).where(ArtworkRow.id == artwork_id))
        await db.commit()
        return bool(result.rowcount)
