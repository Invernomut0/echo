"""Autonomy router — /api/autonomy: ECHO's inner heartbeat, its beats, on/off and "beat now"."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from echo.autonomy import store
from echo.autonomy.engine import autonomy

router = APIRouter(prefix="/api/autonomy", tags=["autonomy"])


class EnabledRequest(BaseModel):
    enabled: bool


@router.get("")
async def status(limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    """Whether the heartbeat is on, when it beats next, and the latest beats, newest first."""
    rows, total = await store.recent(limit=limit)
    return {**autonomy.status(), "beats": [store.to_dict(r) for r in rows], "total": total}


@router.put("/enabled")
async def set_enabled(body: EnabledRequest) -> dict[str, Any]:
    await autonomy.set_enabled(body.enabled)
    return autonomy.status()


@router.post("/beat", status_code=202)
async def beat_now() -> dict[str, bool]:
    """Beat now, even while switched off or while someone is chatting."""
    if not autonomy.trigger():
        raise HTTPException(status_code=409, detail="ECHO sta già agendo da solo")
    return {"ok": True}
