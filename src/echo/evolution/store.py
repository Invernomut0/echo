"""What ECHO noticed, what it tried and how it ended."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from echo.core.db import Base, get_session_factory

# Life of a trial. ``promoting`` and ``reverting`` wait for the guard.
OPEN = ("running", "promoting", "reverting")


def now() -> str:
    return datetime.now(UTC).isoformat()


class SignalRow(Base):
    """A problem, counted: the same traceback a hundred times is one row."""

    __tablename__ = "evolution_signals"

    key: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str]  # error, rating, correction, drive, stagnation, idea
    detail: Mapped[str]  # latest occurrence
    count: Mapped[int]
    first_seen: Mapped[str]
    last_seen: Mapped[str] = mapped_column(index=True)


class TrialRow(Base):
    __tablename__ = "evolution_trials"

    id: Mapped[str] = mapped_column(primary_key=True)
    created_at: Mapped[str] = mapped_column(index=True)
    kind: Mapped[str]  # params, code
    area: Mapped[str]  # opportunity it answers, for learning what is worth trying
    title: Mapped[str]
    hypothesis: Mapped[str]
    change: Mapped[str]  # JSON: {"before", "after"} or {"files", "diff", "commit", "base"}
    status: Mapped[str]  # OPEN, promoted, rejected, failed, rolled_back
    result: Mapped[str]  # JSON: comparison before/after
    reason: Mapped[str]  # why it ended this way
    promoted_at: Mapped[str | None]
    closed_at: Mapped[str | None]
    watched: Mapped[bool] = mapped_column(default=False)  # survived the watch after promotion
    pushed: Mapped[bool] = mapped_column(default=False)


class EvalRow(Base):
    """One evaluation of the version in use."""

    __tablename__ = "evolution_evals"

    id: Mapped[str] = mapped_column(primary_key=True)
    created_at: Mapped[str] = mapped_column(index=True)
    subject: Mapped[str] = mapped_column(index=True)  # revision, parameters and model
    records: Mapped[str]  # JSON


class ParamsRow(Base):
    __tablename__ = "evolution_params"

    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    created_at: Mapped[str]
    values: Mapped[str]  # JSON, only what differs from the configuration
    trial_id: Mapped[str | None]
    note: Mapped[str]


class CharterRow(Base):
    __tablename__ = "evolution_charter"

    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    created_at: Mapped[str]
    values: Mapped[str]  # JSON list of {"name", "text"}
    author: Mapped[str]  # echo, user
    reason: Mapped[str]


# ── Signals ───────────────────────────────────────────────────────────────────

async def signal(kind: str, key: str, detail: str, count: int = 1) -> None:
    async with get_session_factory()() as db:
        row = await db.get(SignalRow, key)
        if row is None:
            db.add(SignalRow(key=key, kind=kind, detail=detail[:4000], count=count,
                             first_seen=now(), last_seen=now()))
        else:
            row.count += count
            row.detail, row.last_seen = detail[:4000], now()
        await db.commit()


async def drop_signal(key: str) -> None:
    async with get_session_factory()() as db:
        row = await db.get(SignalRow, key)
        if row is not None:
            await db.delete(row)
            await db.commit()


async def signals(since: timedelta) -> Sequence[SignalRow]:
    limit = (datetime.now(UTC) - since).isoformat()
    async with get_session_factory()() as db:
        return (await db.execute(
            select(SignalRow).where(SignalRow.last_seen >= limit).order_by(SignalRow.last_seen.desc())
        )).scalars().all()


async def signal_last_seen(key: str) -> datetime | None:
    async with get_session_factory()() as db:
        row = await db.get(SignalRow, key)
    return datetime.fromisoformat(row.last_seen) if row else None


# ── Trials ────────────────────────────────────────────────────────────────────

async def add_trial(kind: str, area: str, title: str, hypothesis: str) -> str:
    trial_id = uuid.uuid4().hex[:12]
    async with get_session_factory()() as db:
        db.add(TrialRow(
            id=trial_id, created_at=now(), kind=kind, area=area, title=title[:200],
            hypothesis=hypothesis[:1000], change="{}", status="running", result="{}", reason="",
        ))
        await db.commit()
    return trial_id


async def update_trial(trial_id: str, **values: Any) -> None:
    """Set columns; ``change`` and ``result`` are given as objects."""
    async with get_session_factory()() as db:
        row = await db.get(TrialRow, trial_id)
        if row is None:
            return
        for name, value in values.items():
            setattr(row, name, json.dumps(value, ensure_ascii=False)
                    if name in ("change", "result") else value)
        if row.status not in OPEN and row.closed_at is None:
            row.closed_at = now()
        await db.commit()


async def trial(trial_id: str) -> TrialRow | None:
    async with get_session_factory()() as db:
        return await db.get(TrialRow, trial_id)


async def trials(limit: int = 100, status: str | None = None) -> Sequence[TrialRow]:
    query = select(TrialRow).order_by(TrialRow.created_at.desc()).limit(limit)
    if status is not None:
        query = query.where(TrialRow.status == status)
    async with get_session_factory()() as db:
        return (await db.execute(query)).scalars().all()


# ── Evaluations of the version in use ─────────────────────────────────────────

async def add_eval(subject: str, records: list[dict[str, Any]]) -> None:
    async with get_session_factory()() as db:
        db.add(EvalRow(id=uuid.uuid4().hex, created_at=now(), subject=subject,
                       records=json.dumps(records, ensure_ascii=False)))
        await db.commit()


async def latest_eval(subject: str | None = None) -> EvalRow | None:
    query = select(EvalRow).order_by(EvalRow.created_at.desc()).limit(1)
    if subject is not None:
        query = query.where(EvalRow.subject == subject)
    async with get_session_factory()() as db:
        return (await db.execute(query)).scalar_one_or_none()


async def eval_history(limit: int = 60) -> Sequence[EvalRow]:
    async with get_session_factory()() as db:
        rows = (await db.execute(
            select(EvalRow).order_by(EvalRow.created_at.desc()).limit(limit)
        )).scalars().all()
    return rows[::-1]


async def latest_pass_rate(kind: str) -> float | None:
    """Pass rate of one kind of case in the last evaluation of the version in use."""
    row = await latest_eval()
    if row is None:
        return None
    checked = [r["passed"] for r in json.loads(row.records)
               if r["kind"] == kind and r["passed"] is not None]
    return sum(checked) / len(checked) if checked else None


# ── Versioned documents: parameters and charter ───────────────────────────────

async def latest_params() -> ParamsRow | None:
    async with get_session_factory()() as db:
        return (await db.execute(
            select(ParamsRow).order_by(ParamsRow.version.desc()).limit(1)
        )).scalar_one_or_none()


async def add_params(values: dict[str, Any], trial_id: str | None, note: str) -> int:
    async with get_session_factory()() as db:
        row = ParamsRow(created_at=now(), values=json.dumps(values, ensure_ascii=False),
                        trial_id=trial_id, note=note)
        db.add(row)
        await db.commit()
        return row.version


async def charters(limit: int = 30) -> Sequence[CharterRow]:
    async with get_session_factory()() as db:
        return (await db.execute(
            select(CharterRow).order_by(CharterRow.version.desc()).limit(limit)
        )).scalars().all()


async def add_charter(values: list[dict[str, str]], author: str, reason: str) -> int:
    async with get_session_factory()() as db:
        row = CharterRow(created_at=now(), values=json.dumps(values, ensure_ascii=False),
                         author=author, reason=reason)
        db.add(row)
        await db.commit()
        return row.version
