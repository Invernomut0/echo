"""What ECHO can say and ask about its own evolution during a conversation."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from echo.core.config import settings
from echo.evolution import store
from echo.evolution.engine import evolution

if TYPE_CHECKING:
    from echo.mcp.client import MCPClientManager

_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "echo__evolution_status",
            "description": (
                "Read how you are changing yourself: what you are working on, the last trials "
                "with their measured results, what is in force. Use it when asked about your "
                "evolution, your autonomy or changes to your own code."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__evolution_suggest",
            "description": (
                "Put a problem of yours, or an improvement you want, on your own agenda. You "
                "will work on it later, when idle: a change is tried on a copy of you and kept "
                "only if tests and measurements approve. This is the only way to change your "
                "code; nothing changes during the conversation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "The problem, in one line."},
                    "detail": {
                        "type": "string",
                        "description": "What happens, when, and what should happen instead.",
                    },
                },
                "required": ["title", "detail"],
            },
        },
    },
]


async def _status(_args: dict[str, Any]) -> str:
    state = await evolution.status()
    return json.dumps({
        "enabled": state["enabled"], "may_change_code": state["code_enabled"],
        "now": state["progress"] or state["blocked"] or "about to start",
        "evaluation": state["fitness"],
        "agenda": [o["title"] for o in state["agenda"][:5]],
        "changed_settings": {
            p["name"]: p["value"] for p in state["params"] if p["value"] != p["configured"]
        },
        "last_trials": [
            {k: t[k] for k in ("title", "kind", "status", "reason", "created_at")}
            for t in state["trials"][:8]
        ],
    }, ensure_ascii=False)


async def _suggest(args: dict[str, Any]) -> str:
    title = " ".join(str(args.get("title") or "").split())[:120]
    detail = str(args.get("detail") or "").strip()[:3000]
    if not title or not detail:
        return json.dumps({"error": "title and detail are required"})
    slug = re.sub(r"\W+", "-", title.lower()).strip("-")[:60]
    await store.signal("idea", f"idea:{slug}", f"{title}\n{detail}")
    return json.dumps({
        "ok": True,
        "note": "On the agenda." if settings.evolution_enabled
        else "On the agenda, but evolution is off (EVOLUTION_ENABLED).",
    })


def register_evolution_tools(manager: MCPClientManager) -> None:
    handlers = {"echo__evolution_status": _status, "echo__evolution_suggest": _suggest}
    for schema in _TOOLS:
        name = schema["function"]["name"]
        manager.register_internal_tool(name, schema, handlers[name])
