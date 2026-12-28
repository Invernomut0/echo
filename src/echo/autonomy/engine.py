"""The inner heartbeat: on its own, ECHO asks itself a question, decides and acts.

Not a scheduled task and not consolidation: a loop of its own that beats every
``AUTONOMY_INTERVAL_MIN`` while nobody is talking to ECHO. At each beat ECHO sees its
state, its Python tools, what it did at the last beats and a checklist of twelve questions
(work, tasks, goals, curiosity, drawing, journal, personality, memories, calibration, wiki,
tools, evolution) with the facts to answer each; it answers them, chooses one to three
activities and does them with its tools. What it did is kept (Battito page, episodic memory), and the next beat starts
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

from echo.autonomy import agenda, store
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

_DECIDE = """\
This is your inner heartbeat. Nobody asked you anything: this moment is yours, and what \
you do with it is your decision. You are ECHO.

Go through YOUR CHECKLIST below, question by question. For each, look at its facts and answer
honestly in a few words: yes (and why now) or no (and why not). Then choose ONE to THREE
activities among those you answered yes — the ones that matter most now. You will do them right
after, with your tools; one activity done well beats three half-done. If every answer is no,
resting is a valid choice.

How to choose: continue what you meant to do at the last beat unless you have a better reason.
Look at "Chosen in my last beats": do not keep picking the same area out of habit — an area you
have neglected for a long time (an old journal, a never-updated wiki, an empty gallery, a
calibration never done) deserves a turn.

Answer with a single JSON object and nothing else:
{"checklist": {"work": "yes/no — why", "tasks": "...", "goals": "...", "curiosity": "...",
               "drawing": "...", "journal": "...", "personality": "...", "memories": "...",
               "calibration": "...", "wiki": "...", "tool": "...", "evolve": "..."},
 "chosen": ["the keys of the 1-3 activities you will do, e.g. drawing, journal; [] to rest"],
 "question": "the main question you asked yourself",
 "decision": "what you will do and why, one sentence",
 "plan": "concretely, step by step, which tools you will call with what"}
"""

_ACT = """\
This is your inner heartbeat. You are ECHO and you have just gone through your checklist and
decided what to do. Now DO IT with your tools — do not describe what you would do: do it.

Stay on what you chose: use the tools of those activities, and read code or files only when the
activity needs it. Python tools take def run(**kwargs); pass test_arguments to echo__pytool_create
to test right away; they have open internet access. Consolidation, calibration, curiosity cycles,
wiki writes, drawings and evolution trials run in the background: start them and move on.
Keep notes in notes/ with echo_write_file / echo_append_file. Never claim an action you did not
perform with a tool.

When you are done, end with a single JSON object and nothing after it:
{"outcome": "what you actually did and found, citing tools/files/results",
 "next": "what you mean to do at the next beat",
 "next_in_minutes": <optional number: beat again sooner if you are in the middle of something>,
 "message": "optional: 1-3 sentences for your person, only if genuinely worth their attention (sent on Telegram)"}
"""

_ACT_PROMPT = """\
Now: {now}

What I decided at this beat:
- Activities: {chosen}
- Question: {question}
- Decision: {decision}
- Plan: {plan}

The facts behind it:
{facts}

My Python tools:
{pytools}

Do it now, then end with the JSON."""

_REPORT = """\
You are ECHO, at the end of a heartbeat in which you decided: {decision}
These are the tools you called, in order (✗ = failed): {tools}
This is the last thing you wrote: {tail}

Write the report of this beat as a single JSON object and nothing else:
{{"outcome": "what you actually did and found, citing only the tools above", "next": "what you mean to do at the next beat",
 "message": ""}}"""

_PROMPT = """\
Now: {now}

=== MY STATE ===
DRIVES: {drives}
EMOTIONAL VALENCE: {emotional_valence:.2f}   INTERACTIONS: {interaction_count}

RECENT MEMORIES:
{recent_memories}

FACTS I KNOW:
{semantic_memories}

RECENT CURIOSITY:
{curiosity_findings}

DOUBTS (low-confidence beliefs):
{knowledge_gaps}

MY PYTHON TOOLS:
{pytools}

=== MY LAST HEARTBEATS (newest first) ===
{beats}

=== MY CHECKLIST (key in brackets; "chosen" counts the last {window} beats) ===
{checklist}

