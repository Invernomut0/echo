"""Tools that let ECHO write Python tools for itself, and the registry that exposes them.

Every enabled tool is offered to the model as ``pytool__<name>`` with its own schema.
``echo__pytool_run`` reaches the same tools by name, so a tool written a moment ago can be
used in the same conversation, before the next turn picks up its schema.
"""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any

from echo.pytools import store
from echo.pytools.runner import execute

if TYPE_CHECKING:
    from echo.mcp.client import MCPClientManager

logger = logging.getLogger(__name__)

PREFIX = "pytool__"
MAX_RESULT = 12_000

_CODE_HELP = (
    "Python 3 source that defines a top-level `def run(**kwargs)` (or `async def run`). "
    "It receives the arguments as keyword arguments and returns a JSON-serialisable value. "
    "It runs in a separate interpreter with ECHO's installed packages (httpx, etc.), "
    "open internet access (HTTP/HTTPS, DNS: egress is NOT blocked), "
    "no API keys in the environment, its own working folder and a time limit. print() output is returned too. "
    "For network calls set a timeout and, when one site fails, try another before concluding anything."
)

# Errors that come from a remote host or a URL, not from the tool's environment.
_NETWORK_ERROR = re.compile(
    r"ConnectError|ConnectTimeout|ReadTimeout|RemoteProtocolError|URLError|gaierror|SSLError|"
    r"Connection (?:reset|refused|aborted)|Name or service not known|nodename nor servname",
)
_NETWORK_HINT = (
    "Python tools have open internet access; this error comes from that host or URL, not from a block. "
    "Check the URL, retry, or use another source (e.g. timeapi.io instead of worldtimeapi.org)."
)

_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "echo__pytool_create",
            "description": (
                "Write a new Python tool for yourself and keep it: it becomes a tool you can call from now on "
                "(as pytool__<name>, or through echo__pytool_run). Use it when a task needs computation, "
                "parsing, data processing or an HTTP call to any internet API that no existing tool does "
                "(tools have open internet access). "
                "Pass test_arguments to run it once right away and see whether it works. "
                "The person can see, enable or disable it in the Tools page."
            ),
            "parameters": {
                "type": "object",
                "required": ["name", "description", "code"],
                "properties": {
                    "name": {"type": "string", "description": "snake_case, 2-48 chars, e.g. `word_count`."},
                    "description": {"type": "string", "description": "What it does and when to use it."},
                    "code": {"type": "string", "description": _CODE_HELP},
                    "parameters": {
                        "type": "object",
                        "description": 'JSON Schema of the arguments of run(): {"type": "object", "properties": {...}, "required": [...]}.',
                    },
                    "test_arguments": {"type": "object", "description": "Optional: arguments for a first test run."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__pytool_update",
            "description": "Fix or improve one of your Python tools: new code, description or parameters. Optionally test it.",
            "parameters": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "code": {"type": "string", "description": _CODE_HELP},
                    "parameters": {"type": "object", "description": "JSON Schema of the arguments of run()."},
                    "test_arguments": {"type": "object", "description": "Optional: arguments for a test run."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__pytool_list",
            "description": (
                "List your Python tools (name, description, enabled, last outcome). "
                "Give a name to also read that tool's code and parameters."
            ),
            "parameters": {"type": "object", "properties": {"name": {"type": "string"}}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__pytool_run",
            "description": "Run one of your enabled Python tools by name with the given arguments.",
            "parameters": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string"},
                    "arguments": {"type": "object", "default": {}},
                },
            },
        },
    },
]


def _dump(value: dict[str, Any]) -> str:
    text = json.dumps(value, ensure_ascii=False, default=repr)
    if len(text) <= MAX_RESULT:
        return text
    return json.dumps({**{k: v for k, v in value.items() if k != "result"},
                       "result": text[:MAX_RESULT] + " … [cut]"}, ensure_ascii=False)


def openai_def(row: store.PythonToolRow) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": PREFIX + row.name,
            "description": f"{row.description} (Python tool you wrote yourself.)",
            "parameters": json.loads(row.parameters),
        },
    }


