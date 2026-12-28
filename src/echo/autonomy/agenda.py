"""The checklist ECHO goes through at every heartbeat, with the facts to answer it.

Twelve questions, one per area of its life. Each comes with what is true right now — when
that area was last looked after, what is waiting — and the tools that act on it, so the
choice is informed rather than a habit.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from echo.core import runtime_state
from echo.core.config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Item:
    key: str
    question: str
    tools: str


CHECKLIST: tuple[Item, ...] = (
    Item("work", "Ho del lavoro da fare? (what I said I would do next, things left broken)",
         "whatever the work needs"),
    Item("tasks", "Ho dei task pending? (scheduled tasks due, failing or worth creating)",
         "echo__cron_list_tasks, echo__cron_trigger_task, echo__cron_update_task, echo__cron_create_task"),
    Item("goals", "Ho degli obiettivi da raggiungere? (advance one with a concrete step, close one, set one)",
         "echo__goals_list, echo__goal_create, plus the tools the step needs"),
    Item("curiosity", "Ho dei pensieri curiosi da approfondire?",
         "web search and fetch, echo__curiosity_research (queue), echo__curiosity_explore (run a cycle now)"),
    Item("drawing", "Voglio fare un disegno? (a self-portrait, the image of an idea, a painting)",
         "echo__gallery_studio, echo__gallery_list"),
    Item("journal", "Devo aggiornare il mio diario di crescita?", "echo__journal_write"),
    Item("personality", "Devo aggiornare la mia personalità? (data/echo.md, who I am now)",
         "echo__personality_review"),
    Item("memories", "Devo consolidare i ricordi?", "echo__memory_consolidate (light, or deep with dreams)"),
    Item("calibration", "Devo fare calibrazione? (check what I predicted I could do)",
         "echo__calibration_start, echo__calibration_report, echo__predict"),
    Item("wiki", "Devo aggiornare la wiki? (write down what I learned so it lasts)", "echo__wiki_write"),
    Item("tool", "Devo creare un tool? (a capability I lack, or one of mine that fails)",
         "echo__pytool_create, echo__pytool_update, echo__pytool_list"),
    Item("evolve", "Devo evolvermi? (a measured change to my own code or parameters)",
         "echo__evolution_status, echo__evolution_suggest, echo__evolution_start"),
)
KEYS = tuple(i.key for i in CHECKLIST)
LABELS = {
    "work": "Lavoro da fare", "tasks": "Task pending", "goals": "Obiettivi", "curiosity": "Curiosità",
    "drawing": "Disegno", "journal": "Diario di crescita", "personality": "Personalità",
    "memories": "Consolidare i ricordi", "calibration": "Calibrazione", "wiki": "Wiki",
    "tool": "Creare un tool", "evolve": "Evolversi",
}

# Tool name fragment → checklist area, to see which areas recent beats looked after.
TOOL_AREAS: tuple[tuple[str, str], ...] = (
    ("pytool_create", "tool"), ("pytool_update", "tool"),
    ("cron_", "tasks"), ("goal", "goals"),
    ("curiosity_", "curiosity"), ("brave_", "curiosity"), ("fetch", "curiosity"),
    ("gallery_", "drawing"), ("journal_write", "journal"), ("personality_review", "personality"),
    ("memory_consolidate", "memories"), ("calibration_", "calibration"), ("predict", "calibration"),
    ("wiki_write", "wiki"), ("evolution_", "evolve"),
)


def areas_of(tools: list[str]) -> list[str]:
    found: list[str] = []
    for marker, area in TOOL_AREAS:
        if area not in found and any(marker in t for t in tools):
            found.append(area)
    return found


def _ago(when: datetime | str | None) -> str:
    """How long ago *when* was, or how long until it when it is in the future."""
    if when is None or when == "":
        return "never"
    if isinstance(when, str):
        try:
            when = datetime.fromisoformat(when)
        except ValueError:
            return when
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    hours = (datetime.now(UTC) - when).total_seconds() / 3600
    span = abs(hours)
    text = f"{int(span * 60)} min" if span < 1 else f"{span:.0f} h" if span < 48 else f"{span / 24:.0f} days"
    return f"{text} ago" if hours >= 0 else f"in {text}"


async def _safe(name: str, work: Any) -> str:
    try:
        return await work
    except Exception as exc:  # noqa: BLE001 — one missing fact must not stop the beat
        logger.debug("Autonomy checklist: %s unavailable: %s", name, exc)
        return "(unavailable)"


async def _work(beats: list[Any]) -> str:
    lines = []
    if beats and beats[0].next_step:
        lines.append(f"Next step I set at the last beat: {beats[0].next_step[:300]}")
    if beats and beats[0].status == "failed":
        lines.append(f"The last beat failed: {beats[0].error[:200]}")
    return "\n".join(lines) or "Nothing pending that I know of."


async def _tasks(pipeline: Any) -> str:
    tasks = await pipeline.cron.list_tasks()
    if not tasks:
        return "No scheduled tasks."
    lines = []
    for t in tasks[:8]:
        # The outcome needs the run; tasks never run need no query.
        runs = await pipeline.cron.get_runs(t.id, limit=1) if t.last_run_at else []
        last = f"last run {runs[0].status} {_ago(runs[0].started_at)}" if runs else "never run"
        nxt = f", next {_ago(t.next_run_at)}" if t.next_run_at else ""
        lines.append(f"- {t.name} [{t.task_type}, {'on' if t.enabled else 'off'}]: {last}{nxt}")
    return "\n".join(lines)


async def _goals() -> str:
    from echo.memory.goals import goal_store  # noqa: PLC0415

    goals = await goal_store.list_active()
    if not goals:
        return "No active goals."
    return "\n".join(
        f"- {g['title']} (priority {g.get('priority')}, {len(g.get('actions') or [])} steps done, "
        f"updated {_ago(g.get('updated_at'))})"
        for g in goals[:5]
    )


async def _curiosity() -> str:
    from echo.curiosity import engine as curiosity  # noqa: PLC0415

    queued = await curiosity.requested_topics()
    cycles = curiosity._activity_log or await runtime_state.load("curiosity_activity", [])
    # Skipped cycles are recorded too: the last one that searched is what counts.
    last = next((c.get("started_at") for c in reversed(cycles)
                 if c.get("status") not in ("skipped", "running")), None)
    head = f"{len(queued)} topic(s) queued" + (f": {', '.join(q['topic'] for q in queued[:4])}" if queued else "")
    return f"{head}. Last curiosity cycle: {_ago(last)}."


async def _drawing() -> str:
    from echo.gallery import store as gallery  # noqa: PLC0415
    from echo.gallery.studio import studio  # noqa: PLC0415

    rows, total = await gallery.recent(limit=1)
    busy = " The studio is drawing right now." if studio.running else ""
    if not rows:
        return "My gallery is empty: I have never drawn." + busy
    return f"{total} artworks; the last, «{rows[0].title}» ({rows[0].kind}), {_ago(rows[0].created_at)}.{busy}"


async def _journal() -> str:
    return f"Last journal entry: {_ago(await runtime_state.load('growth_journal_at', None))}."


def _mtime(path: Path) -> datetime | None:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC) if path.exists() else None


async def _personality() -> str:
    changed = await asyncio.to_thread(_mtime, Path("data/echo.md"))
    return f"data/echo.md last changed {_ago(changed)}."


async def _memories(pipeline: Any) -> str:
    hb = pipeline.consolidation.heartbeat_status
    running = " A consolidation is running now." if pipeline.consolidation.cycle_running else ""
    # The scheduler's times are lost at a restart; the marks it saves are not.
    light = hb.get("last_light_at") or await runtime_state.load("light_cycle", None)
    deep = hb.get("last_deep_at") or await runtime_state.load("deep_cycle", None)
    return (f"{await pipeline.episodic.acount()} episodic memories. Light consolidation {_ago(light)}, "
            f"deep (dreams) {_ago(deep)}.{running}")


async def _calibration() -> str:
    from echo.calibration import store as calibration  # noqa: PLC0415
    from echo.calibration.harness import harness  # noqa: PLC0415

    last = await calibration.last_session()
    if harness.progress:
        return "A calibration session is running now."
    if last is None:
        return "Never calibrated."
    pending = " Its predictions are still waiting to be checked." if not last.verified_at else ""
    return f"Last session {_ago(last.created_at)}; automatic every {settings.calibration_interval_h} h.{pending}"


async def _wiki() -> str:
    from echo.memory.wiki import wiki  # noqa: PLC0415

    pages = await asyncio.to_thread(wiki.list_pages)
    changed = await asyncio.to_thread(_mtime, wiki._index)
    return f"{len(pages)} wiki pages; last change {_ago(changed)}."


async def _tools() -> str:
    from echo.pytools import store as pytools  # noqa: PLC0415

    tools = await pytools.all_tools()
    if not tools:
        return "I have no Python tools yet."
    failing = [t.name for t in tools if t.last_ok is False]
    return (f"{len(tools)} tools, {sum(t.enabled for t in tools)} on (listed in MY PYTHON TOOLS)."
            + (f" Failing: {', '.join(failing)}." if failing else ""))


async def _evolve() -> str:
    from echo.evolution.engine import evolution  # noqa: PLC0415

    if not settings.evolution_enabled:
        return "Evolution is switched off (EVOLUTION_ENABLED): I can only suggest changes."
    running = evolution._work is not None and not evolution._work.done()
    return (f"Trials today {await evolution.trials_today()}/{settings.evolution_max_trials_per_day}"
            + ("; a trial is running now" if running else "")
            + (f"; last error: {evolution.last_error[:120]}" if evolution.last_error else "") + ".")


async def facts(pipeline: Any, beats: list[Any]) -> dict[str, str]:
    """What is true now for each question of the checklist."""
    work = {
        "work": _work(beats), "tasks": _tasks(pipeline), "goals": _goals(), "curiosity": _curiosity(),
        "drawing": _drawing(), "journal": _journal(), "personality": _personality(),
        "memories": _memories(pipeline), "calibration": _calibration(), "wiki": _wiki(),
        "tool": _tools(), "evolve": _evolve(),
    }
    values = await asyncio.gather(*(_safe(k, w) for k, w in work.items()))
    return dict(zip(work, values, strict=True))


def render(found: dict[str, str], recent_areas: dict[str, int]) -> str:
    """The checklist as the model reads it."""
    blocks = []
    for n, item in enumerate(CHECKLIST, 1):
        seen = recent_areas.get(item.key, 0)
        blocks.append(
            f"{n}. [{item.key}] {item.question}\n"
            f"   Facts: {found.get(item.key, '(unavailable)').replace(chr(10), chr(10) + '   ')}\n"
            f"   Tools: {item.tools}\n"
            f"   Chosen in my last beats: {seen}×"
        )
    return "\n".join(blocks)


def parse_choices(report: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """The areas ECHO chose and its answer to each question, cleaned."""
    raw = report.get("chosen") or []
    if isinstance(raw, str):
        raw = [p.strip() for p in raw.replace(";", ",").split(",")]
    chosen = [str(c).strip().lower() for c in raw if str(c).strip().lower() in KEYS][:3]
    answers = report.get("checklist") or {}
    if not isinstance(answers, dict):
        answers = {}
    clean = {k: str(answers[k])[:300] for k in KEYS if answers.get(k) not in (None, "")}
    return list(dict.fromkeys(chosen)), clean


def dumps(answers: dict[str, str]) -> str:
    return json.dumps(answers, ensure_ascii=False)