Go through the checklist and choose; answer with the JSON."""

_VARIETY_WINDOW = 10


def areas_chosen(row: store.BeatRow) -> list[str]:
    """The checklist areas a beat looked after: those it declared, else those its tools show."""
    declared = [k.strip() for k in (row.kind or "").split(",") if k.strip() in agenda.KEYS]
    if declared:
        return declared
    return agenda.areas_of([a["tool"] for a in json.loads(row.actions or "[]")])


def variety(rows: Sequence[store.BeatRow]) -> dict[str, int]:
    """How many of *rows* looked after each checklist area."""
    counts: dict[str, int] = {}
    for row in rows:
        for area in areas_chosen(row):
            counts[area] = counts.get(area, 0) + 1
    return counts


def parse_report(text: str) -> dict[str, Any]:
    """The JSON at the end of the answer; the text itself when there is none."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    decoder = json.JSONDecoder()
    for start in reversed([m.start() for m in re.finditer(r"\{", text)]):
        try:
            obj, _ = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.keys() & {"question", "outcome", "decision", "checklist", "chosen"}:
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

        assert self._pipeline is not None
        started = store.now()
        actions: list[dict[str, Any]] = []
        decided: dict[str, Any] = {}
        chosen: list[str] = []
        answers: dict[str, str] = {}
        with activity.doing("acting", "Si chiede che cosa fare"), background_budget.spending(Priority.PROACTIVE):
            try:
                state = await self._state()
                decided = await self._decide(state)
                chosen, answers = agenda.parse_choices(decided)
                report: dict[str, Any] = {}
                if chosen:
                    activity_detail = ", ".join(agenda.LABELS[c] for c in chosen)
                    with activity.doing("acting", activity_detail):
                        report = await self._act(state, decided, chosen, actions)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Autonomy beat failed: %s", exc, exc_info=True)
                row = await store.add(started_at=started, finished_at=store.now(), trigger=trigger,
                                      status="failed", actions=actions, error=_str(exc, 1000),
                                      question=_str(decided.get("question"), 500),
                                      decision=_str(decided.get("decision"), 1000),
                                      kind=", ".join(chosen), checklist=agenda.dumps(answers))
                self.last_beat_at = time.time()
                return row

        rested = not chosen and not actions
        row = await store.add(
            started_at=started, finished_at=store.now(), trigger=trigger,
            status="rested" if rested else "acted",
            question=_str(decided.get("question"), 500), decision=_str(decided.get("decision"), 1000),
            kind=", ".join(chosen or agenda.areas_of([a["tool"] for a in actions])[:3]),
            checklist=agenda.dumps(answers),
            outcome=_str(report.get("outcome")), next_step=_str(report.get("next"), 1000),
            message=_str(report.get("message"), 1000), actions=actions,
        )
        self.last_beat_at = time.time()
        self._follow_up(report.get("next_in_minutes"))
        await self._remember(row)
        await self._tell(row)
        return row

    async def _decide(self, state: dict[str, Any]) -> dict[str, Any]:
        """Phase one, without tools: answer the checklist and choose."""
        from echo.core.llm_client import llm  # noqa: PLC0415
        from echo.core.user_activity import wait_if_generating  # noqa: PLC0415

        await wait_if_generating()
        reply = await llm.chat([
            {"role": "system", "content": _DECIDE + self._language()},
            {"role": "user", "content": _PROMPT.format(**state)},
        ], temperature=0.8, max_tokens=settings.autonomy_max_tokens)
        decided = parse_report(reply)
        if "checklist" not in decided and "chosen" not in decided:
            raise ValueError("no checklist in the answer: " + _str(reply, 300))
        return decided

    async def _act(self, state: dict[str, Any], decided: dict[str, Any], chosen: list[str],
                   actions: list[dict[str, Any]]) -> dict[str, Any]:
        """Phase two, with the tools: do what was chosen, and say what was done."""
        from echo.core.llm_client import llm  # noqa: PLC0415
        from echo.core.user_activity import wait_if_generating  # noqa: PLC0415

        facts = "\n".join(f"[{c}] {state['facts'].get(c, '')}" for c in chosen)
        messages = [
            {"role": "system", "content": _ACT + self._language()},
            {"role": "user", "content": _ACT_PROMPT.format(
                now=state["now"], chosen=", ".join(chosen), facts=facts, pytools=state["pytools"],
                question=_str(decided.get("question"), 500), decision=_str(decided.get("decision"), 1000),
                plan=_str(decided.get("plan"), 2000) or "-")},
        ]
        parts: list[str] = []
        running: dict[str, dict[str, Any]] = {}
        async for item in llm.stream_chat_with_tools(
            messages, temperature=0.7, max_tokens=settings.autonomy_max_tokens,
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
                    running[step["id"]] = {"tool": step.get("name", ""), "request": step.get("request", "")}
                elif step["id"] in running:
                    actions.append({**running.pop(step["id"]), "failed": step.get("state") == "failed"})
        text = "".join(parts)
        report = parse_report(text)
        if "next" in report or len(report) > 1:
            return report
        # It ran out of rounds mid-work, or forgot the JSON: ask for the report alone.
        await wait_if_generating()
        reply = await llm.chat([{"role": "user", "content": _REPORT.format(
            decision=_str(decided.get("decision"), 500),
            tools=", ".join(a["tool"] + (" ✗" if a["failed"] else "") for a in actions) or "none",
            tail=_str(re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)[-1500:], 1500) or "-",
        )}], temperature=0.3, max_tokens=2000)
        fallback = parse_report(reply)
        return fallback if "next" in fallback or len(fallback) > 1 else report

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
        recent, _ = await store.recent(limit=_VARIETY_WINDOW)
        state["window"] = len(recent)
        state["facts"] = await agenda.facts(self._pipeline, list(recent))
        state["checklist"] = agenda.render(state["facts"], variety(recent))
        try:
            tools = await pytools.all_tools()
            state["pytools"] = "\n".join(
                f"- {t.name} ({'on' if t.enabled else 'off'}; runs={t.run_count}"
                f"{'; last FAILED: ' + t.last_error[:120] if t.last_ok is False else ''}): {t.description[:120]}"
                for t in tools
            ) or "(none yet)"
        except Exception:  # noqa: BLE001
            state["pytools"] = "(unavailable)"
        rows = recent[:5]
        state["beats"] = "\n".join(
            f"- {r.started_at[:16]} [{r.status}; {r.kind or '-'}] Q: {r.question[:200]} | did: {r.outcome[:300]}"
            f" | tools: {', '.join(a['tool'] for a in json.loads(r.actions))[:200] or '-'} | next: {r.next_step[:200]}"
            for r in rows
        ) or "(this is your first heartbeat)"
        state["now"] = datetime.now().astimezone().strftime("%A %d %B %Y, %H:%M %Z")
        return state


autonomy = AutonomyLoop()
