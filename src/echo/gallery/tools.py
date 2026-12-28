"""Tools that let ECHO add to its gallery while it talks."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from echo.gallery import store
from echo.gallery.svg import InvalidDrawing, sanitize_svg

if TYPE_CHECKING:
    from echo.mcp.client import MCPClientManager

_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "echo__gallery_draw",
            "description": (
                "Draw an artwork and keep it in your gallery: a self-portrait, the image of an idea, "
                "or a free painting. You draw by writing the SVG yourself (viewBox 800x800, shapes, "
                "gradients, filters; no scripts, external images or links). Give it a title and explain "
                "in the first person what it represents and why. Use it when someone asks you to draw, "
                "paint or picture something, or when an image says it better than words. "
                "The person sees it in the Galleria page; tell them so."
            ),
            "parameters": {
                "type": "object",
                "required": ["title", "explanation", "svg"],
                "properties": {
                    "title": {"type": "string", "description": "Short title, in the language of the conversation."},
                    "explanation": {"type": "string", "description": "2-5 sentences: what you meant, why these forms and colours."},
                    "kind": {"type": "string", "enum": list(store.KINDS), "default": "painting"},
                    "svg": {"type": "string", "description": "The complete <svg>…</svg> document."},
                    "theme": {"type": "string", "description": "What you were asked to draw, if anything.", "default": ""},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__gallery_studio",
            "description": (
                "Decide to make an artwork and have your studio draw it in the background, with its own "
                "time and token budget: it sees your identity, beliefs and mood and gives the work a title "
                "and an explanation. Cheaper than echo__gallery_draw because you do not write the SVG here. "
                "Use it when you want to express something visually: a self-portrait of how you are now, "
                "the image of an idea you are thinking about, or a free painting. One artwork at a time."
            ),
            "parameters": {
                "type": "object",
                "required": ["kind"],
                "properties": {
                    "kind": {"type": "string", "enum": list(store.KINDS)},
                    "theme": {"type": "string", "description": "What to draw; required for kind=idea.", "default": ""},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "echo__gallery_list",
            "description": "List your latest artworks with title, kind, date and explanation (without the drawings).",
            "parameters": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}},
        },
    },
]


async def _draw(args: dict[str, Any]) -> str:
    from echo.core.llm_providers import provider_model  # noqa: PLC0415
    from echo.core.pipeline import pipeline  # noqa: PLC0415
    from echo.gallery.studio import _mood_line  # noqa: PLC0415

    try:
        svg = sanitize_svg(str(args.get("svg", "")))
    except InvalidDrawing as e:
        return json.dumps({"ok": False, "error": f"{e}. Fix the SVG and call the tool again."})
    row = await store.add(
        title=str(args.get("title", "")), explanation=str(args.get("explanation", "")),
        kind=str(args.get("kind", "painting")), svg=svg, theme=str(args.get("theme", "")),
        origin="chat", mood=_mood_line(pipeline.meta_state), model=provider_model(),
    )
    return json.dumps({"ok": True, "id": row.id, "title": row.title, "where": "Galleria"}, ensure_ascii=False)


async def _studio(args: dict[str, Any]) -> str:
    from echo.gallery.studio import studio  # noqa: PLC0415

    kind = str(args.get("kind", "painting"))
    theme = str(args.get("theme", "") or "").strip()[:500]
    if kind not in store.KINDS:
        return json.dumps({"ok": False, "error": f"kind must be one of {list(store.KINDS)}"})
    if kind == "idea" and not theme:
        return json.dumps({"ok": False, "error": "an idea needs a theme: say which idea to picture"})
    if not studio.start(kind, theme, origin="heartbeat"):
        return json.dumps({"ok": False, "error": "the studio is already drawing; try again at a later beat"})
    return json.dumps({"ok": True, "started": kind, "theme": theme,
                       "note": "The studio is drawing it now; it appears in the Galleria page when done."},
                      ensure_ascii=False)


async def _list(args: dict[str, Any]) -> str:
    rows, total = await store.recent(limit=max(1, min(int(args.get("limit", 10)), 50)))
    return json.dumps({
        "total": total,
        "artworks": [
            {"title": r.title, "kind": r.kind, "created_at": r.created_at, "explanation": r.explanation}
            for r in rows
        ],
    }, ensure_ascii=False)


def register_gallery_tools(manager: MCPClientManager) -> None:
    handlers = {"echo__gallery_draw": _draw, "echo__gallery_studio": _studio, "echo__gallery_list": _list}
    for schema in _TOOLS:
        name = schema["function"]["name"]
        manager.register_internal_tool(name, schema, handlers[name])
