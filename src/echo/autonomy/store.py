"""The beats of the inner heartbeat, in SQLite: what ECHO asked itself, did and found."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Mapped, mapped_column

from echo.core.db import Base, get_session_factory

Status = Literal["acted", "rested", "failed"]


class BeatRow(Base):
    __tablename__ = "autonomy_beats"

    id: Mapped[str] = mapped_column(primary_key=True)
    started_at: Mapped[str] = mapped_column(index=True)
    finished_at: Mapped[str] = mapped_column(default="")
    # timer: the heartbeat; manual: "Batti ora" on the page
    trigger: Mapped[str] = mapped_column(default="timer")
    status: Mapped[str] = mapped_column(default="acted")
    question: Mapped[str] = mapped_column(default="")
    # The checklist areas it chose, comma separated: "drawing, journal". Beats from before the
    # checklist hold a repertoire name such as "CREATE A TOOL".
    kind: Mapped[str] = mapped_column(default="")
    # JSON object: its answer to each checklist question, by key
    checklist: Mapped[str] = mapped_column(default="{}")
    decision: Mapped[str] = mapped_column(default="")
    outcome: Mapped[str] = mapped_column(default="")
    # What it means to do at the next beat
    next_step: Mapped[str] = mapped_column(default="")
    # What it told the person, empty when it kept it to itself
    message: Mapped[str] = mapped_column(default="")
    # JSON list of {"tool", "request", "failed"}
    actions: Mapped[str] = mapped_column(default="[]")
    error: Mapped[str] = mapped_column(default="")


def to_dict(row: BeatRow) -> dict[str, Any]:
    return {
        "id": row.id, "started_at": row.started_at, "finished_at": row.finished_at or None,
        "trigger": row.trigger, "status": row.status, "question": row.question, "kind": row.kind,
        "decision": row.decision, "outcome": row.outcome, "next_step": row.next_step,
        "message": row.message, "actions": json.loads(row.actions or "[]"), "error": row.error,
        "checklist": json.loads(row.checklist or "{}"),
    }


def now() -> str:
    return datetime.now(UTC).isoformat()


async def add(**fields: Any) -> BeatRow:
    actions = fields.pop("actions", [])
    row = BeatRow(id=uuid.uuid4().hex, actions=json.dumps(actions, ensure_ascii=False), **fields)
    async with get_session_factory()() as db:
        db.add(row)
        await db.commit()
    return row


async def recent(limit: int = 20) -> tuple[Sequence[BeatRow], int]:
    async with get_session_factory()() as db:
        rows = (await db.execute(
            select(BeatRow).order_by(BeatRow.started_at.desc()).limit(limit)
        )).scalars().all()
        total = (await db.execute(select(func.count()).select_from(BeatRow))).scalar_one()
        return rows, total
