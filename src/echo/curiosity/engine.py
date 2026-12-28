"""CuriosityEngine — ECHO's autonomous idle-time knowledge acquisition.

Workflow (one curiosity cycle)
-------------------------------
1. Fetch the most recent episodic memories.
2. Check idle guard: skip if a user interaction happened recently.
3. Ask the LLM to distil 1-3 focused search queries from those memories.
4. Search arXiv (academic papers), Hacker News (tech/science news),
   Wikipedia (encyclopaedic context), DuckDuckGo Instant Answers AND,
   when connected, Brave Search (via MCP) for every topic.
5. Optionally fetch the full content of interesting URLs via the MCP
   ``fetch`` server to enrich results that have a usable URL.
6. Deduplicate against existing semantic knowledge (word-overlap heuristic).
7. Store novel findings as semantic memories with tags
   ["curiosity", "source:<provider>", <topic>].

MCP servers used (optional — degrade gracefully when not connected)
-------------------------------------------------------------------
- ``brave_search``  : Brave Search API — broad web search.
- ``fetch``         : URL content retrieval — deeper reading of found links.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from echo.core import activity
from echo.core.config import settings
from echo.core.llm_client import llm
from echo.core import runtime_state
from echo.core.types import MemoryEntry
from echo.curiosity.mcp_search import brave_web_search, mcp_fetch_results
from echo.curiosity.web_search import (
    SearchResult,
    arxiv_search,
    duckduckgo_search,
    hn_search,
    wikipedia_search,
)
from echo.memory.episodic import EpisodicMemoryStore
from echo.memory.semantic import SemanticMemoryStore
from echo.memory.goals import goal_store, MAX_ACTIVE_GOALS, MAX_GOAL_ITERATIONS

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level dedup cache
# Store recently-searched topics to avoid hammering the same query every cycle.
# Cleared automatically after CLEAR_AFTER_CYCLES light heartbeats.
# ---------------------------------------------------------------------------
_recently_searched: dict[str, float] = {}  # topic → monotonic timestamp when last searched
_RECENTLY_SEARCHED_TTL: float = 3600.0     # 1 hour — topics won't be re-searched within this window
_cycle_counter: int = 0                    # incremented each cycle — used for ZPD scheduling
_last_completed_memory_id: str | None = None   # newest memory at last completed cycle — skip if unchanged

# ---------------------------------------------------------------------------
# Activity log — persists the last _MAX_LOG cycle records in memory
# ---------------------------------------------------------------------------
_activity_log: list[dict[str, Any]] = []
_MAX_LOG: int = 200
_is_running: bool = False
_GOAL_CYCLE_COOLDOWN: float = 3600.0  # 1 hour between goal cycles
# Goals pursued per cycle. At 1, five active goals each advanced once every
# ~5 hours and never finished; 2 keeps the token cost bounded while letting
# goals actually converge.
_MAX_PURSUITS_PER_CYCLE: int = 2
# Without a completed search for this long, ECHO searches anyway: the background budget
# and the wait for a new message are there to keep it quiet, not to keep it silent forever.
_STARVATION_S: float = 2 * 3600.0
_KEPT_ACTIVITY: int = 60  # cycles kept across restarts
_REQUESTS_KEY = "curiosity_requests"
_FIRST_SEARCH_KEY = "goal_first_search"
_MAX_CURIOUS_GOALS: int = 2

# Global minimum interval between any two curiosity cycles.
import time as _time_init
_last_cycle_started_at: float = _time_init.monotonic()  # prevent cycle at startup
_MIN_CYCLE_INTERVAL: float = 900.0  # 15 minutes minimum between cycles

# Semaphore: limit concurrent LLM calls from curiosity/goal engine to 1
_llm_semaphore: asyncio.Semaphore = asyncio.Semaphore(1)

# ---------------------------------------------------------------------------
# Prompt for topic extraction
# ---------------------------------------------------------------------------
_TOPIC_PROMPT = """\
You are reviewing recent memories of an AI assistant named ECHO. \
Your task is to identify 1-3 distinct topics that ECHO should research further \
to enrich its knowledge.

Each topic must be a short, precise search query (2-6 words) suitable for an \
academic search engine or tech news feed.

Recent memories (newest first):
{memories_text}

