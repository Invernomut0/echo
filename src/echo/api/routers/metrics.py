"""Metrics router — /api/metrics: cost, latency and quality of the interactions."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from echo.core import turn_metrics
from echo.core.background_budget import background_budget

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
    if not await turn_metrics.rate(interaction_id, body.rating):
        raise HTTPException(status_code=404, detail="Interaction not found")
    return {"ok": True}
