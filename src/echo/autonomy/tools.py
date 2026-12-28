"""Tools that let ECHO look after itself: journal, personality, memories, calibration, wiki,
curiosity and evolution.

These parts of ECHO already run on their own timers; the tools let ECHO choose to run them
when it judges it is time, from a heartbeat or a chat. The long ones start in the background
and return at once, so a beat is not held for minutes.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
from typing import TYPE_CHECKING, Any

from echo.core import activity
from echo.core.background_budget import Priority, background_budget
from echo.core.config import settings

if TYPE_CHECKING:
    from echo.mcp.client import MCPClientManager

logger = logging.getLogger(__name__)

_running: dict[str, asyncio.Task[Any]] = {}


def _fn(name: str, description: str, properties: dict[str, Any] | None = None,
        required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []},
    }}


_TOOLS = [
    _fn("echo__journal_write",
        "Write a new entry in your growth journal (data/growth_journal.md) about what happened to you "
        "since the last one. Takes about a minute. Skips when nothing happened, unless force is true.",
        {"force": {"type": "boolean", "description": "Write even if nothing new happened."}}),
    _fn("echo__personality_review",
        "Re-read your personality file data/echo.md against how you are now (drives, mood, recent patterns) "
        "and rewrite it if it no longer describes you. Says whether it changed."),
    _fn("echo__memory_consolidate",
        "Consolidate your memories now. 'light' promotes, links and decays recent episodes (a minute or two); "
        "'deep' also dreams (several minutes). Runs in the background and returns at once.",
        {"depth": {"type": "string", "enum": ["light", "deep"]}}),
    _fn("echo__calibration_start",
        "Start a calibration session in the background: check the predictions of the last session against "
        "reality and make new ones. Use echo__calibration_report later to read the result."),
    _fn("echo__wiki_write",
        "Write what you learned into your wiki so it lasts: the text is read, its entities and concepts "
        "get their own pages or update existing ones, and a summary page is filed. Runs in the background.",
        {"title": {"type": "string", "description": "Title of the source page."},
         "text": {"type": "string", "description": "What you want to keep, in full sentences (at least a paragraph)."}},
        ["title", "text"]),
    _fn("echo__curiosity_explore",
        "Run a curiosity cycle now in the background: search the topics in your queue and what recent "
        "conversations raised, and store what you find. Queue a topic first with echo__curiosity_research."),
    _fn("echo__evolution_start",
        "Start one evolution trial in the background: measure yourself, try a change to your parameters or "
        "code, keep it only if the measures improve. Check echo__evolution_status first.",),
]


def _background(name: str, work: Any, priority: Priority) -> bool:
    """Start *work* unless the same job is still running.

    It runs in a fresh context: it is charged to *priority*, not to the beat that started it, and
    it is not part of the chat answer that may have started it.
    """
    job = _running.get(name)
    if job is not None and not job.done():
        work.close()
        return False

    async def run() -> None:
        try:
            with background_budget.spending(priority):
                await work
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Care tool %s failed", name)

    _running[name] = asyncio.create_task(run(), name=f"care-{name}", context=contextvars.Context())
    return True


async def stop() -> None:
    """Cancel the background jobs still running, at shutdown."""
    jobs = [j for j in _running.values() if not j.done()]
    for job in jobs:
        job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)
    _running.clear()


def _make_handlers(pipeline: Any) -> dict[str, Any]:
    async def journal(args: dict[str, Any]) -> str:
        from echo.self_model.growth_journal import write_entry  # noqa: PLC0415

        with activity.doing("acting", "Scrivo nel diario di crescita"):
            result = await write_entry(pipeline, force=bool(args.get("force")))
        return json.dumps({k: (v[:600] if isinstance(v, str) else v) for k, v in result.items()},
                          ensure_ascii=False)

    async def personality(_args: dict[str, Any]) -> str:
        from echo.self_model.echo_md import EchoMdManager  # noqa: PLC0415

        patterns = []
        report = pipeline.consolidation.last_report
        if report is not None:
            patterns = list(report.patterns_found or [])
        with activity.doing("acting", "Rileggo chi sono (echo.md)"):
            changed = await EchoMdManager().review_and_update(meta_state=pipeline.meta_state, patterns=patterns)
        return json.dumps({"ok": True, "changed": changed,
                           "note": "data/echo.md rewritten" if changed else "it still describes you: left as is"})

    async def consolidate(args: dict[str, Any]) -> str:
        deep = args.get("depth") == "deep"
        if pipeline.consolidation.cycle_running:
            return json.dumps({"ok": False, "error": "a consolidation is already running"})
        work = pipeline.consolidation.trigger_rem_now() if deep else pipeline.consolidation.trigger_now()
        started = _background("consolidate", work, Priority.CONSOLIDATION)
        return json.dumps({"ok": started, "depth": "deep" if deep else "light",
                           **({} if started else {"error": "already running"})})

    async def calibrate(_args: dict[str, Any]) -> str:
        from echo.calibration.harness import harness  # noqa: PLC0415

        if not harness.start():
            return json.dumps({"ok": False, "error": "a calibration session is already running"})
        return json.dumps({"ok": True, "when": "a few minutes; read it with echo__calibration_report"})

    async def wiki_write(args: dict[str, Any]) -> str:
        from echo.memory.wiki import wiki  # noqa: PLC0415

        title = " ".join(str(args.get("title") or "").split())[:120]
        text = str(args.get("text") or "").strip()
        if not title or len(text) < 80:
            return json.dumps({"ok": False, "error": "need a title and at least a paragraph of text"})
        started = _background("wiki", wiki.ingest(source_text=text[:12000], title=title, source_type="echo"),
                              Priority.CONSOLIDATION)
        return json.dumps({"ok": started, "title": title,
                           **({} if started else {"error": "a wiki write is still running"})})

    async def explore(_args: dict[str, Any]) -> str:
        from echo.curiosity import engine as curiosity  # noqa: PLC0415

        if curiosity._is_running:
            return json.dumps({"ok": False, "error": "a curiosity cycle is already running"})
        started = _background("curiosity", curiosity.CuriosityEngine().run_cycle(force=True), Priority.CURIOSITY)
        return json.dumps({"ok": started, "when": "a few minutes; findings appear in the Curiosità page"})

    async def evolve(_args: dict[str, Any]) -> str:
        from echo.evolution.engine import evolution  # noqa: PLC0415

        if not settings.evolution_enabled:
            return json.dumps({"ok": False, "error": "evolution is switched off; use echo__evolution_suggest"})
        reason = await evolution.blocked()
        if reason:
            return json.dumps({"ok": False, "error": f"not now: {reason}"})
        if not evolution.start():
            return json.dumps({"ok": False, "error": "a trial is already running"})
        return json.dumps({"ok": True, "when": "tens of minutes; see echo__evolution_status"})

    return {
        "echo__journal_write": journal, "echo__personality_review": personality,
        "echo__memory_consolidate": consolidate, "echo__calibration_start": calibrate,
        "echo__wiki_write": wiki_write, "echo__curiosity_explore": explore,
        "echo__evolution_start": evolve,
    }


def register_care_tools(manager: MCPClientManager, pipeline: Any) -> None:
    handlers = _make_handlers(pipeline)
    for schema in _TOOLS:
        name = schema["function"]["name"]
        manager.register_internal_tool(name, schema, handlers[name])
