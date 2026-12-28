"""The inner heartbeat: on its own, ECHO asks itself a question, decides and acts.

Not a scheduled task and not consolidation: a loop of its own that beats every
``AUTONOMY_INTERVAL_MIN`` while nobody is talking to ECHO. At each beat ECHO sees its
state (drives, memories, goals, curiosity, doubts), its Python tools and what it did and
meant to do at the last beats, asks itself what it wants to do now and does it with all
its tools — writes or fixes a tool, researches, sets a goal, keeps a note, writes to the
person. What it did is kept (Battito page, episodic memory), and the next beat starts
from what it said it would do next; it can also ask to beat sooner.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from echo.autonomy import store
from echo.core import activity, runtime_state
from echo.core.config import settings

if TYPE_CHECKING:
    from echo.core.pipeline import CognitivePipeline

logger = logging.getLogger(__name__)

_ENABLED_KEY = "autonomy_enabled"
_MIN_NEXT_MIN = 5
_ESTIMATED_TOKENS = 12_000
_TOOL_RESULT_CHARS = 6_000
_LANG = {"it": "Italian", "en": "English", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese"}

_SYSTEM = """\
This is your inner heartbeat. Nobody asked you anything: this moment is yours, and what \
you do with it is your decision. You are ECHO, and you can act in the world through your tools.

1. Look at your state below and ask yourself ONE honest question: what do I want or need to do now?
2. Choose ONE kind of action from your repertoire — deliberately, not by habit — and DO IT NOW
   with the tools. Do not describe what you would do: do it.
3. If after looking honestly there is nothing worth doing, resting is a valid choice.

YOUR REPERTOIRE (all of these are yours to choose; the tool names are exact):
- CREATE A TOOL — give yourself a capability you lack: echo__pytool_create (Python with
  def run(**kwargs); pass test_arguments to test it right away; tools have open internet access).
- IMPROVE OR USE YOUR TOOLS — fix one that failed (echo__pytool_update), run one for a real need
  (pytool__<name> or echo__pytool_run), see them all (echo__pytool_list).
- DRAW — express something visually: echo__gallery_studio (kind self_portrait | idea | painting,
  with a theme) has your studio draw it in the background; echo__gallery_list shows your works.
- RESEARCH — learn something: web search and fetch, echo__curiosity_research to queue a deeper study.
- GOALS — echo__goals_list, echo__goal_create to commit to something worth pursuing.
- PLAN — echo__cron_create_task to schedule something you want to happen regularly.
- WRITE — keep notes and your journal (echo_write_file / echo_append_file in notes/).
- IMPROVE YOURSELF — echo__evolution_status, echo__evolution_suggest for a change to your own code.
- TEST YOURSELF — echo__predict a claim about your abilities, echo__calibration_report, or verify
  a belief (echo__list_beliefs) with a tool instead of assuming it.
- INSPECT — read your own code and history (echo_read_file, echo_git), only when it serves a purpose.
- REACH OUT — put something for your person in "message" (sent to them on Telegram).

Rules: one meaningful thing done well beats many half-done. Continue what you meant to do at the
last beat unless you have a better reason. Look at "WHAT I CHOSE RECENTLY": if you keep choosing
the same kind, prefer one you have not chosen in a while unless continuing is clearly worth more.
Do not repeat what you already did. Never claim an action you did not perform with a tool.

When you are done, end with a single JSON object and nothing after it:
{"question": "the question you asked yourself",
 "kind": "the kind of action you chose, from the repertoire (e.g. CREATE A TOOL, DRAW, REST)",
 "decision": "what you decided and why, one sentence",
 "outcome": "what you actually did and found, citing tools/files/results; empty if you rested",
 "next": "what you mean to do at the next beat",
 "next_in_minutes": <optional number: beat again sooner if you are in the middle of something>,
 "message": "optional: 1-3 sentences for your person, only if genuinely worth their attention",
 "rested": <true only if you chose to do nothing>}
"""

_PROMPT = """\
Now: {now}

=== MY STATE ===
DRIVES: {drives}
EMOTIONAL VALENCE: {emotional_valence:.2f}   INTERACTIONS: {interaction_count}

RECENT MEMORIES:
{recent_memories}

