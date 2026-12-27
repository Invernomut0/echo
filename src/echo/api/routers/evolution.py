"""Evolution router — /api/evolution: what ECHO changes in itself, and how to undo it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from echo.core.config import settings
from echo.evolution.charter import charter
from echo.evolution.engine import evolution

router = APIRouter(prefix="/api/evolution", tags=["evolution"])


class PauseRequest(BaseModel):
    paused: bool


@router.get("")
async def get_status() -> dict[str, Any]:
    return await evolution.status()


@router.post("/run")
async def run_now() -> dict[str, bool]:
    """Start a trial now, without waiting for ECHO to be idle."""
    if not settings.evolution_enabled:
        raise HTTPException(status_code=409, detail="EVOLUTION_ENABLED è spento in .env")
    if not evolution.start():
        raise HTTPException(status_code=409, detail="Una prova è già in corso")
    return {"ok": True}


@router.post("/cancel")
async def cancel() -> dict[str, bool]:
    return {"ok": await evolution.cancel()}


@router.post("/pause")
async def pause(body: PauseRequest) -> dict[str, bool]:
    await evolution.pause(body.paused)
    return {"ok": True}


@router.post("/trials/{trial_id}/rollback")
async def rollback(trial_id: str) -> dict[str, bool]:
    if problem := await evolution.rollback(trial_id, "Annullata da te"):
        raise HTTPException(status_code=409, detail=problem)
    return {"ok": True}


@router.post("/charter/{version}/restore")
async def restore_charter(version: int) -> dict[str, bool]:
    if not await charter.restore(version):
        raise HTTPException(status_code=404, detail="Versione non trovata")
    return {"ok": True}
