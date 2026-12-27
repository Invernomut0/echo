"""Gallery router — /api/gallery: ECHO's artworks and its studio."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from echo.gallery import store
from echo.gallery.studio import studio

router = APIRouter(prefix="/api/gallery", tags=["gallery"])


class CreateRequest(BaseModel):
    kind: Literal["self_portrait", "idea", "painting"] = "painting"
    theme: str = Field(default="", max_length=500)


@router.get("")
async def list_artworks(limit: int = Query(60, ge=1, le=200), kind: str | None = None) -> dict[str, Any]:
    """The latest artworks, newest first, and what the studio is doing."""
    rows, total = await store.recent(limit=limit, kind=kind if kind in store.KINDS else None)
    return {"items": [store.to_dict(r) for r in rows], "total": total, **studio.state}


@router.post("/create", status_code=202)
async def create(body: CreateRequest) -> dict[str, bool]:
    """Ask ECHO for a new artwork; it is drawn in the background."""
    if not studio.start(body.kind, body.theme):
        raise HTTPException(status_code=409, detail="ECHO sta già disegnando")
    return {"ok": True}


@router.delete("/{artwork_id}")
async def remove(artwork_id: str) -> dict[str, bool]:
    if not await store.remove(artwork_id):
        raise HTTPException(status_code=404, detail="Opera non trovata")
    return {"ok": True}