async def run_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run an enabled tool and remember how it went."""
    row = await store.get(name)
    if row is None:
        return {"ok": False, "error": f"no tool named {name!r}"}
    if not row.enabled:
        return {"ok": False, "error": f"the tool {name!r} is disabled; only the person can enable it in the Tools page"}
    if not isinstance(arguments, dict):
        return {"ok": False, "error": "arguments must be a JSON object"}
    out = await execute(row.name, row.code, arguments)
    if not out.get("ok") and _NETWORK_ERROR.search(f"{out.get('error', '')}\n{out.get('traceback', '')}"):
        out["hint"] = _NETWORK_HINT
    await store.record_run(row.name, ok=bool(out.get("ok")), error=str(out.get("error", "")),
                           duration_ms=int(out.get("duration_ms", 0)))
    return out


async def sync(manager: MCPClientManager) -> None:
    """Make the model's tool list match the enabled tools in the store."""
    rows = await store.all_tools(enabled_only=True)
    wanted = {PREFIX + r.name for r in rows}
    for qualified in manager.internal_tool_names():
        if qualified.startswith(PREFIX) and qualified not in wanted:
            manager.unregister_internal_tool(qualified)
    for row in rows:
        manager.register_internal_tool(PREFIX + row.name, openai_def(row), _handler(row.name))


def _handler(name: str):
    async def handle(args: dict[str, Any]) -> str:
        return _dump(await run_tool(name, args))
    return handle


def _manager() -> MCPClientManager:
    from echo.mcp import mcp_manager  # noqa: PLC0415

    return mcp_manager


async def _test(name: str, args: dict[str, Any]) -> dict[str, Any] | None:
    test_args = args.get("test_arguments")
    return await run_tool(name, test_args) if isinstance(test_args, dict) else None


async def _create(args: dict[str, Any]) -> str:
    from echo.core.config import settings  # noqa: PLC0415

    try:
        row = await store.add(
            name=str(args.get("name", "")), description=str(args.get("description", "")),
            code=str(args.get("code", "")), parameters=args.get("parameters"), origin="chat",
            enabled=settings.pytools_auto_enable,
        )
    except store.InvalidTool as e:
        return json.dumps({"ok": False, "error": f"{e}. Fix it and call the tool again."})
    await sync(_manager())
    out: dict[str, Any] = {"ok": True, "name": row.name, "enabled": row.enabled, "where": "Tools"}
    if not row.enabled:
        out["note"] = "Saved disabled: the person has to enable it in the Tools page before you can run it."
        return _dump(out)
    out["call_as"] = PREFIX + row.name
    if (test := await _test(row.name, args)) is not None:
        out["test"] = test
    return _dump(out)


async def _update(args: dict[str, Any]) -> str:
    name = str(args.get("name", ""))
    try:
        row = await store.update(
            name, description=args.get("description"), code=args.get("code"), parameters=args.get("parameters"),
        )
    except store.InvalidTool as e:
        return json.dumps({"ok": False, "error": f"{e}. Fix it and call the tool again."})
    if row is None:
        return json.dumps({"ok": False, "error": f"no tool named {name!r}"})
    await sync(_manager())
    out: dict[str, Any] = {"ok": True, "name": row.name, "enabled": row.enabled}
    if (test := await _test(row.name, args)) is not None:
        out["test"] = test
    return _dump(out)


async def _list(args: dict[str, Any]) -> str:
    if name := str(args.get("name", "")).strip():
        row = await store.get(name)
        if row is None:
            return json.dumps({"ok": False, "error": f"no tool named {name!r}"})
        return _dump(store.to_dict(row))
    rows = await store.all_tools()
    return _dump({"tools": [
        {"name": r.name, "description": r.description, "enabled": r.enabled,
         "runs": r.run_count, "last_ok": r.last_ok, "last_error": r.last_error or None}
        for r in rows
    ]})


async def _run(args: dict[str, Any]) -> str:
    return _dump(await run_tool(str(args.get("name", "")), args.get("arguments") or {}))


async def register_pytools(manager: MCPClientManager) -> None:
    handlers = {
        "echo__pytool_create": _create, "echo__pytool_update": _update,
        "echo__pytool_list": _list, "echo__pytool_run": _run,
    }
    for schema in _TOOLS:
        name = schema["function"]["name"]
        manager.register_internal_tool(name, schema, handlers[name])
    await sync(manager)