Return ONLY a JSON array of strings. Example:
["large language model alignment", "neuroplasticity and memory consolidation", "climate tipping points"]"""

# How many chars of each memory to show the LLM
_MEMORY_SNIPPET_CHARS = 250

# ZPD cycle: every N cycles use zpd_topics() instead of normal topics
_ZPD_EVERY_N_CYCLES: int = 4

# Max chars of a result snippet to persist in semantic memory
_STORE_SNIPPET_CHARS = 600


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SOURCE_LABELS: dict[str, str] = {
    "arxiv": "arXiv paper",
    "hn": "HN article",
    "wikipedia": "Wikipedia",
    "duckduckgo": "DuckDuckGo",
    "brave": "Brave Web Search",
    "fetch": "Fetched web page",
}


def _format_finding(result: SearchResult, topic: str) -> str:
    """Convert a SearchResult into a storable semantic-memory string."""
    label = _SOURCE_LABELS.get(result.source, result.source)
    lines = [
        f"[Curiosity · {label}] Topic: {topic}",
        f"Title: {result.title}",
    ]
    if result.snippet:
        lines.append(f"Summary: {result.snippet[:_STORE_SNIPPET_CHARS]}")
    if result.url:
        lines.append(f"Source: {result.url}")
    if result.source == "arxiv" and result.extra.get("published"):
        lines.append(f"Published: {result.extra['published']}")
    if result.source == "brave" and result.extra.get("age"):
        lines.append(f"Age: {result.extra['age']}")
    return "\n".join(lines)


_DUPLICATE_JACCARD: float = 0.45
"""Overlap above which two curiosity findings are considered the same fact."""

_NOVELTY_CANDIDATES: int = 12
"""How many neighbours to compare against when checking novelty."""

_SOURCE_URL_RE = re.compile(r"^Source:\s*(\S+)", re.MULTILINE)

_DEDUP_PREFIX_RE = re.compile(r"^\[[^\]]*\]\s*")

_DEDUP_NOISE_RE = re.compile(
    r"^(?:Source|Published|Age):.*$|^(?:Title|Summary):", re.MULTILINE
)

_DEDUP_TOKEN_RE = re.compile(r"[a-z0-9]{4,}")


def _dedup_tokens(text: str) -> set[str]:
    """Return the significant words of a stored finding.

    Three kinds of noise are removed first, because every finding produced by
    :func:`_format_result` contains them and they otherwise make unrelated
    findings look alike: the ``[Curiosity: …]`` prefix, the ``Title:``/
    ``Summary:`` field labels, and the whole ``Source:`` line (URLs are
    compared separately and exactly). Tokens shorter than four characters are
    dropped so filler words carry no weight.
    """
    body = _DEDUP_PREFIX_RE.sub("", text.strip())
    body = _DEDUP_NOISE_RE.sub("", body)
    return set(_DEDUP_TOKEN_RE.findall(body.lower()))


def _source_url(text: str) -> str | None:
    """Return the ``Source:`` URL of a stored finding, if it has one."""
    match = _SOURCE_URL_RE.search(text)
    return match.group(1).rstrip("/") if match else None


def _is_duplicate_text(new_content: str, existing: list[MemoryEntry]) -> bool:
    """Return True when *new_content* restates something already stored.

    Compares the whole finding, not a ten-word window: the previous version
    looked only at words 2–12, so two findings that differed in their opening
    words but repeated the same fact were both stored, while two unrelated
    findings that happened to share a boilerplate opening were treated as
    duplicates. An identical source URL is decisive on its own.
    """
    new_tokens = _dedup_tokens(new_content)
    if not new_tokens:
        return False

    new_url = _source_url(new_content)
    for mem in existing:
        if new_url and _source_url(mem.content) == new_url:
            return True
        stored = _dedup_tokens(mem.content)
        if not stored:
            continue
        union = len(new_tokens | stored)
        if union and len(new_tokens & stored) / union >= _DUPLICATE_JACCARD:
            return True
    return False


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

def _close_truncated_json(text: str) -> dict | None:
    """Close a JSON object cut short, dropping the value it was in the middle of."""
    stack: list[str] = []
    in_string = escaped = False
    safe = -1  # end of the last complete value inside a container
    safe_stack: list[str] = []
    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not stack:
                break
            stack.pop()
            safe, safe_stack = i, list(stack)
            if not stack:
                break
        elif ch == "," and (len(stack) == 1 or stack[-1] == "]"):
            # Between items of a list or root keys: a half-written nested object is dropped.
            safe, safe_stack = i - 1, list(stack)
    if safe < 0:
        return None
    candidate = text[: safe + 1].rstrip().rstrip(",") + "".join(reversed(safe_stack))
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


async def request_topic(topic: str, why: str = "") -> int:
    """Queue *topic* for the next curiosity cycle, which searches it even without new messages.

    Returns how many topics are waiting.
    """
    topic = " ".join(topic.split())[:200]
    queued: list[dict[str, str]] = await runtime_state.load(_REQUESTS_KEY, [])
    if topic and all(q["topic"].lower() != topic.lower() for q in queued):
        queued.append({"topic": topic, "why": why[:300], "at": datetime.now(timezone.utc).isoformat()})
        await runtime_state.save(_REQUESTS_KEY, queued[-10:])
    return len(queued[-10:])


async def requested_topics() -> list[dict[str, str]]:
    return list(await runtime_state.load(_REQUESTS_KEY, []))


async def _drop_requests(done: list[str]) -> None:
    queued: list[dict[str, str]] = await runtime_state.load(_REQUESTS_KEY, [])
    await runtime_state.save(_REQUESTS_KEY, [q for q in queued if q["topic"] not in done])


async def restore_activity() -> None:
    """Bring back the cycles of before the last restart, for the page and the counters."""
    if _activity_log:
        return
    saved = await runtime_state.load("curiosity_activity", [])
    _activity_log.extend(r for r in saved if r.get("status") != "running")


async def _persist_activity() -> None:
    await runtime_state.save("curiosity_activity", _activity_log[-_KEPT_ACTIVITY:])


async def _profile_topics(n: int) -> list[str]:
    """Topics of ECHO's interest profile not searched in the last hour, best first."""
    import time as _t  # noqa: PLC0415

    from echo.curiosity.interest_profile import interest_profile  # noqa: PLC0415

    fresh = [
        p["topic"] for p in await interest_profile.primary_interests(n=10)
        if _t.monotonic() - _recently_searched.get(p["topic"], -1e9) >= _RECENTLY_SEARCHED_TTL
    ]
    return fresh[:n]


