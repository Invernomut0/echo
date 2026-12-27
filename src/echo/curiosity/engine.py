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
from datetime import datetime, timezone
from typing import Any

from echo.core.config import settings
from echo.core.llm_client import llm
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
_last_goal_cycle_at: float = 0.0  # monotonic timestamp of last goal cycle
_GOAL_CYCLE_COOLDOWN: float = 3600.0  # 1 hour between goal cycles
# Goals pursued per cycle. At 1, five active goals each advanced once every
# ~5 hours and never finished; 2 keeps the token cost bounded while letting
# goals actually converge.
_MAX_PURSUITS_PER_CYCLE: int = 2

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
You are the autonomous reasoning core of ECHO, an AI assistant.

## Recent conversations (newest first):
{conversations}

## Internal state:
{meta_state}

## Current active goals ({active_count}/{max_goals}):
{active_goals}

Your task:
1. Review the recent conversations and internal state.
2. Decide whether any active goals have been ACHIEVED (respond naturally shows success) or should be ABANDONED.
3. Propose NEW goals if there is room (max {max_goals} total active). Goals must be concrete, achievable and meaningful for ECHO's development.
4. For each active goal that still needs work, plan the NEXT ACTION to take.

Respond ONLY with valid JSON:
{{
  "achieved_ids": ["<goal_id>", ...],
  "abandoned_ids": ["<goal_id>", ...],
  "new_goals": [
    {{"title": "...", "description": "...", "priority": 0.7}}
  ],
  "next_actions": [
    {{"goal_id": "<id>", "action": "...", "search_query": "...",
      "file_path": "optional/path.md", "file_content": "optional full content if creating/writing a file"}}
  ]
}}

For goals that involve creating or writing files (e.g., self_growth.md, notes, journals):
- Set file_path to the relative path inside the ECHO repo (e.g., "notes/self_growth.md")
- Set file_content to the full content to write
- Leave search_query empty
- DO NOT use web search for file creation tasks"""

    _GOAL_PURSUE_PROMPT = """\
You are working on the following goal for ECHO:

Goal: {goal_title}
Description: {goal_description}

You searched for: {search_query}

Search results:
{search_results}

Based on these results:
1. Summarise what you found that is relevant to the goal (2-4 sentences).
2. Decide if the goal is now ACHIEVED or needs more work.

