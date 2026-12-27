"""Tools that turn what ECHO is curious about into searches and goals.

Without them ECHO kept its curiosities in a note of its own, where nothing ever acted on them.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from echo.core import runtime_state
from echo.curiosity.engine import _FIRST_SEARCH_KEY, request_topic, requested_topics
from echo.memory.goal_metrics import knowledge
from echo.memory.goals import MAX_ACTIVE_GOALS, goal_store

if TYPE_CHECKING:
    from echo.mcp.client import MCPClientManager

_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "echo__curiosity_research",
            "description": (
                "Queue a topic for your autonomous research. The next curiosity cycle (when nobody "
                "is talking to you, within about 15 minutes) searches arXiv, Hacker News, Wikipedia "
                "and the web for it and keeps what is new as memories. Use it for something you want "
                "to know; for something you want to reach, with a way to tell when it is done, use "
                "echo__goal_create."
            ),
            "parameters": {
                "type": "object",
                "required": ["topic"],
                "properties": {
                    "topic": {"type": "string", "description": "What to search, 2-6 words, preferably in English."},
                    "why": {"type": "string", "description": "Why you want to know it.", "default": ""},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__goal_create",
            "description": (
                "Set yourself a goal you pursue on your own. It needs 2-3 questions whose answers "
                "tell when it is reached: every hour, while idle, you search for them and keep only "
                "answers backed by a quoted source; each attempt is logged on the goal. "
                f"At most {MAX_ACTIVE_GOALS} goals are active at once."
            ),
            "parameters": {
                "type": "object",
                "required": ["title", "questions"],
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string", "description": "Why you want it.", "default": ""},
                    "questions": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 3},
                    "first_search": {"type": "string", "description": "First search, 2-5 keywords in English.", "default": ""},
                    "priority": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.6},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__goals_list",
            "description": "Your active goals with their questions, answers found and attempts, and the topics waiting to be researched.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


async def _research(args: dict[str, Any]) -> str:
    topic = str(args.get("topic", "")).strip()
    if not topic:
        return json.dumps({"ok": False, "error": "empty topic"})
    waiting = await request_topic(topic, str(args.get("why", "")))
    return json.dumps({"ok": True, "queued": topic, "waiting": waiting,
                       "when": "next curiosity cycle while idle; results appear in the Curiosità page"})


async def _create_goal(args: dict[str, Any]) -> str:
    questions = [str(q).strip() for q in args.get("questions") or [] if str(q).strip()]
    title = str(args.get("title", "")).strip()
    if not title or len(questions) < 2:
        return json.dumps({"ok": False, "error": "a title and at least 2 questions are needed"})
    try:
        goal = await goal_store.create(
            title=title[:200], description=str(args.get("description", ""))[:500],
            priority=max(0.0, min(1.0, float(args.get("priority", 0.6)))),
            tags=["curiosity"], metric=knowledge(questions),
        )
    except (TypeError, ValueError) as e:
        return json.dumps({"ok": False, "error": str(e)})
    queued = await runtime_state.load(_FIRST_SEARCH_KEY, {})
    queued[goal["id"]] = str(args.get("first_search") or questions[0])[:200]
    await runtime_state.save(_FIRST_SEARCH_KEY, queued)
    return json.dumps({"ok": True, "id": goal["id"], "title": goal["title"],
                       "next": "first search in the next goal cycle, at most an hour while idle"},
                      ensure_ascii=False)


async def _list(_args: dict[str, Any]) -> str:
    goals = await goal_store.list_active()
    return json.dumps({
        "goals": [
            {
                "id": g["id"][:8], "title": g["title"], "tags": g["tags"],
                "questions": g["metric"].get("questions", []),
                "answered": sorted(g["metric"].get("answers", {})),
                "progress": g["metric"].get("progress"),
                "attempts": [f"{a['description']} → {a['status']}: {(a['result'] or '')[:120]}" for a in g["actions"][-5:]],
            }
            for g in goals
        ],
        "research_queue": await requested_topics(),
    }, ensure_ascii=False)


def register_curiosity_tools(manager: MCPClientManager) -> None:
    handlers = {"echo__curiosity_research": _research, "echo__goal_create": _create_goal, "echo__goals_list": _list}
    for schema in _TOOLS:
        name = schema["function"]["name"]
        manager.register_internal_tool(name, schema, handlers[name])
