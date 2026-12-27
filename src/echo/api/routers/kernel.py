"""MemKernel router — /api/memkernel: the facts behind ECHO's answers."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from echo.memory.kernel import kernel_memory

router = APIRouter(prefix="/api/memkernel", tags=["memkernel"])


@router.get("")
async def get_state() -> dict[str, Any]:
    """Status, space used and every fact in the store."""
    return await kernel_memory.state()


@router.post("/install", status_code=202)
async def install() -> dict[str, bool]:
    """Download the two search models (about 1.3 GB), then switch MemKernel on."""
    if not kernel_memory.install():
        raise HTTPException(status_code=409, detail="Nothing to download")
    return {"ok": True}