class CuriosityEngine:
    """Autonomous idle-time knowledge acquisition for ECHO."""

    def __init__(self) -> None:
        self._episodic = EpisodicMemoryStore()
        self._semantic = SemanticMemoryStore()

    # ------------------------------------------------------------------
    # Topic extraction
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_topic_array(raw: str) -> list[str]:
        """Extract a JSON array from LLM output (strips markdown fences)."""
        text = raw.strip()
        if not text:
            return []
        # Strip markdown code fences
        if text.startswith("```"):
            lines = text.splitlines()
            end = next((i for i, l in enumerate(lines[1:], 1) if l.strip() == "```"), None)
            text = "\n".join(lines[1:end] if end else lines[1:]).strip()
        # Find JSON array bounds
        start = text.find("[")
        end = text.rfind("]")
        if start == -1 or end == -1:
            return []
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return []
        if not isinstance(data, list):
            return []
        return [str(t).strip() for t in data if t and str(t).strip()]

    async def _extract_topics(self, memories: list[MemoryEntry]) -> list[str]:
        memories_text = "\n".join(
            f"- {m.content[:_MEMORY_SNIPPET_CHARS]}" for m in memories[:12]
        )
        try:
            from echo.core.user_activity import wait_if_generating as _wait_gen  # noqa: PLC0415
            await _wait_gen()
            async with _llm_semaphore:
                raw = await llm.chat(
                    messages=[
                        {
                            "role": "user",
                            "content": _TOPIC_PROMPT.format(memories_text=memories_text),
                        }
                    ],
                    temperature=0.35,
                    max_tokens=settings.llm_max_tokens_topic_extraction,
                )
            memory_topics = self._parse_topic_array(raw)
            if not memory_topics:
                logger.warning(
                    "Topic extraction returned no topics (raw len=%d, preview=%.100r)",
                    len(raw), raw,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Topic extraction LLM call failed (%s)", exc)
            memory_topics = []

        # Blend with user interest profile (50/50 when profile has data)
        interest_seeds: list[str] = []
        try:
            from echo.curiosity.interest_profile import interest_profile  # noqa: PLC0415
            primaries = await interest_profile.primary_interests(n=3)
            interest_seeds = [p["topic"] for p in primaries]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Interest profile unavailable: %s", exc)

        combined = memory_topics + [s for s in interest_seeds if s not in memory_topics]
        topics = [str(t).strip() for t in combined[:settings.curiosity_max_topics] if t]

        if topics:
            return topics

        # Fallback: extract meaningful words from memories, skipping conversational prefixes
        for mem in memories[:5]:
            words = [
                w for w in mem.content.split()
                if w.lower() not in {"user:", "echo:", "ciao", "hello", "hi", "-", ""}
                and len(w) > 3
            ]
            if len(words) >= 3:
                return [" ".join(words[:5])]
        return []

    # ------------------------------------------------------------------
    # Novelty check
    # ------------------------------------------------------------------

    async def _is_novel(self, content: str) -> bool:
        """Return True when *content* is not already in semantic memory."""
        similar = await self._semantic.retrieve_similar(content, n_results=_NOVELTY_CANDIDATES)
        return not _is_duplicate_text(content, similar)

    # ------------------------------------------------------------------
    # Goal management cycle
    # ------------------------------------------------------------------

    _GOAL_REFLECT_PROMPT = """\
You are the autonomous reasoning core of ECHO, an AI assistant. You decide what ECHO wants \
to understand next, on its own initiative.

## ECHO's values
{charter}

## Internal state
{meta_state}

## What has been insisting lately
{impulses}

## Recent conversations (newest first)
{conversations}

## Active goals ({active_count}/{max_goals})
{active_goals}

## Goals closed recently (do not propose them again)
{closed_goals}

Your task:
1. Propose a NEW goal if there is room ({room} free, at most one now): something specific ECHO would be \
better for knowing. Each needs 2-3 factual questions whose answers can be found in published \
sources; the goal is reached when every question has an answer quoted from a source.
2. For active goals, plan the next search. Target the questions still open. Change words and \
angle if a search already failed.
3. Abandon a goal only if it no longer makes sense, and say why.

You cannot declare a goal achieved: its questions decide.

Respond ONLY with valid JSON:
{{
  "abandon": [{{"goal_id": "<id>", "why": "..."}}],
  "new_goals": [
    {{"title": "...", "description": "why ECHO wants this", "priority": 0.7, "questions": ["...", "..."],
      "search_query": "first search, 2-5 keywords in English"}}
  ],
  "next_actions": [
    {{"goal_id": "<id>", "action": "...", "search_query": "2-5 keywords, in English",
      "note_path": "optional, notes/<name>.md", "note_content": "optional, full text of the note"}}
  ]
}}
Write titles, descriptions and questions in language: {language}."""

    _GOAL_PURSUE_PROMPT = """\
ECHO is working on this goal: {goal_title}
{goal_description}

Questions still open:
{questions}

Search results for "{search_query}":
{search_results}

Answer only the questions these results really answer. For each, copy word for word the \
passage that supports the answer: it is checked against the text, and a passage that is not \
there discards the answer. Finding nothing is a normal outcome.

Respond ONLY with valid JSON:
{{
  "summary": "what is relevant to the goal, 1-3 sentences",
  "answers": [{{"question": 1, "answer": "...", "quote": "exact passage", "source": "url"}}]
}}
Write summary and answers in language: {language}. Never translate the quote."""

    async def _close_goal(self, goal: dict[str, Any], status: str, outcome: str) -> None:
        """Close a goal and keep what was learned on the way as one memory."""
        closed = await goal_store.close_goal(goal["id"], status, outcome)
        if closed is None:
            return
        logger.info("[Goals] %s: %s (%s)", status, goal["title"], outcome)
        if status == "achieved" or not closed["results"]:
            return  # an achieved goal is stored, with its report, by the goal store
        text = (
            f"[Obiettivo non raggiunto: {goal['title']}]\n{goal['description']}\n"
            f"Esito: {outcome}\n\nTrovato lungo la strada:\n"
            + "\n".join(f"• {r[:300]}" for r in closed["results"][:10])
        )
        if await self._is_novel(text):
            await self._semantic.store(
                content=text[:2000], tags=["goals", "consolidated", f"goal:{goal['id'][:8]}"],
                salience=0.5 + 0.17 * goal["priority"],
            )

    async def run_goal_cycle(self, limit: int = 20) -> None:
        """Public entry point for a goal review/pursuit pass (cron task goal_reflect)."""
        await self._run_goal_cycle(await self._episodic.get_all(limit=limit))

    @staticmethod
    async def _describe_state() -> tuple[str, str]:
        """Drives and mood, and what has pushed them lately."""
        from echo.core.pipeline import pipeline  # noqa: PLC0415
        from echo.evolution import store  # noqa: PLC0415

        meta = pipeline.meta_state
        d = meta.drives
        state = (
            f"curiosity {d.curiosity:.2f}, coherence {d.coherence:.2f}, stability {d.stability:.2f}, "
            f"competence {d.competence:.2f}, compression {d.compression:.2f} (0.5 is neutral)\n"
            f"mood {meta.emotional_valence:+.2f} (-1…1), arousal {meta.arousal:.2f} (0…1)"
        )
        impulses = [
            s.detail for s in await store.signals(timedelta(days=3))
            if s.kind in ("drive", "stagnation")
        ]
        return state, "\n".join(f"- {i}" for i in impulses[:5]) or "(nothing in particular)"

    @staticmethod
    def _describe_goal(goal: dict[str, Any]) -> str:
        lines = [f"[{goal['id'][:8]}] {goal['title']}: {goal['description'][:160]}"]
        answered = goal["metric"].get("answers", {})
        lines += [
            f"    question {n}: {q} — {'answered' if str(n) in answered else 'OPEN'}"
            for n, q in enumerate(goal["metric"].get("questions", []), 1)
        ]
        lines += [
            f"    tried: {a['description'][:110]} → {(a['result'] or '')[:110]}"
            for a in goal["actions"][-4:]
        ]
        lines.append(f"    ({len(goal['actions'])}/{MAX_GOAL_ITERATIONS} attempts used)")
        return "\n".join(lines)

    async def _review_goals(self) -> list[dict[str, Any]]:
        """Close what is over. Returns the active goals this module pursues."""
        from echo.memory.goal_metrics import measure  # noqa: PLC0415

        for goal in await goal_store.list_active():
            found = await measure(goal)
            if found.met:
                await self._close_goal(goal, "achieved", found.note)
            elif "evolution" not in goal["tags"] and len(goal["actions"]) >= MAX_GOAL_ITERATIONS:
                await self._close_goal(goal, "abandoned", f"Tentativi esauriti: {found.note}")
        return [g for g in await goal_store.list_active() if "evolution" not in g["tags"]]

    async def _plan_goals(
        self, mine: list[dict[str, Any]], recent_memories: list[Any]
    ) -> dict[str, Any] | None:
        from echo.core.user_activity import wait_if_generating  # noqa: PLC0415
        from echo.evolution.charter import charter  # noqa: PLC0415

        active = await goal_store.count_active()
        state, impulses = await self._describe_state()
        history = await goal_store.list_history(12)
        prompt = self._GOAL_REFLECT_PROMPT.format(
            charter="\n".join(f"- {v['name']}: {v['text']}" for v in charter.values),
            meta_state=state,
            impulses=impulses,
            conversations="\n".join(f"- {m.content[:200]}" for m in recent_memories[:10])
            or "(none yet)",
            active_count=active,
            max_goals=MAX_ACTIVE_GOALS,
            room=min(MAX_ACTIVE_GOALS - active, _MAX_CURIOUS_GOALS - len(mine)),
            active_goals="\n".join(self._describe_goal(g) for g in mine) or "(none)",
            closed_goals="\n".join(f"- {g['title']} ({g['status']})" for g in history) or "(none)",
            language=settings.echo_language,
        )
        await wait_if_generating()
        async with _llm_semaphore:
            raw = await llm.chat(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.5, max_tokens=settings.llm_max_tokens_goal_reflect,
            )
        try:
            return self._extract_json(raw)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("[Goals] unreadable plan (%s): %.300s", exc, raw)
            return None

    async def _run_goal_cycle(self, recent_memories: list[Any]) -> None:
        """Choose goals, look for the answers to their questions, close those that are over.

        Goals about ECHO's own defects are pursued by :mod:`echo.evolution`, not here.
        """
        from echo.core.user_activity import is_active  # noqa: PLC0415
        from echo.memory.goal_metrics import knowledge  # noqa: PLC0415

        if is_active():
            logger.debug("[Goals] Skipped — user recently active")
            return
        try:
            mine = await self._review_goals()
            plan = await self._plan_goals(mine, recent_memories)
            if plan is None:
                return

            def find(goal_id: object) -> dict[str, Any] | None:
                start = str(goal_id or "").strip("[] ")
                return next((g for g in mine if len(start) >= 6 and g["id"].startswith(start)), None)

            for item in plan.get("abandon") or []:
                if goal := find(item.get("goal_id")):
                    await self._close_goal(goal, "abandoned", str(item.get("why") or "")[:300])
                    mine.remove(goal)

            # Goals ECHO set itself in conversation come with their first search.
            first_search: dict[str, str] = {
                goal_id: query for goal_id, query in (await runtime_state.load(_FIRST_SEARCH_KEY, {})).items()
                if any(g["id"] == goal_id for g in mine)
            }
            await runtime_state.save(_FIRST_SEARCH_KEY, {})
            planned_before = dict(first_search)
            for item in plan.get("new_goals") or []:
                # One at a time, and never all the places: ECHO's defects need some too.
                if len(first_search) > len(planned_before) or len(mine) >= _MAX_CURIOUS_GOALS:
                    break
                questions = [str(q).strip() for q in item.get("questions") or [] if str(q).strip()]
                title = str(item.get("title") or "").strip()
                if not title or len(questions) < 2:
                    continue  # nothing to tell success from failure
                try:
                    created = await goal_store.create(
                        title=title[:200], description=str(item.get("description") or "")[:500],
                        priority=float(item.get("priority") or 0.5), tags=["curiosity"],
                        metric=knowledge(questions),
                    )
                except (TypeError, ValueError):
                    break  # no room left
                mine.append(created)
                first_search[created["id"]] = str(item.get("search_query") or questions[0])
                logger.info("[Goals] New goal: %s", created["title"])

            planned = {
                goal["id"]: item for item in plan.get("next_actions") or []
                if (goal := find(item.get("goal_id")))
            }
            pursued = 0
            for goal in sorted(mine, key=lambda g: g["priority"], reverse=True):
                if pursued >= _MAX_PURSUITS_PER_CYCLE or is_active():
                    break
                query = first_search.get(goal["id"])
                item = planned.get(goal["id"]) or (query and {"search_query": query})
                if item:
                    await self._pursue(goal, item)
                    pursued += 1
        except Exception as exc:  # noqa: BLE001
            logger.error("[Goals] Goal cycle failed: %s", exc, exc_info=True)

    async def _pursue(self, goal: dict[str, Any], item: dict[str, Any]) -> None:
        """One attempt at *goal*: write a note, or search and answer its open questions."""
        path, content = item.get("note_path"), item.get("note_content")
        if path and content:
            from echo.mcp import mcp_manager  # noqa: PLC0415

            written = str(await mcp_manager.call_tool(
                "echo-workspace__echo_write_file", {"path": path, "content": content}
            ))
            await goal_store.add_action(
                goal["id"], description=f"Nota {path}", result=written[:400],
                status="done" if written.startswith("OK") else "failed",
            )
            return

        query = str(item.get("search_query") or item.get("action") or "").strip()[:200]
        if not query:
            return
        action = await goal_store.add_action(
            goal["id"], description=f"Ricerca: {query}", result="In corso…", status="pending"
        )
        assert action is not None
        try:
            status, result = await self._search_for(goal, query)
        except Exception as exc:  # noqa: BLE001 — an attempt that breaks is still an attempt
            logger.warning("[Goals] attempt failed", exc_info=True)
            status, result = "failed", f"{type(exc).__name__}: {exc}"[:300]
        await goal_store.update_action(action["id"], status, result)

    @staticmethod
    async def _sources(query: str) -> dict[str, str]:
        """Text found for *query*, by URL."""
        found: list[SearchResult] = []
        for batch in await asyncio.gather(
            arxiv_search(query, max_results=3),
            wikipedia_search(query, max_results=2),
            hn_search(query, max_results=2),
            brave_web_search(query, max_results=3),
            return_exceptions=True,
        ):
            if isinstance(batch, BaseException):
                logger.info("[Goals] a source failed: %s", batch)
            else:
                found += batch
        urls = [r.url for r in reversed(found) if r.url]
        found += await mcp_fetch_results(urls, query, max_per_url=4000)
        texts: dict[str, str] = {}
        for r in found[:14]:
            key = r.url or r.title
            texts[key] = f"{texts.get(key, '')}\n{r.title}. {r.snippet[:3000]}".strip()
        return texts

    async def _search_for(self, goal: dict[str, Any], query: str) -> tuple[str, str]:
        """Search *query* and answer the open questions of *goal*. Returns (status, result)."""
        from echo.core.user_activity import wait_if_generating  # noqa: PLC0415
        from echo.memory.goal_metrics import quote_is_real  # noqa: PLC0415

        texts = await self._sources(query)
        if not texts:
            return "failed", "Nessun risultato"
        questions = goal["metric"].get("questions", [])
        answers = dict(goal["metric"].get("answers", {}))
        still_open = [f"{n}. {q}" for n, q in enumerate(questions, 1) if str(n) not in answers]
        prompt = self._GOAL_PURSUE_PROMPT.format(
            goal_title=goal["title"],
            goal_description=goal["description"],
            questions="\n".join(still_open) or "(none: summarise what helps the goal)",
            search_query=query,
            search_results="\n\n".join(f"SOURCE {url}\n{text}" for url, text in texts.items()),
            language=settings.echo_language,
        )
        reply: dict[str, Any] = {}
        # Reasoning models spend part of the limit thinking: a cut answer is tried again
        # with twice the room before it counts as a failure.
        for room in (settings.llm_max_tokens_goal_pursue, settings.llm_max_tokens_goal_pursue * 2):
            await wait_if_generating()
            async with _llm_semaphore:
                raw = await llm.chat(
                    messages=[{"role": "user", "content": prompt}], temperature=0.2, max_tokens=room,
                )
            try:
                reply = self._extract_json(raw)
            except ValueError as exc:
                logger.info("[Goals] answer unreadable with %d tokens (%s), retrying", room, exc)
                continue
            if reply.get("answers") is not None or reply.get("summary"):
                break
        else:
            return "failed", "Il modello non ha dato una risposta leggibile, nemmeno con più spazio"

        verified = 0
        for answer in reply.get("answers") or []:
            number, quote = str(answer.get("question")), str(answer.get("quote") or "")
            source = next((url for url, text in texts.items() if quote_is_real(quote, text)), None)
            if source is None or number in answers or number not in map(str, range(1, len(questions) + 1)):
                continue
            answers[number] = {
                "answer": str(answer.get("answer"))[:500], "quote": quote[:500], "source": source,
            }
            verified += 1
            await self._semantic.store(
                content=f"{questions[int(number) - 1]}\n{answers[number]['answer']}\nSource: {source}",
                tags=["goals", "verified_answer", f"goal:{goal['id'][:8]}"], salience=0.7,
            )
        summary = str(reply.get("summary") or "")[:400]
        if not questions:
            return "done", summary
        if verified:
            goal["metric"] = {**goal["metric"], "answers": answers}
            await goal_store.set_metric(goal["id"], goal["metric"])
        return "done" if verified else "failed", f"{summary} (risposte con fonte verificata: {verified})"

    @staticmethod
    def _extract_json(raw: str) -> dict:
        """The JSON object in a model's answer, fences and reasoning around it removed.

        An answer cut off by the token limit is closed where it stops, without the item it
        was writing: what was complete is kept. Raises ValueError when nothing is usable.
        """
        text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        text = re.sub(r"^```\w*\s*|\s*```$", "", text)
        start = text.find("{")
        if start == -1:
            raise ValueError("no JSON object in the answer")
        text = text[start:]
        end = text.rfind("}")
        if end != -1:
            try:
                return json.loads(text[: end + 1])
            except json.JSONDecodeError:
                pass
        repaired = _close_truncated_json(text)
        if repaired is None:
            raise ValueError("unreadable JSON in the answer")
        return repaired

    # ------------------------------------------------------------------
    # Main cycle
    # ------------------------------------------------------------------

    @activity.marks("researching", "Esplora ciò che lo incuriosisce")
    async def run_cycle(self, *, force: bool = False) -> int:
        """Run one curiosity cycle; return the number of new memories stored.

        Its calls are charged to curiosity's own share of the background budget.

        Args:
            force: bypass idle/activity guards (for manual UI triggers).
        """
        from echo.core.background_budget import Priority, background_budget  # noqa: PLC0415

        with background_budget.spending(Priority.CURIOSITY):
            return await self._run_cycle(force=force)

    async def _run_cycle(self, *, force: bool = False) -> int:
        global _cycle_counter, _recently_searched, _is_running, _last_cycle_started_at, _last_completed_memory_id  # noqa: PLW0603

        # ── Activity record ──────────────────────────────────────────────────
        started_at = datetime.now(timezone.utc)
        record: dict[str, Any] = {
            "id": str(int(started_at.timestamp() * 1000)),
            "started_at": started_at.isoformat(),
            "finished_at": None,
            "status": "running",
            "skip_reason": None,
            "idle_seconds": None,
            "topics_proposed": [],
            "topics_searched": [],
            "results_by_source": {},
            "total_found": 0,
            "total_stored": 0,
            "total_deduped": 0,
            "findings": [],
        }
        _activity_log.append(record)
        if len(_activity_log) > _MAX_LOG:
            _activity_log.pop(0)

        def _done(status: str, reason: str | None = None, stored: int = 0) -> int:
            record["status"] = status
            record["skip_reason"] = reason
            record["finished_at"] = datetime.now(timezone.utc).isoformat()
            return stored

        # Guard: skip if a previous cycle is still running
        if _is_running:
            logger.debug("Curiosity skipped — previous cycle still running")
            record["status"] = "skipped"
            record["skip_reason"] = "previous_cycle_running"
            record["finished_at"] = datetime.now(timezone.utc).isoformat()
            return 0

        # Guard: enforce minimum interval between cycles (bypassed by force=True)
        import time as _time  # noqa: PLC0415
        _elapsed_since_last = _time.monotonic() - _last_cycle_started_at
        if not force and _elapsed_since_last < _MIN_CYCLE_INTERVAL:
            logger.debug(
                "Curiosity skipped — too soon (%.0fs < %.0fs min interval)",
                _elapsed_since_last,
                _MIN_CYCLE_INTERVAL,
            )
            record["status"] = "skipped"
            record["skip_reason"] = f"min_interval ({_elapsed_since_last:.0f}s < {_MIN_CYCLE_INTERVAL:.0f}s)"
            record["finished_at"] = datetime.now(timezone.utc).isoformat()
            return 0

        _is_running = True
        _last_cycle_started_at = _time.monotonic()
        try:
            from echo.core.user_activity import is_active as _ua  # noqa: PLC0415
            if not settings.curiosity_enabled:
                return _done("skipped", "disabled")

            recent_memories = await self._episodic.get_all(limit=20)

            # Goals first, before the budget and anything that needs a new message from the
            # user: an agent whose goals wait for someone to talk to it has none of its own.
            # The hour between goal cycles is their budget.
            if not _ua() and await runtime_state.seconds_since("goal_cycle") >= _GOAL_CYCLE_COOLDOWN:
                await runtime_state.mark("goal_cycle")
                await self._run_goal_cycle(recent_memories)

            # Searches asked for (by ECHO with a tool, or from the page) and a long silence
            # both get past the budget and the wait for a new message.
            starving = await runtime_state.seconds_since("curiosity_completed") > _STARVATION_S
            requested = [q["topic"] for q in await requested_topics()][:max(1, settings.curiosity_max_topics)]

            # Guard: global background token budget (bypassed by force=True).
            # A full cycle costs roughly topic extraction + goal reflect + pursue.
            if not force and not starving and not requested:
                from echo.core.background_budget import (  # noqa: PLC0415
                    background_budget,
                    Priority,
                )
                _est = settings.llm_max_tokens_topic_extraction
                if not background_budget.can_spend(_est, Priority.CURIOSITY):
                    logger.debug("Curiosity skipped — background token budget exhausted")
                    return _done("skipped", "background_budget_exhausted")

            if not recent_memories:
                logger.debug("Curiosity skipped — no episodic memories yet")
                return _done("skipped", "no_episodic_memories")

            # Skip if no memory has been added since the last completed cycle.
            # Compare the newest memory's identity, not the row count: get_all(limit=20)
            # saturates at 20, so a count comparison became permanently true once the
            # store reached 20 entries and silently killed curiosity — and with it the
            # goal cycle below — for the rest of the process's life.
            explore_profile = False
            if not force and not requested and recent_memories[0].id == _last_completed_memory_id:
                explore_profile = starving
            if explore_profile:
                logger.info("Curiosity: nothing new to talk about for a while, exploring interests")
            elif not force and not requested and recent_memories[0].id == _last_completed_memory_id:
                logger.debug(
                    "Curiosity skipped — no new memory since last cycle (%s)",
                    (_last_completed_memory_id or "")[:8],
                )
                return _done("skipped", "no_new_memories")

            # 2. Idle guard — skip if the user was active within the threshold
            most_recent = recent_memories[0]       # sorted DESC by created_at
            last_at: datetime = most_recent.created_at
            if last_at.tzinfo is None:
                last_at = last_at.replace(tzinfo=timezone.utc)
            idle_seconds = (datetime.now(timezone.utc) - last_at).total_seconds()
            record["idle_seconds"] = round(idle_seconds, 1)
            threshold = settings.curiosity_idle_threshold_seconds

            if not force and not requested and idle_seconds < threshold:
                logger.debug(
                    "Curiosity skipped — last interaction %.0fs ago (threshold %ds)",
                    idle_seconds,
                    threshold,
                )
                return _done("skipped", f"not_idle ({idle_seconds:.0f}s < {threshold}s)")

            # 2a. Also skip if user is actively in a session (bypassed by force=True)
            if not force and _ua():
                logger.debug("Curiosity skipped — user session active")
                return _done("skipped", "user_session_active")

            # 3. Extract topics (or use ZPD topics every N cycles)
            _is_zpd_cycle = (_cycle_counter % _ZPD_EVERY_N_CYCLES == (_ZPD_EVERY_N_CYCLES - 1))
            if requested:
                topics = requested
                logger.info("Curiosity: searching requested topics %s", topics)
            elif explore_profile and (profile := await _profile_topics(max(1, settings.curiosity_max_topics))):
                topics = profile
            elif _is_zpd_cycle:
                try:
                    from echo.curiosity.interest_profile import interest_profile as _ip  # noqa: PLC0415
                    from echo.core.user_activity import is_active as _ua2  # noqa: PLC0415
                    # Only generate ZPD topics if we have primary interests AND user is idle
                    if _ua2():
                        logger.debug("ZPD skipped — user active")
                        topics = await self._extract_topics(recent_memories)
                    else:
                        primaries = await _ip.primary_interests(n=3)
                        if primaries:
                            from echo.core.user_activity import wait_if_generating as _wait_gen4  # noqa: PLC0415
                            await _wait_gen4()
                            async with _llm_semaphore:
                                zpd = await _ip.zpd_topics(n=3)
                            if zpd:
                                topics = zpd
                                logger.info("Curiosity ZPD cycle: topics %s", topics)
                            else:
                                topics = await self._extract_topics(recent_memories)
                        else:
                            topics = await self._extract_topics(recent_memories)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("ZPD cycle fallback: %s", exc)
                    topics = await self._extract_topics(recent_memories)
            else:
                topics = await self._extract_topics(recent_memories)
            record["topics_proposed"] = topics
            if not topics:
                logger.debug("Curiosity skipped — no topics extracted")
                return _done("skipped", "no_topics_extracted")

            # Filter already-searched topics — TTL-based expiry (time.monotonic set earlier)
            _now_mono2 = _time.monotonic()
            _recently_searched = {
                t: ts for t, ts in _recently_searched.items()
                if _now_mono2 - ts < _RECENTLY_SEARCHED_TTL
            }
            fresh_topics = [t for t in topics if t in requested or t not in _recently_searched]
            record["topics_searched"] = fresh_topics
            if not fresh_topics:
                logger.debug("Curiosity skipped — all topics recently searched: %s", topics)
                return _done("skipped", "all_topics_recently_searched")

            logger.info("Curiosity cycle: searching topics %s", fresh_topics)

            # 4. Search every topic concurrently (standard + MCP sources)
            from echo.core.user_activity import is_active as _ua3  # noqa: PLC0415

            async def _search_topic(topic: str) -> tuple[str, list, list, list, list, list, list]:
                """Run every source for one topic."""
                (
                    arxiv_results,
                    hn_results,
                    wiki_results,
                    ddg_results,
                    brave_results,
                ) = await asyncio.gather(
                    arxiv_search(topic, max_results=settings.curiosity_max_arxiv_results),
                    hn_search(topic, max_results=settings.curiosity_max_hn_results),
                    wikipedia_search(topic, max_results=2),
                    duckduckgo_search(topic, max_results=2),
                    brave_web_search(topic, max_results=settings.curiosity_max_brave_results),
                )

                # 4b. Enrich top URLs from Brave / HN with full page content via MCP fetch
                urls_to_fetch = [
                    r.url for r in [*brave_results[:2], *hn_results[:2]] if r.url
                ]
                fetch_results = await mcp_fetch_results(urls_to_fetch, topic)
                return (
                    topic, arxiv_results, hn_results, wiki_results,
                    ddg_results, brave_results, fetch_results,
                )

            if _ua3():
                logger.debug("Curiosity search aborted — user became active")
                fresh_topics = []
            for _topic in fresh_topics:
                _recently_searched[_topic] = _time.monotonic()

            # Topics run together: a cycle is dominated by network latency, and
            # waiting for each topic in turn multiplied that by the topic count
            # for no benefit — the searches are independent.
            searched = await asyncio.gather(
                *(_search_topic(t) for t in fresh_topics), return_exceptions=True
            )

            # Findings are *stored* sequentially on purpose: novelty is checked
            # against what is already in the store, so concurrent writes would
            # let two topics each insert the same finding.
            stored = 0
            for outcome in searched:
                if isinstance(outcome, BaseException):
                    logger.warning("Curiosity topic search failed: %s", outcome)
                    continue
                (
                    topic,
                    arxiv_results,
                    hn_results,
                    wiki_results,
                    ddg_results,
                    brave_results,
                    fetch_results,
                ) = outcome

                # Abort remaining work if the user became active meanwhile
                if _ua3():
                    logger.debug("Curiosity storing aborted — user became active")
                    break

                # Track per-source result counts
                for src, res in [
                    ("arxiv", arxiv_results), ("hn", hn_results),
                    ("wikipedia", wiki_results), ("duckduckgo", ddg_results),
                    ("brave", brave_results), ("fetch", fetch_results),
                ]:
                    if res:
                        record["results_by_source"][src] = (
                            record["results_by_source"].get(src, 0) + len(res)
                        )

                all_results = [
                    *arxiv_results, *hn_results, *wiki_results,
                    *ddg_results, *brave_results, *fetch_results,
                ]
                logger.info(
                    "Curiosity [%s]: arxiv=%d hn=%d wiki=%d ddg=%d brave=%d fetch=%d",
                    topic, len(arxiv_results), len(hn_results),
                    len(wiki_results), len(ddg_results),
                    len(brave_results), len(fetch_results),
                )

                for result in all_results:
                    if not result.title:
                        continue

                    record["total_found"] += 1
                    content = _format_finding(result, topic)

                    # 5. Deduplicate
                    if not await self._is_novel(content):
                        logger.debug("Curiosity dedup skip: %s", result.title[:70])
                        record["total_deduped"] += 1
                        continue

                    # 6. Store
                    # Salience by source quality (MCP sources rank higher — richer content)
                    _SALIENCE = {
                        "arxiv": 0.65,
                        "wikipedia": 0.60,
                        "brave": 0.70,
                        "fetch": 0.55,
                        "hn": 0.50,
                        "duckduckgo": 0.45,
                    }
                    salience = _SALIENCE.get(result.source, 0.50)
                    await self._semantic.store(
                        content=content,
                        tags=["curiosity", f"source:{result.source}", topic],
                        salience=salience,
                    )
                    stored += 1
                    record["total_stored"] += 1
                    record["findings"].append({
                        "title": result.title[:120],
                        "source": result.source,
                        "topic": topic,
                        "url": result.url or None,
                    })
                    logger.info(
                        "Curiosity stored [%s] %s",
                        result.source,
                        result.title[:80],
                    )

            # 8b. Enqueue top-3 findings by affinity into StimulusQueue
            try:
                from echo.curiosity.interest_profile import interest_profile as _ip  # noqa: PLC0415
                from echo.curiosity.stimulus_queue import stimulus_queue as _sq  # noqa: PLC0415
                primaries = await _ip.primary_interests(n=10)
                affinity_map = {p["topic"]: p["affinity_score"] for p in primaries}

                # Build a word-overlap affinity matcher for fuzzy topic matching
                def _topic_affinity(finding_topic: str) -> float:
                    """Match finding topic against profile topics with word overlap."""
                    # Exact match first
                    if finding_topic in affinity_map:
                        return affinity_map[finding_topic]
                    # Fuzzy: check word overlap with profile topics
                    f_words = set(finding_topic.lower().split())
                    best = 0.0
                    for prof_topic, score in affinity_map.items():
                        p_words = set(prof_topic.lower().split())
                        overlap = len(f_words & p_words)
                        if overlap >= 1 and score > best:
                            best = score
                    return best

                # Score and sort findings for this topic by affinity match
                ranked_findings = sorted(
                    record["findings"],
                    key=lambda f: _topic_affinity(f["topic"]),
                    reverse=True,
                )
                enqueued = 0
                for finding in ranked_findings:
                    if enqueued >= 3:
                        break
                    aff = _topic_affinity(finding["topic"])
                    # If profile is non-empty, use affinity; if empty, enqueue anyway
                    if primaries and aff < 0.1:
                        continue
                    effective_aff = aff if aff > 0 else 0.5  # default for new profiles
                    # Build a compact stimulus text
                    stimulus_text = f"[{finding['source']}] {finding['title']}"
                    await _sq.enqueue(
                        content=stimulus_text,
                        topic=finding["topic"],
                        affinity_score=effective_aff,
                    )
                    enqueued += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("Stimulus enqueue failed: %s", exc)

            # 7. Increment cycle counter + record memory snapshot
            _cycle_counter += 1
            _last_completed_memory_id = recent_memories[0].id
            await runtime_state.mark("curiosity_completed")
            if requested:
                await _drop_requests(requested)

            logger.info(
                "Curiosity cycle done: %d new memories (topics: %s)",
                stored,
                fresh_topics,
            )
            return _done("completed", stored=stored)

        except Exception as exc:  # noqa: BLE001
            logger.exception("Curiosity cycle error")
            _done("error", str(exc)[:200])
            raise
        finally:
            _is_running = False
            try:
                await _persist_activity()
            except Exception:  # noqa: BLE001 — the page loses history, the cycle is done
                logger.warning("Could not save the curiosity activity", exc_info=True)
