"""Calibration router — /api/calibration: what ECHO predicted and what happened."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from echo.calibration import store
from echo.calibration.harness import harness
from echo.core.config import settings

router = APIRouter(prefix="/api/calibration", tags=["calibration"])


class Verdict(BaseModel):
    """Whether a prediction came true; null reopens it."""

    outcome: bool | None


@router.get("")
async def get_report() -> dict[str, Any]:
    """Measures, last session, predictions waiting to be checked and those made in the chat."""
    return {
        **await store.report(),
        "running": harness.progress,
        "error": harness.error,
        "auto": settings.calibration_auto,
        "interval_h": settings.calibration_interval_h,
    }


@router.post("/run", status_code=202)
async def run() -> dict[str, bool]:
    """Check the predictions of the last session and make new ones, in the background."""
    if not harness.start():
        raise HTTPException(status_code=409, detail="A session is already running")
    return {"ok": True}


@router.post("/claims/{claim_id}")
async def settle_claim(claim_id: str, body: Verdict) -> dict[str, bool]:
    """Say how a prediction made in conversation turned out."""
    if not await store.settle_claim(claim_id, body.outcome):
        raise HTTPException(status_code=404, detail="Prediction not found")
    return {"ok": True}
