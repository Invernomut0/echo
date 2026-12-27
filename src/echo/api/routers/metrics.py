"""Metrics router — /api/metrics: cost, latency and quality of the interactions."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from echo.core import turn_metrics
from echo.core.background_budget import background_budget
from echo.evolution import store
from echo.learning.self_evaluation import self_evaluation

router = APIRouter(prefix="/api/metrics", tags=["metrics"])


class FeedbackRequest(BaseModel):
    """User verdict on one answer; null withdraws it."""

    rating: Literal[1, -1] | None


@router.get("")
async def get_metrics(days: int = Query(default=7, ge=1, le=90)) -> dict[str, Any]:
    """KPIs for the last *days*, the same span before it, and the single turns."""
    return {**await turn_metrics.summary(days), "background": background_budget.stats()}


@router.post("/{interaction_id}/feedback")
async def rate_interaction(interaction_id: str, body: FeedbackRequest) -> dict[str, bool]:
    """Record whether an answer was useful."""
    before = await turn_metrics.get(interaction_id)
    if before is None or not await turn_metrics.rate(interaction_id, body.rating):
        raise HTTPException(status_code=404, detail="Interaction not found")
    if body.rating and body.rating != before.rating:
        await self_evaluation.observe_rating(body.rating, before.question, before.answer)
    if body.rating == -1:
        await store.signal("rating", f"rating:{interaction_id}", (
            f"Domanda: {before.question}\nRisposta: {before.answer}\nVoto: non utile"
        ))
    else:
        await store.drop_signal(f"rating:{interaction_id}")  # the user changed their mind
    return {"ok": True}
