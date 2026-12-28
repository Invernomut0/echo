"""Python tools router — /api/tools: the tools ECHO wrote, enabled or not, and a way to try them."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from echo.core.config import settings
from echo.mcp import mcp_manager
from echo.pytools import store
from echo.pytools.tools import PREFIX, run_tool, sync

router = APIRouter(prefix="/api/tools", tags=["tools"])


class CreateRequest(BaseModel):
    name: str = Field(max_length=48)
    description: str = Field(max_length=2000)
    code: str = Field(max_length=store.MAX_CODE)
    parameters: dict[str, Any] | None = None
    enabled: bool = True


class UpdateRequest(BaseModel):
    description: str | None = Field(default=None, max_length=2000)
    code: str | None = Field(default=None, max_length=store.MAX_CODE)
    parameters: dict[str, Any] | None = None
    enabled: bool | None = None


class RunRequest(BaseModel):
    arguments: dict[str, Any] = Field(default_factory=dict)


def _out(row: store.PythonToolRow) -> dict[str, Any]:
    return {**store.to_dict(row), "call_as": PREFIX + row.name}


@router.get("")
async def list_tools() -> dict[str, Any]:
    rows = await store.all_tools()
    return {
        "items": [_out(r) for r in rows], "total": len(rows), "enabled": sum(r.enabled for r in rows),
        "auto_enable": settings.pytools_auto_enable,
    }


@router.post("", status_code=201)
async def create(body: CreateRequest) -> dict[str, Any]:
    try:
        row = await store.add(
            name=body.name, description=body.description, code=body.code,
            parameters=body.parameters, origin="user", enabled=body.enabled,
        )
    except store.InvalidTool as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    await sync(mcp_manager)
    return _out(row)


@router.patch("/{name}")
async def update(name: str, body: UpdateRequest) -> dict[str, Any]:
    try:
        row = await store.update(
            name, description=body.description, code=body.code,
            parameters=body.parameters, enabled=body.enabled,
        )
    except store.InvalidTool as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if row is None:
        raise HTTPException(status_code=404, detail="Tool non trovato")
    await sync(mcp_manager)
    return _out(row)


@router.post("/{name}/run")
async def run(name: str, body: RunRequest) -> dict[str, Any]:
    if await store.get(name) is None:
        raise HTTPException(status_code=404, detail="Tool non trovato")
    return await run_tool(name, body.arguments)


@router.delete("/{name}")
async def remove(name: str) -> dict[str, bool]:
    if not await store.remove(name):
        raise HTTPException(status_code=404, detail="Tool non trovato")
    await sync(mcp_manager)
    return {"ok": True}
