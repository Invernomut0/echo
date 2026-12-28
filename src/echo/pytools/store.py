"""The Python tools, in SQLite, and the checks a tool must pass before it is kept."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from jsonschema import Draft202012Validator, SchemaError
from sqlalchemy import delete, select
from sqlalchemy import update as update_
from sqlalchemy.orm import Mapped, mapped_column

from echo.core.db import Base, get_session_factory

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
MAX_CODE = 50_000
ORIGINS: tuple[str, ...] = ("chat", "user")


class InvalidTool(ValueError):
    """The tool cannot be kept as written; the message says why."""


class PythonToolRow(Base):
    __tablename__ = "python_tools"

    name: Mapped[str] = mapped_column(primary_key=True)
    description: Mapped[str]
    # JSON Schema of the arguments of run(), as the model sees it
    parameters: Mapped[str] = mapped_column(default='{"type": "object", "properties": {}}')
    code: Mapped[str]
    enabled: Mapped[bool] = mapped_column(default=True)
    origin: Mapped[str] = mapped_column(default="chat")
    created_at: Mapped[str]
    updated_at: Mapped[str]
    run_count: Mapped[int] = mapped_column(default=0)
    last_run_at: Mapped[str] = mapped_column(default="")
    last_ok: Mapped[bool | None] = mapped_column(default=None)
    last_error: Mapped[str] = mapped_column(default="")
    last_duration_ms: Mapped[int] = mapped_column(default=0)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def validate_name(name: str) -> str:
    name = name.strip()
    if not NAME_RE.match(name):
        raise InvalidTool(
            "the name must be 2-48 characters, lowercase letters, digits and underscores, starting with a letter"
        )
    return name


def validate_code(code: str) -> str:
    if not code.strip():
        raise InvalidTool("the code is empty")
    if len(code) > MAX_CODE:
        raise InvalidTool(f"the code is longer than {MAX_CODE} characters")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise InvalidTool(f"syntax error at line {e.lineno}: {e.msg}") from e
    if not any(
        isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "run"
        for node in tree.body
    ):
        raise InvalidTool("the code must define a top-level function `run(**kwargs)`")
    return code


def validate_parameters(parameters: Any) -> dict[str, Any]:
    if parameters in (None, "", {}):
        return {"type": "object", "properties": {}}
    if isinstance(parameters, str):
        try:
            parameters = json.loads(parameters)
        except json.JSONDecodeError as e:
            raise InvalidTool(f"parameters is not valid JSON: {e.msg}") from e
    if not isinstance(parameters, dict) or parameters.get("type", "object") != "object":
        raise InvalidTool('parameters must be a JSON Schema object: {"type": "object", "properties": {...}}')
    properties = parameters.get("properties", {})
    if not isinstance(properties, dict):
        raise InvalidTool("parameters.properties must be an object")
    for key, prop in properties.items():
        if not isinstance(prop, dict):
            raise InvalidTool(f'parameters.properties.{key} must be a schema object, e.g. {{"type": "string"}}')
    required = parameters.get("required", [])
    if not isinstance(required, list) or not all(isinstance(r, str) and r in properties for r in required):
        raise InvalidTool("parameters.required must be a list of names listed in parameters.properties")
    try:
        Draft202012Validator.check_schema(parameters)
    except SchemaError as e:
        raise InvalidTool(f"parameters is not a valid JSON Schema: {e.message}") from e
    return {"type": "object", "properties": {}, **parameters}


def to_dict(row: PythonToolRow) -> dict[str, Any]:
    return {
        "name": row.name, "description": row.description, "parameters": json.loads(row.parameters),
        "code": row.code, "enabled": row.enabled, "origin": row.origin,
        "created_at": row.created_at, "updated_at": row.updated_at,
        "run_count": row.run_count, "last_run_at": row.last_run_at or None, "last_ok": row.last_ok,
        "last_error": row.last_error, "last_duration_ms": row.last_duration_ms,
    }


async def add(
    *, name: str, description: str, code: str, parameters: Any = None,
    origin: str = "chat", enabled: bool = True,
) -> PythonToolRow:
    name = validate_name(name)
    if not description.strip():
        raise InvalidTool("the description is empty: say what the tool does and when to use it")
    row = PythonToolRow(
        name=name, description=description.strip()[:2000], code=validate_code(code),
        parameters=json.dumps(validate_parameters(parameters), ensure_ascii=False),
        enabled=enabled, origin=origin if origin in ORIGINS else "chat",
        created_at=_now(), updated_at=_now(),
    )
    async with get_session_factory()() as db:
        if await db.get(PythonToolRow, name) is not None:
            raise InvalidTool(f"a tool named {name!r} already exists")
        db.add(row)
        await db.commit()
    return row


async def update(
    name: str, *, description: str | None = None, code: str | None = None,
    parameters: Any = None, enabled: bool | None = None,
) -> PythonToolRow | None:
    async with get_session_factory()() as db:
        row = await db.get(PythonToolRow, name)
        if row is None:
            return None
        if description is not None:
            if not description.strip():
                raise InvalidTool("the description is empty")
            row.description = description.strip()[:2000]
        if code is not None:
            row.code = validate_code(code)
        if parameters is not None:
            row.parameters = json.dumps(validate_parameters(parameters), ensure_ascii=False)
        if enabled is not None:
            row.enabled = enabled
        row.updated_at = _now()
        await db.commit()
        await db.refresh(row)
        return row


async def record_run(name: str, *, ok: bool, error: str, duration_ms: int) -> None:
    async with get_session_factory()() as db:
        await db.execute(
            update_(PythonToolRow).where(PythonToolRow.name == name).values(
                run_count=PythonToolRow.run_count + 1, last_run_at=_now(), last_ok=ok,
                last_error=error[:1000], last_duration_ms=duration_ms,
            )
        )
        await db.commit()


async def all_tools(enabled_only: bool = False) -> Sequence[PythonToolRow]:
    async with get_session_factory()() as db:
        query = select(PythonToolRow).order_by(PythonToolRow.name)
        if enabled_only:
            query = query.where(PythonToolRow.enabled.is_(True))
        return (await db.execute(query)).scalars().all()


async def get(name: str) -> PythonToolRow | None:
    async with get_session_factory()() as db:
        return await db.get(PythonToolRow, name)


async def remove(name: str) -> bool:
    async with get_session_factory()() as db:
        result = await db.execute(delete(PythonToolRow).where(PythonToolRow.name == name))
        await db.commit()
        return bool(result.rowcount)