Respond ONLY with valid JSON:
{{
  "summary": "...",
  "achieved": true | false,
  "next_step": "..." (if not achieved, what to do next)
}}"""

    @staticmethod
    def _extract_json(raw: str) -> dict:
        """Extract JSON from LLM output that may be wrapped in markdown code fences."""
        text = raw.strip()
        # Strip ```json ... ``` or ``` ... ``` fences
        if text.startswith("```"):
            lines = text.splitlines()
            # drop first line (```json or ```) and last line (```)
            inner = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
            text = inner.strip()
        # Find first { and last }
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1:
            text = text[start : end + 1]
        return json.loads(text)

    async def _consolidate_goal_knowledge(
        self,
        goal: dict[str, Any],
        *,
        reason: str,
    ) -> bool:
        """Close a goal and fold its research into one semantic memory.

        This is the single place goals are consolidated. ``consolidate_goal``
        returns ``None`` for a goal that is no longer active, which makes the
        operation idempotent: a goal closed earlier in the same cycle cannot be
        stored twice.

        Args:
            goal: the goal dict as returned by ``goal_store.list_active()``.
            reason: how the goal ended — ``completed``, ``achieved`` or
                ``abandoned``. Used as the memory headline.

        Returns:
            True if a consolidated memory was written.
        """
        consolidated = await goal_store.consolidate_goal(goal["id"])
        if not consolidated or not consolidated["results"]:
            return False

        knowledge_text = (
            f"[Goal {reason}: {goal['title']}]\n"
            f"Description: {goal['description']}\n\n"
            "Key findings:\n"
            + "\n".join(f"• {r[:300]}" for r in consolidated["results"][:10])
        )
        if not await self._is_novel(knowledge_text):
            return False

        # Abandoned research is still worth keeping, but ranks below work that
        # actually reached its objective.
        salience = 0.70 + 0.25 * goal["priority"]
        if reason == "abandoned":
            salience *= 0.7
        await self._semantic.store(
            content=knowledge_text[:2000],
            tags=["goals", "consolidated", f"goal:{goal['id'][:8]}"],
            salience=min(salience, 0.95),
        )
        logger.info(
            "[Goals] Knowledge consolidated (%s) for: %s (salience=%.2f)",
            reason, goal["title"], salience,
        )
        return True

    async def run_goal_cycle(self, limit: int = 20) -> None:
        """Public entry point for a goal review/pursuit pass.

        Used by the `goal_reflect` cron task, which previously imported a
        non-existent `curiosity.goal_engine` module and silently no-opped.
        """
        recent_memories = await self._episodic.get_all(limit=limit)
        await self._run_goal_cycle(recent_memories)

    async def _run_goal_cycle(self, recent_memories: list[Any]) -> None:
        """Review state, update goals, and pursue active goals with searches.

        Enforces MAX_GOAL_ITERATIONS: when a goal reaches the limit, it is
        force-consolidated — all research results are synthesised into a
        single semantic memory entry representing the acquired knowledge.
        """
        from echo.core.user_activity import is_active as _ua  # noqa: PLC0415
        if _ua():
            logger.debug("[Goals] Skipped — user recently active")
            return
        try:
            # ── Step 0: Force-consolidate goals that exceeded max iterations ──
            # Threshold must match the pursuit guard below (MAX_GOAL_ITERATIONS - 1),
            # otherwise a goal that stops being pursued at 9 actions never reaches
            # 10 and stalls in 'active' forever.
            active_goals = await goal_store.list_active()
            for g in active_goals:
                action_count = len(g["actions"])
                if action_count >= MAX_GOAL_ITERATIONS - 1:
                    logger.info(
                        "[Goals] Goal '%s' reached %d iterations — force-consolidating",
                        g["title"], action_count,
                    )
                    await self._consolidate_goal_knowledge(g, reason="completed")

            # Build context
            conversations = "\n".join(
                f"- {m.content[:200]}" for m in recent_memories[:10]
            )
            active_goals = await goal_store.list_active()  # refresh after consolidations

            # Get meta state if available
            try:
                from echo.core.pipeline import pipeline  # noqa: PLC0415
                meta = pipeline.meta_state
                meta_state_text = (
                    f"Mood: {getattr(meta, 'mood', 'unknown')} | "
                    f"Energy: {getattr(meta, 'energy_level', 'unknown')} | "
                    f"Coherence: {getattr(meta, 'coherence_index', 'unknown')}"
                )
            except Exception:  # noqa: BLE001
                meta_state_text = "State unavailable"

            # Format active goals for prompt, including what has already been
            # tried. Without the action history the LLM keeps re-proposing
            # searches it has already run.
            if active_goals:
                _goal_blocks: list[str] = []
                for g in active_goals:
                    _block = (
                        f"  [{g['id'][:8]}] {g['title']} — {g['description'][:100]}"
                    )
                    _recent = [
                        a for a in g["actions"]
                        if a.get("description") and a["status"] == "done"
                    ][-3:]
                    if _recent:
                        _block += "\n" + "\n".join(
                            f"      ✓ already done: {a['description'][:110]}"
                            for a in _recent
                        )
                    _block += f"\n      ({len(g['actions'])}/{MAX_GOAL_ITERATIONS} iterations used)"
                    _goal_blocks.append(_block)
                goals_text = "\n".join(_goal_blocks)
            else:
                goals_text = "  (none)"

            # Step 1: Reflect and plan
            from echo.core.user_activity import wait_if_generating as _wait_gen2  # noqa: PLC0415
            await _wait_gen2()
            async with _llm_semaphore:
                reflect_raw = await llm.chat(
                    messages=[{
                        "role": "user",
                        "content": self._GOAL_REFLECT_PROMPT.format(
                            conversations=conversations or "(no recent conversations)",
                            meta_state=meta_state_text,
                            active_goals=goals_text,
                            active_count=len(active_goals),
                            max_goals=MAX_ACTIVE_GOALS,
                        ),
                    }],
                    temperature=0.4,
                    max_tokens=settings.llm_max_tokens_goal_reflect,
                )

            logger.info("[Goals] reflect raw len=%d preview=%.200r", len(reflect_raw), reflect_raw)
            if not reflect_raw.strip():
                logger.warning("[Goals] LLM returned empty response — max_tokens may be too low (budget=%d)", settings.llm_max_tokens_goal_reflect)
                return
            try:
                plan = self._extract_json(reflect_raw)
            except (json.JSONDecodeError, ValueError) as exc:
                logger.warning("[Goals] reflection parse error (%s) — raw: %.400s", exc, reflect_raw)
                return
            logger.info("[Goals] plan — new:%d achieved:%d abandoned:%d actions:%d",
                        len(plan.get('new_goals', [])),
                        len(plan.get('achieved_ids', [])),
                        len(plan.get('abandoned_ids', [])),
                        len(plan.get('next_actions', [])))

            # Step 2: Mark achieved goals
            for gid in plan.get("achieved_ids", []):
                # find full id (might be truncated to 8 chars)
                matched = next((g for g in active_goals if g["id"].startswith(gid)), None)
                if matched:
                    await goal_store.add_action(
                        matched["id"],
                        description="Goal marked as achieved during reflection cycle",
                        result="Achieved",
                        status="done",
                    )
                    await goal_store.update_status(matched["id"], "achieved")
                    logger.info("[Goals] Achieved: %s", matched["title"])

            # Step 3: Abandon goals — salvage the research first so the tokens
            # already spent on them are not thrown away.
            for gid in plan.get("abandoned_ids", []):
                matched = next((g for g in active_goals if g["id"].startswith(gid)), None)
                if matched:
                    await self._consolidate_goal_knowledge(matched, reason="abandoned")
                    await goal_store.update_status(matched["id"], "abandoned")
                    logger.info("[Goals] Abandoned: %s", matched["title"])

            # Step 4: Create new goals
            current_count = await goal_store.count_active()
            for ng in plan.get("new_goals", []):
                if current_count >= MAX_ACTIVE_GOALS:
                    break
                try:
                    created = await goal_store.create(
                        title=ng.get("title", "")[:200],
                        description=ng.get("description", "")[:500],
                        priority=float(ng.get("priority", 0.5)),
                    )
                    current_count += 1
                    logger.info("[Goals] New goal: %s", created["title"])
                    await goal_store.add_action(
                        created["id"],
                        description="Goal defined during curiosity reflection cycle",
                        result="Created",
                        status="done",
                    )
                except ValueError:
                    break

            # Step 5: Pursue active goals with search
            active_goals = await goal_store.list_active()  # refresh after updates
            for action_plan in plan.get("next_actions", [])[:_MAX_PURSUITS_PER_CYCLE]:
                gid = action_plan.get("goal_id", "")
                goal = next((g for g in active_goals if g["id"].startswith(gid)), None)
                if not goal:
                    continue

                # Iteration limit: leave one slot so the consolidation pass in
                # Step 0 can record its closing action.
                if len(goal["actions"]) >= MAX_GOAL_ITERATIONS - 1:
                    logger.info("[Goals] Goal '%s' at max iterations — skipping pursuit", goal["title"])
                    continue

                # File-action: if the plan specifies a file_path + content, use echo_workspace
                file_path = action_plan.get("file_path")
                file_content = action_plan.get("file_content")
                if file_path and file_content:
                    try:
                        from echo.mcp import mcp_manager  # noqa: PLC0415
                        result_text = await mcp_manager.call_tool(
                            "echo-workspace__echo_write_file",
                            {"path": file_path, "content": file_content},
                        )
                        await goal_store.add_action(
                            goal["id"],
                            description=f"Wrote file {file_path}",
                            result=str(result_text)[:400],
                            status=(
                                "failed" if result_text.startswith(("Error", "[MCP")) else "done"
                            ),
                        )
                        logger.info("[Goals] File action on %s: %.100s", file_path, result_text)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[Goals] File action failed for %s: %s", file_path, exc)
                    continue

                query = action_plan.get("search_query", action_plan.get("action", ""))
                if not query:
                    continue

                # Record the planned action
                await goal_store.add_action(
                    goal["id"],
                    description=f"Searching: {action_plan.get('action', query)}",
                    result="In progress…",
                    status="pending",
                )

                # Search
                try:
                    results = await asyncio.gather(
                        arxiv_search(query, max_results=2),
                        hn_search(query, max_results=2),
                        brave_web_search(query, max_results=2),
                    )
                    all_results = [r for sublist in results for r in sublist]
                    search_text = "\n".join(
                        f"- [{r.source}] {r.title}: {r.snippet[:200]}"
                        for r in all_results[:6]
                    ) or "(no results found)"
                except Exception as exc:  # noqa: BLE001
                    search_text = f"Search failed: {exc}"
                    all_results = []

                # Ask LLM to interpret results
                try:
                    from echo.core.user_activity import wait_if_generating as _wait_gen3  # noqa: PLC0415
                    await _wait_gen3()
                    async with _llm_semaphore:
                        pursue_raw = await llm.chat(
                            messages=[{
                                "role": "user",
                                "content": self._GOAL_PURSUE_PROMPT.format(
                                    goal_title=goal["title"],
                                    goal_description=goal["description"],
                                    search_query=query,
                                    search_results=search_text,
                                ),
                            }],
                            temperature=0.3,
                            max_tokens=settings.llm_max_tokens_goal_pursue,
                        )
                    pursue = self._extract_json(pursue_raw)
                except Exception:  # noqa: BLE001
                    pursue = {"summary": search_text[:300], "achieved": False}

                summary = pursue.get("summary", "")[:400]
                achieved = pursue.get("achieved", False)

                # Update the action with results
                await goal_store.add_action(
                    goal["id"],
                    description=f"Result for: {action_plan.get('action', query)}",
                    result=summary,
                    status="done",
                )

                # Store as semantic memory
                if summary and await self._is_novel(summary):
                    await self._semantic.store(
                        content=f"[Goal research: {goal['title']}] {summary}",
                        tags=["goals", f"goal:{goal['id'][:8]}"],
                        salience=0.6,
                    )

                if achieved:
                    # Consolidate all research into knowledge before marking achieved
                    await self._consolidate_goal_knowledge(goal, reason="achieved")
                    logger.info("[Goals] Goal achieved via research: %s", goal["title"])

        except Exception as exc:  # noqa: BLE001
            logger.error("[Goals] Goal cycle failed: %s", exc, exc_info=True)

    # ------------------------------------------------------------------
    # Main cycle
    # ------------------------------------------------------------------

    async def run_cycle(self, *, force: bool = False) -> int:
        """Run one curiosity cycle; return the number of new memories stored.

        Args:
            force: bypass idle/activity guards (for manual UI triggers).
        """
        global _cycle_counter, _recently_searched, _is_running, _last_goal_cycle_at, _last_cycle_started_at, _last_completed_memory_id  # noqa: PLW0603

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
            if not settings.curiosity_enabled:
                return _done("skipped", "disabled")

            # Guard: global background token budget (bypassed by force=True).
            # A full cycle costs roughly topic extraction + goal reflect + pursue.
            if not force:
                from echo.core.background_budget import (  # noqa: PLC0415
                    background_budget,
                    Priority,
                )
                _est = settings.llm_max_tokens_topic_extraction
                if not background_budget.can_spend(_est, Priority.CURIOSITY):
                    logger.debug("Curiosity skipped — background token budget exhausted")
                    return _done("skipped", "background_budget_exhausted")

            # 1. Load recent episodic memories
            recent_memories = await self._episodic.get_all(limit=20)
            if not recent_memories:
                logger.debug("Curiosity skipped — no episodic memories yet")
                return _done("skipped", "no_episodic_memories")

            # Skip if no memory has been added since the last completed cycle.
            # Compare the newest memory's identity, not the row count: get_all(limit=20)
            # saturates at 20, so a count comparison became permanently true once the
            # store reached 20 entries and silently killed curiosity — and with it the
            # goal cycle below — for the rest of the process's life.
            if not force and recent_memories[0].id == _last_completed_memory_id:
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

            if not force and idle_seconds < threshold:
                logger.debug(
                    "Curiosity skipped — last interaction %.0fs ago (threshold %ds)",
                    idle_seconds,
                    threshold,
                )
                return _done("skipped", f"not_idle ({idle_seconds:.0f}s < {threshold}s)")

            # 2a. Also skip if user is actively in a session (bypassed by force=True)
            from echo.core.user_activity import is_active as _ua  # noqa: PLC0415
            if not force and _ua():
                logger.debug("Curiosity skipped — user session active")
                return _done("skipped", "user_session_active")

            # 2b. Goal management — run when idle, but throttled (see _GOAL_CYCLE_COOLDOWN)
            import time as _time_mod  # noqa: PLC0415
            _now_mono = _time_mod.monotonic()
            if _now_mono - _last_goal_cycle_at >= _GOAL_CYCLE_COOLDOWN:
                _last_goal_cycle_at = _now_mono
                await self._run_goal_cycle(recent_memories)
            else:
                logger.debug(
                    "Goal cycle throttled — %.0fs until next run",
                    _GOAL_CYCLE_COOLDOWN - (_now_mono - _last_goal_cycle_at),
                )

            # 3. Extract topics (or use ZPD topics every N cycles)
            _is_zpd_cycle = (_cycle_counter % _ZPD_EVERY_N_CYCLES == (_ZPD_EVERY_N_CYCLES - 1))
            if _is_zpd_cycle:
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
            fresh_topics = [t for t in topics if t not in _recently_searched]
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