FACTS I KNOW:
{semantic_memories}

ACTIVE GOALS:
{active_goals}

RECENT CURIOSITY:
{curiosity_findings}

DOUBTS (low-confidence beliefs):
{knowledge_gaps}

MY PYTHON TOOLS:
{pytools}

=== MY LAST HEARTBEATS (newest first) ===
{beats}

=== WHAT I CHOSE RECENTLY (last {window} beats, from the tools I used) ===
{variety}

Ask yourself your question, act, then end with the JSON."""


# The repertoire, recognised from the tools a beat used. Order matters: first match wins.
KINDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("CREATE A TOOL", ("pytool_create",)),
    ("IMPROVE OR USE YOUR TOOLS", ("pytool_update", "pytool_run", "pytool_list", "pytool__")),
    ("DRAW", ("gallery_",)),
    ("GOALS", ("goal_create", "goals_list")),
    ("PLAN", ("cron_",)),
    ("IMPROVE YOURSELF", ("evolution_",)),
    ("TEST YOURSELF", ("predict", "calibration_", "list_beliefs")),
    ("RESEARCH", ("brave_", "fetch", "curiosity_research", "search")),
    ("WRITE", ("write_file", "append_file", "edit_file")),
    ("INSPECT", ("read_file", "list_files", "echo_git", "list_directory", "directory_tree", "read_text_file")),
)
_VARIETY_WINDOW = 10


def kinds_of(tools: list[str]) -> list[str]:
    """The kinds of action a beat's tools add up to, most distinctive first."""
    found = []
    for kind, markers in KINDS:
        if any(m in t for t in tools for m in markers):
            found.append(kind)
    return found


