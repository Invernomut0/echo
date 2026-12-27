"""What each interaction cost and how it went — the numbers behind the dashboard.

A :class:`TurnMetrics` travels with the interaction in a context variable, so LLM calls
made anywhere below it are attributed to the right turn, and is saved to SQLite at the end.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from echo.core.db import Base, get_session_factory


class TurnMetricRow(Base):
    __tablename__ = "turn_metrics"

    id: Mapped[str] = mapped_column(primary_key=True)  # interaction id
    created_at: Mapped[str] = mapped_column(index=True)
    source: Mapped[str]
    model: Mapped[str]
    agents: Mapped[str]  # JSON list
    tools: Mapped[str]  # JSON list
    llm_calls: Mapped[int]  # before the answer was complete
    followup_calls: Mapped[int]  # after it
    prompt_tokens: Mapped[int]
    completion_tokens: Mapped[int]
    retrieval_ms: Mapped[int | None]
    first_token_ms: Mapped[int | None]
    total_ms: Mapped[int | None]
    memories: Mapped[int]
    wiki_pages: Mapped[int]
    prediction_error: Mapped[float | None]
    rating: Mapped[int | None]  # user feedback: 1 or -1
    error: Mapped[str | None]
    question: Mapped[str] = mapped_column(server_default="")  # start of both texts, so a
    answer: Mapped[str] = mapped_column(server_default="")  # vote can be understood later


@dataclass
class TurnMetrics:
    id: str
    source: str
    model: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    agents: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    llm_calls: int = 0
    followup_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    retrieval_ms: int | None = None
    first_token_ms: int | None = None
    total_ms: int | None = None
    memories: int = 0
    wiki_pages: int = 0
    prediction_error: float | None = None
    error: str | None = None
    question: str = ""
    answer: str = ""

    async def save(self) -> None:
        """Insert or update this turn, leaving the user's rating alone."""
        values = {
            **asdict(self),
            "created_at": self.created_at.isoformat(),
            "agents": json.dumps(self.agents),
            "tools": json.dumps(self.tools),
        }
        async with get_session_factory()() as session:
            row = await session.get(TurnMetricRow, self.id)
            if row is None:
                session.add(TurnMetricRow(**values))
            else:
                for name, value in values.items():
                    setattr(row, name, value)
            await session.commit()


_current: ContextVar[TurnMetrics | None] = ContextVar("current_turn_metrics", default=None)


def track(metrics: TurnMetrics | None) -> None:
    """Attribute the LLM calls made from here on to *metrics*."""
    _current.set(metrics)


def record_llm_call(prompt_tokens: int, completion_tokens: int) -> None:
    """Charge one provider request to the current turn, if there is one."""
    turn = _current.get()
    if turn is None:
        return
    if turn.total_ms is None:
        turn.llm_calls += 1
    else:
        turn.followup_calls += 1
    turn.prompt_tokens += prompt_tokens
    turn.completion_tokens += completion_tokens


async def get(interaction_id: str) -> TurnMetricRow | None:
    async with get_session_factory()() as session:
        return await session.get(TurnMetricRow, interaction_id)


async def recent(since: datetime, until: datetime | None = None) -> Sequence[TurnMetricRow]:
    """Turns started after *since*, oldest first."""
    query = select(TurnMetricRow).where(TurnMetricRow.created_at >= since.isoformat())
    if until is not None:
        query = query.where(TurnMetricRow.created_at < until.isoformat())
    async with get_session_factory()() as session:
        rows = await session.execute(query.order_by(TurnMetricRow.created_at))
        return rows.scalars().all()


async def rate(interaction_id: str, rating: int | None) -> bool:
    """Store the user's verdict on an answer. False if the interaction is unknown."""
    async with get_session_factory()() as session:
        row = await session.get(TurnMetricRow, interaction_id)
        if row is None:
            return False
        row.rating = rating
        await session.commit()
    return True


def _percentile(values: list[int], q: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def _summarise(rows: Sequence[TurnMetricRow]) -> dict[str, Any]:
    done = [r for r in rows if r.error is None]
    errors = [r.prediction_error for r in done if r.prediction_error is not None]
    rated = [r.rating for r in rows if r.rating]
    count = len(done)
    return {
        "interactions": len(rows),
        "failed": len(rows) - count,
        "first_token_ms_p50": _percentile([r.first_token_ms for r in done if r.first_token_ms], 0.5),
        "total_ms_p50": _percentile([r.total_ms for r in done if r.total_ms], 0.5),
        "total_ms_p95": _percentile([r.total_ms for r in done if r.total_ms], 0.95),
        "calls_per_turn": round(sum(r.llm_calls for r in done) / count, 2) if count else None,
        "tokens": sum(r.prompt_tokens + r.completion_tokens for r in rows),
        "tokens_per_turn": (
            round(sum(r.prompt_tokens + r.completion_tokens for r in done) / count)
            if count else None
        ),
        "memory_hit_rate": (
            round(sum(1 for r in done if r.memories) / count, 3) if count else None
        ),
        "prediction_error": round(sum(errors) / len(errors), 3) if errors else None,
        "rated": len(rated),
        "positive_rate": round(rated.count(1) / len(rated), 3) if rated else None,
    }


async def summary(days: int = 7) -> dict[str, Any]:
    """KPIs for the last *days*, the same span before it, and the raw turns."""
    now = datetime.now(UTC)
    start, previous = now - timedelta(days=days), now - timedelta(days=2 * days)
    async with get_session_factory()() as session:
        rows = (
            await session.execute(
                select(TurnMetricRow)
                .where(TurnMetricRow.created_at >= previous.isoformat())
                .order_by(TurnMetricRow.created_at)
            )
        ).scalars().all()
    current = [r for r in rows if r.created_at >= start.isoformat()]
    return {
        "days": days,
        "current": _summarise(current),
        "previous": _summarise([r for r in rows if r.created_at < start.isoformat()]),
        "turns": [
            {
                "id": r.id,
                "created_at": r.created_at,
                "source": r.source,
                "agents": json.loads(r.agents),
                "tools": json.loads(r.tools),
                "llm_calls": r.llm_calls,
                "tokens": r.prompt_tokens + r.completion_tokens,
                "first_token_ms": r.first_token_ms,
                "total_ms": r.total_ms,
                "memories": r.memories,
                "prediction_error": r.prediction_error,
                "rating": r.rating,
                "error": r.error,
            }
            for r in current[-500:]
        ],
    }
