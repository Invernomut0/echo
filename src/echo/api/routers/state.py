"""State router — /api/state, /api/state/history."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter

from echo.api.schemas import HistoryPoint, StateResponse
from echo.core import activity, news
from echo.core.pipeline import pipeline
from echo.core.config import settings
from echo.core.llm_providers import provider_model
from echo.plasticity.thermodynamics import thermodynamic_snapshot

router = APIRouter(prefix="/api/state", tags=["state"])


@router.get("", response_model=StateResponse)
async def get_state() -> StateResponse:
    """Current cognitive state snapshot."""
    return StateResponse(
        meta_state=pipeline.meta_state,
        workspace_items=len(pipeline.workspace.snapshot.items),
        identity_beliefs=len(pipeline.identity_graph.all_beliefs()),
        episodic_memories=pipeline.episodic.count(),
        interaction_count=pipeline._interaction_count,
        llm_provider=settings.llm_provider,
        llm_model=provider_model(),
    )


@router.post("/news")
async def get_news(seen: dict[str, str]) -> dict[str, Any]:
    """For each section, how many new things appeared since the time it was last opened.

    ``now`` is the server's clock: the browser marks sections seen with it, since the rows are
    stamped by the server and the browser's clock may differ.
    """
    return {"now": datetime.now(UTC).isoformat(), "counts": await news.counts(seen)}


@router.get("/activity")
async def get_activity() -> dict[str, Any]:
    """What ECHO is doing right now, and when its inner heartbeat beats next."""
    from echo.autonomy.engine import autonomy  # noqa: PLC0415

    beat = autonomy.status()
    return {**activity.current(), "heartbeat": {
        "enabled": beat["enabled"], "next_beat_at": beat["next_beat_at"],
    }}


@router.get("/history", response_model=list[HistoryPoint])
async def get_history(limit: int = 50) -> list[HistoryPoint]:
    """Drive time-series for Recharts plotting."""
    states = await pipeline.meta_tracker.get_history(limit=limit)
    result = []
    for s in states:
        thermo = thermodynamic_snapshot(s)
        result.append(HistoryPoint(
            timestamp=s.timestamp,
            drives={
                "coherence":   s.drives.coherence,
                "curiosity":   s.drives.curiosity,
                "stability":   s.drives.stability,
                "competence":  s.drives.competence,
                "compression": s.drives.compression,
            },
            emotional_valence=s.emotional_valence,
            arousal=s.arousal,
            agent_weights=s.agent_weights,
            drive_weights=s.drives.weights,
            total_motivation=s.drives.total_motivation(),
            free_energy=thermo.free_energy,
            temperature=thermo.temperature,
            internal_energy=thermo.internal_energy,
            entropy=thermo.entropy,
        ))
    return result