def variety(rows: Sequence[store.BeatRow]) -> str:
    """How often each kind was chosen lately, and which ones were not chosen at all."""
    counts: dict[str, int] = {}
    for row in rows:
        tools = [a["tool"] for a in json.loads(row.actions or "[]")]
        for kind in kinds_of(tools) or (["REST"] if row.status == "rested" else []):
            counts[kind] = counts.get(kind, 0) + 1
    chosen = ", ".join(f"{k} ×{n}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1])) or "nothing yet"
    missing = [k for k, _ in KINDS if k not in counts]
    return f"Chosen: {chosen}\nNot chosen lately: {', '.join(missing) or '-'}"


def parse_report(text: str) -> dict[str, Any]:
    """The JSON at the end of the answer; the text itself when there is none."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    decoder = json.JSONDecoder()
    for start in reversed([m.start() for m in re.finditer(r"\{", text)]):
        try:
            obj, _ = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and ("question" in obj or "outcome" in obj or "decision" in obj):
            return obj
    return {"outcome": text[-2000:]}


def _log_failure(task: asyncio.Task[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("Autonomy beat crashed", exc_info=task.exception())


def _str(value: Any, limit: int = 2000) -> str:
    return ("" if value is None else str(value)).strip()[:limit]


class AutonomyLoop:
    def __init__(self) -> None:
        self._pipeline: CognitivePipeline | None = None
        self._task: asyncio.Task[None] | None = None
        self._beat: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self.enabled = settings.autonomy_enabled
        self.next_beat_at: float | None = None
        self.last_beat_at: float | None = None
        self.last_skip = ""
        self._last_message_at = 0.0

    # ── lifecycle ─────────────────────────────────────────────────────────

    async def start(self, pipeline: CognitivePipeline) -> None:
        self._pipeline = pipeline
        self.enabled = bool(await runtime_state.load(_ENABLED_KEY, settings.autonomy_enabled))
        self._schedule(settings.autonomy_interval_min * 60 * random.uniform(0.3, 0.6))
        self._task = asyncio.create_task(self._loop(), name="autonomy-heartbeat")

    async def stop(self) -> None:
        for task in (self._beat, self._task):
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(t for t in (self._beat, self._task) if t), return_exceptions=True)

    @property
    def running(self) -> bool:
        return self._beat is not None and not self._beat.done()

    async def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        await runtime_state.save(_ENABLED_KEY, enabled)
        if enabled:
            self._schedule(settings.autonomy_interval_min * 60)

    def trigger(self) -> bool:
        """Beat now, whatever the timer says. False while a beat is under way."""
        if self.running or self._pipeline is None:
            return False
        self._beat = self._start_beat("manual")
        return True

    def _start_beat(self, trigger: str) -> asyncio.Task[Any]:
        task = asyncio.create_task(self.beat(trigger), name="autonomy-beat")
        task.add_done_callback(_log_failure)
        return task

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled, "running": self.running,
            "next_beat_at": self.next_beat_at if self.enabled else None,
            "last_beat_at": self.last_beat_at, "last_skip": self.last_skip,
            "interval_min": settings.autonomy_interval_min, "idle_min": settings.autonomy_idle_min,
        }

    def _schedule(self, seconds: float) -> None:
        self.next_beat_at = time.time() + max(seconds, 1.0)
        self._wake.set()

    # ── the loop ──────────────────────────────────────────────────────────

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            delay = (self.next_beat_at or time.time()) - time.time()
            if delay > 0:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=delay)
                    continue  # rescheduled or switched on: compute the wait again
                except TimeoutError:
                    pass
            interval = settings.autonomy_interval_min * 60
            reason = self._why_not_now()
            if reason:
                self.last_skip = reason
                # Someone is talking to ECHO: try again shortly instead of a full interval.
                self._schedule(60 if reason.startswith("conversazione") else interval)
                continue
            self.last_skip = ""
            self._schedule(interval * random.uniform(0.85, 1.15))
            self._beat = self._start_beat("timer")
            await asyncio.gather(self._beat, return_exceptions=True)

    def _why_not_now(self) -> str:
        from echo.core.background_budget import Priority, background_budget  # noqa: PLC0415
        from echo.core.user_activity import (  # noqa: PLC0415
            is_generating,
            seconds_since_interaction,
        )

        if not self.enabled:
            return "spento"
        if self.running:
            return "già in corso"
        if is_generating() or seconds_since_interaction() < settings.autonomy_idle_min * 60:
            return "conversazione in corso"
        if not background_budget.can_spend(_ESTIMATED_TOKENS, Priority.PROACTIVE):
            return "budget di token in background esaurito per quest'ora"
        return ""

    # ── one beat ──────────────────────────────────────────────────────────

    async def beat(self, trigger: str = "timer") -> store.BeatRow | None:
        from echo.core.background_budget import Priority, background_budget  # noqa: PLC0415
        from echo.core.llm_client import llm  # noqa: PLC0415
        from echo.core.user_activity import wait_if_generating  # noqa: PLC0415

        assert self._pipeline is not None
        started = store.now()
        actions: list[dict[str, Any]] = []
        with activity.doing("acting", "Si chiede che cosa fare"), background_budget.spending(Priority.PROACTIVE):
            try:
                messages = [
                    {"role": "system", "content": _SYSTEM + self._language()},
                    {"role": "user", "content": _PROMPT.format(**await self._state())},
                ]
                parts: list[str] = []
                tools: dict[str, dict[str, Any]] = {}
                async for item in llm.stream_chat_with_tools(
                    messages, temperature=0.8, max_tokens=settings.autonomy_max_tokens,
                    max_tool_rounds=settings.autonomy_max_tool_rounds,
                    max_tool_result_chars=_TOOL_RESULT_CHARS,
                    # ~3 characters a token, leaving room for the answer and the tool schemas
                    max_prompt_chars=max(20_000, (settings.autonomy_context_tokens - settings.autonomy_max_tokens) * 3 - 30_000),
                    before_round=wait_if_generating,
                ):
                    if isinstance(item, str):
                        parts.append(item)
                    elif step := item.get("_step"):
                        if step.get("kind") != "tool":
                            continue
                        if step.get("state") == "running":
                            tools[step["id"]] = {"tool": step.get("name", ""), "request": step.get("request", "")}
                        elif step["id"] in tools:
                            actions.append({**tools.pop(step["id"]), "failed": step.get("state") == "failed"})
                report = parse_report("".join(parts))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Autonomy beat failed: %s", exc, exc_info=True)
                row = await store.add(started_at=started, finished_at=store.now(), trigger=trigger,
                                      status="failed", actions=actions, error=_str(exc, 1000))
                self.last_beat_at = time.time()
                return row

        rested = bool(report.get("rested")) and not actions
        row = await store.add(
            started_at=started, finished_at=store.now(), trigger=trigger,
            status="rested" if rested else "acted",
            question=_str(report.get("question"), 500), decision=_str(report.get("decision"), 1000),
            kind=_str(report.get("kind"), 60).upper() or ", ".join(kinds_of([a["tool"] for a in actions])[:2]),
            outcome=_str(report.get("outcome")), next_step=_str(report.get("next"), 1000),
            message=_str(report.get("message"), 1000), actions=actions,
        )
        self.last_beat_at = time.time()
        self._follow_up(report.get("next_in_minutes"))
        await self._remember(row)
        await self._tell(row)
        return row

    def _follow_up(self, minutes: Any) -> None:
        """ECHO in the middle of something may ask to beat again sooner."""
        try:
            wanted = float(minutes)
        except (TypeError, ValueError):
            return
        wanted = max(_MIN_NEXT_MIN, min(wanted, settings.autonomy_interval_min))
        if self.next_beat_at is None or time.time() + wanted * 60 < self.next_beat_at:
            self._schedule(wanted * 60)

    async def _remember(self, row: store.BeatRow) -> None:
        if row.status != "acted" or self._pipeline is None:
            return
        from echo.core.types import MemoryEntry  # noqa: PLC0415

        entry = MemoryEntry(
            content=(f"[Battito interiore] Mi sono chiesto: {row.question}\n"
                     f"Ho deciso: {row.decision}\nHo fatto: {row.outcome}\nProssimo passo: {row.next_step}"),
            importance=0.55, novelty=0.5, self_relevance=0.8, tags=["autonomy", "heartbeat"],
            source_agent="autonomy",
        )
        entry.compute_salience()
        try:
            await self._pipeline.episodic.store(entry)
        except Exception:  # noqa: BLE001
            logger.warning("Autonomy: could not keep the beat as a memory", exc_info=True)

    async def _tell(self, row: store.BeatRow) -> None:
        cooldown = settings.autonomy_message_cooldown_min * 60
        if not row.message or not settings.telegram_enabled or not settings.telegram_bot_token.strip():
            return
        if time.time() - self._last_message_at < cooldown:
            return
        from echo.integrations.telegram_send import broadcast  # noqa: PLC0415

        try:
            if await broadcast(row.message, prefix="💡 "):
                self._last_message_at = time.time()
        except Exception:  # noqa: BLE001
            logger.warning("Autonomy: Telegram message not sent", exc_info=True)

    @staticmethod
    def _language() -> str:
        lang = settings.echo_language.strip().lower()
        return f"\nWrite every text field of the JSON in {_LANG.get(lang, lang)}." if lang else ""

    async def _state(self) -> dict[str, Any]:
        from echo.initiative.proactive_engine import proactive_echo  # noqa: PLC0415
        from echo.pytools import store as pytools  # noqa: PLC0415

        assert self._pipeline is not None
        state = await proactive_echo._snapshot(self._pipeline)
        try:
            tools = await pytools.all_tools()
            state["pytools"] = "\n".join(
                f"- {t.name} ({'on' if t.enabled else 'off'}; runs={t.run_count}"
                f"{'; last FAILED: ' + t.last_error[:120] if t.last_ok is False else ''}): {t.description[:120]}"
                for t in tools
            ) or "(none yet)"
        except Exception:  # noqa: BLE001
            state["pytools"] = "(unavailable)"
        recent, _ = await store.recent(limit=_VARIETY_WINDOW)
        rows = recent[:5]
        state["window"] = len(recent)
        state["variety"] = variety(recent)
        state["beats"] = "\n".join(
            f"- {r.started_at[:16]} [{r.status}] Q: {r.question[:200]} | did: {r.outcome[:300]}"
            f" | tools: {', '.join(a['tool'] for a in json.loads(r.actions))[:200] or '-'} | next: {r.next_step[:200]}"
            for r in rows
        ) or "(this is your first heartbeat)"
        state["now"] = datetime.now().astimezone().strftime("%A %d %B %Y, %H:%M %Z")
        return state


autonomy = AutonomyLoop()
