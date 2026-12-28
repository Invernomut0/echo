"""Main cognitive pipeline — connects all components into a single interaction flow.

One turn is: prepare the context, stream the answer, learn from it. The first two are
here; the third, which the user never waits for, is in :mod:`echo.core.post_interaction`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
import uuid
from collections import deque
from collections.abc import AsyncGenerator, Coroutine
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from echo.core import activity
from echo.agents.orchestrator import Orchestrator
from echo.consolidation.scheduler import ConsolidationScheduler
from echo.core import runtime_state
from echo.core.config import settings
from echo.core.event_bus import bus
from echo.core.llm_client import llm
from echo.core.llm_providers import provider_model
from echo.core.post_interaction import PostInteraction
from echo.core.turn_metrics import TurnMetrics, track
from echo.core.turn_steps import Step
from echo.core.types import (
    CognitiveEvent,
    EventTopic,
    IdentityBelief,
    InteractionRecord,
    MetaState,
)
from echo.core.user_activity import mark_active, mark_generating, mark_idle
from echo.cron.scheduler import CronScheduler
from echo.learning import LearningEngine
from echo.memory.decay import DecayScheduler
from echo.memory.episodic import EpisodicMemoryStore, MemoryEntry
from echo.memory.kernel import kernel_memory
from echo.memory.semantic import SemanticMemoryStore
from echo.plasticity.adapter import PlasticityAdapter
from echo.reflection.engine import ReflectionEngine
from echo.self_model.identity_graph import IdentityGraph
from echo.self_model.meta_state import MetaStateTracker
from echo.self_model.self_prediction import predict_response
from echo.workspace.global_workspace import GlobalWorkspace

logger = logging.getLogger(__name__)

# Upper bound on the background belief bootstrap, retries included.
_BOOTSTRAP_TIMEOUT_S: float = 300.0
_RECALL_EMBED_TIMEOUT_S: float = 5.0

_BOOTSTRAP_PROMPT = """\
You are ECHO — a persistent, self-modifying cognitive AI.
Generate a concise list of 8–12 foundational self-knowledge beliefs about your own nature,
capabilities, and values. These should be factual, specific, and relevant to your architecture.

Respond ONLY with valid JSON:
{
  "beliefs": [
    {"content": "...", "confidence": 0.8},
    ...
  ]
}"""


@dataclass
class Turn:
    """Everything one interaction accumulates on its way through the pipeline."""

    user_input: str
    history: list[dict[str, str]]
    source: str = "web"  # "web", "api" or "telegram"
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    response: str = ""
    memories: list[MemoryEntry] = field(default_factory=list)
    memory_sources: dict[str, int] = field(
        default_factory=lambda: {"episodic": 0, "semantic": 0, "wiki": 0}
    )
    wiki: list[str] = field(default_factory=list)
    tool_results: list[tuple[str, str]] = field(default_factory=list)  # (tool, answer)
    prediction: asyncio.Task[str] | None = None
    workspace_summary: str = ""
    stimulus_id: str | None = None
    trace: dict[str, Any] = field(default_factory=dict)
    metrics: TurnMetrics = field(init=False)

    def __post_init__(self) -> None:
        self.metrics = TurnMetrics(
            self.id, self.source, provider_model(), question=self.user_input[:500]
        )

    def note_tool(self, step: dict[str, Any] | None) -> None:
        """Keep what an external tool answered. ECHO's own tools only tell it what it knows."""
        if (
            step is not None and step["kind"] == "tool" and step["state"] == "done"
            and not step["name"].startswith("echo") and step.get("result")
        ):
            self.tool_results.append((step["name"], step["result"]))


async def _predict_with_timeout(user_input: str, meta_state: MetaState) -> str:
    """Self-prediction, or "" when it fails or exceeds ``predict_timeout_s``."""
    try:
        return await asyncio.wait_for(
            predict_response(user_input, meta_state), timeout=settings.predict_timeout_s
        )
    except TimeoutError:
        logger.debug("Self-prediction timed out after %.1f s", settings.predict_timeout_s)
        return ""


def _is_moderation_text(text: str) -> bool:
    """Some gateways (e.g. OpenRouter) return a safety label instead of the answer."""
    return text.startswith(("User Safety:", "Response Safety:")) or (
        len(text) < 400 and "User Safety:" in text and "Response Safety:" in text
    )


class CognitivePipeline:
    """Top-level controller for a single interact() call."""

    def __init__(self) -> None:
        self.identity_graph = IdentityGraph()
        self.meta_tracker = MetaStateTracker()
        self.workspace = GlobalWorkspace()
        self.episodic = EpisodicMemoryStore()
        self.semantic = SemanticMemoryStore()
        self.orchestrator = Orchestrator()
        self.reflection = ReflectionEngine(self.identity_graph)
        self.plasticity = PlasticityAdapter()
        self.consolidation = ConsolidationScheduler(
            light_interval=settings.consolidation_light_interval_s,
            deep_interval=settings.consolidation_deep_interval_s,
        )
        self.decay = DecayScheduler()
        self.learning = LearningEngine()  # module 16: deep real-time learning
        self.cron = CronScheduler()
        self.recent_insights: deque[str] = deque(maxlen=20)
        self.last_turn: Turn | None = None  # for the API: sources, trace
        self._interaction_count = 0
        self._last_drift: float = 0.0  # last identity-drift score
        self._post = PostInteraction(self)
        # Fire-and-forget tasks, awaited on graceful shutdown
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        # The workspace is shared, so web and Telegram turns must not interleave.
        self._interact_lock = asyncio.Lock()
        self._bootstrap_task: asyncio.Task[None] | None = None
        self._ready = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def startup(self) -> None:
        """Initialise all stateful components."""
        from echo.calibration.harness import harness, register_calibration_tools
        from echo.core.db import startup as db_startup
        from echo.cron.tools import register_cron_tools
        from echo.mcp import mcp_manager
        from echo.evolution.engine import evolution
        from echo.evolution.tools import register_evolution_tools
        from echo.gallery import store as _gallery_store  # noqa: F401 — creates its table
        from echo.gallery.tools import register_gallery_tools
        from echo.pytools.tools import register_pytools
        from echo.curiosity.engine import restore_activity
        from echo.curiosity.tools import register_curiosity_tools
        from echo.memory.reindex import restore_vector_index
        from echo.motivation.adaptive_drives import adaptive_drives
        from echo.self_model.metacognition import metacognitive_model
        from echo.self_model.tools import register_self_model_tools

        await db_startup()
        await self.identity_graph.load()
        # Not awaited: it is an LLM call, and a slow or broken provider used to
        # hold back the whole server for as long as it took to fail.
        self._bootstrap_task = asyncio.create_task(
            self._bootstrap_beliefs_if_empty(), name="belief-bootstrap"
        )
        self.spawn(restore_vector_index())
        await self.meta_tracker.load_latest()
        self._interaction_count = await runtime_state.load("interaction_count", 0)
        await adaptive_drives.startup()
        await metacognitive_model.startup()
        self.consolidation.attach_pipeline(self)
        self.consolidation.start()
        self.decay.start()
        kernel_memory.start()
        await mcp_manager.startup()
        await self.learning.startup()
        self.cron.attach_pipeline(self)
        await self.cron.startup()
        register_cron_tools(mcp_manager, self.cron)
        register_self_model_tools(mcp_manager, self.identity_graph)
        register_calibration_tools(mcp_manager)
        register_gallery_tools(mcp_manager)
        await register_pytools(mcp_manager)
        register_curiosity_tools(mcp_manager)
        await restore_activity()
        await harness.startup()
        register_evolution_tools(mcp_manager)
        await evolution.startup(self)
        from echo.autonomy.engine import autonomy
        from echo.autonomy.tools import register_care_tools

        register_care_tools(mcp_manager, self)

        await autonomy.start(self)
        self._ready = True

        # ECHO does NOT trigger loading — the model must be pre-loaded by the user.
        if not await llm.check_model_loaded():
            logger.warning(
                "Model '%s' is NOT loaded in LM Studio. Load it before sending messages.",
                settings.lm_studio_model,
            )
        logger.info("CognitivePipeline ready")

    async def _bootstrap_beliefs_if_empty(self) -> None:
        """Seed the identity graph with initial beliefs if it has none.

        Uses the LLM to generate a minimal set of self-knowledge beliefs so the graph is
        never empty on a fresh install or after a DB wipe.
        """
        if self.identity_graph.graph.number_of_nodes() > 0:
            return

        logger.info("Identity graph is empty — bootstrapping initial beliefs via LLM…")
        try:
            raw = await asyncio.wait_for(
                llm.chat(
                    [{"role": "user", "content": _BOOTSTRAP_PROMPT}],
                    temperature=0.4,
                    max_tokens=settings.llm_max_tokens_bootstrap,
                ),
                timeout=_BOOTSTRAP_TIMEOUT_S,
            )
            data = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
            for item in data.get("beliefs", []):
                if isinstance(item, dict) and item.get("content"):
                    await self.identity_graph.add_belief(IdentityBelief(
                        content=item["content"],
                        confidence=float(item.get("confidence", 0.6)),
                    ))
            count = self.identity_graph.graph.number_of_nodes()
            logger.info("Bootstrap complete: %d initial beliefs created", count)
        except Exception as exc:  # noqa: BLE001
            # The type matters: a TimeoutError has an empty message.
            logger.error(
                "Belief bootstrap failed on %s — the chat is probably broken too, "
                "check GET /health/llm. %s: %s",
                settings.llm_provider, type(exc).__name__, exc,
            )

    async def shutdown(self) -> None:
        """Stop the background loops and flush pending work."""
        if self._bootstrap_task is not None and not self._bootstrap_task.done():
            self._bootstrap_task.cancel()
            await asyncio.gather(self._bootstrap_task, return_exceptions=True)
        from echo.calibration.harness import harness
        from echo.evolution.engine import evolution

        from echo.autonomy.engine import autonomy

        from echo.autonomy import tools as care_tools

        await autonomy.stop()
        await care_tools.stop()
        await evolution.stop()
        await harness.stop()
        await self.cron.shutdown()
        await self.consolidation.stop()
        await self.decay.stop()

        # Persist learning state — timer-based saves may not have fired yet
        await self.learning.personalization.save()

        if self._pending_tasks:
            logger.info("Awaiting %d pending task(s)…", len(self._pending_tasks))
            await asyncio.gather(*self._pending_tasks, return_exceptions=True)

        await kernel_memory.stop()

        from echo.mcp import mcp_manager

        await mcp_manager.shutdown()
        await llm.aclose()
        logger.info("CognitivePipeline shutdown")

    def spawn(self, work: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        """Run *work* in the background; it is awaited at shutdown and its errors logged."""
        task = asyncio.create_task(work)
        self._pending_tasks.add(task)

        def finished(done: asyncio.Task[Any]) -> None:
            self._pending_tasks.discard(done)
            if not done.cancelled() and done.exception() is not None:
                logger.error("Background task failed", exc_info=done.exception())

        task.add_done_callback(finished)
        return task

    @property
    def meta_state(self) -> MetaState:
        return self.meta_tracker.current

    # ------------------------------------------------------------------
    # One interaction
    # ------------------------------------------------------------------

    async def interact(
        self,
        user_input: str,
        history: list[dict[str, str]] | None = None,
        source: str = "api",
    ) -> InteractionRecord:
        """Run a whole turn, learning included, and return the complete record."""
        turn = Turn(user_input, history or [], source)
        before = self.meta_tracker.current.model_copy(deep=True)
        async for _ in self._generate(turn):
            pass
        await self._post.run(turn)
        return InteractionRecord(
            id=turn.id,
            user_input=user_input,
            assistant_response=turn.response,
            meta_state_before=before,
            meta_state_after=self.meta_tracker.current,
            memories_retrieved=[m.id for m in turn.memories],
        )

    async def stream_interact(
        self,
        user_input: str,
        history: list[dict[str, str]] | None = None,
        source: str = "web",
    ) -> AsyncGenerator[str | dict[str, Any], None]:
        """Stream a turn: response text, ``_status`` lines and the events of ``turn_steps``.

        Learning from the answer continues in the background. Closing the generator early
        (the user pressed stop) abandons the turn: nothing is stored.
        """
        turn = Turn(user_input, history or [], source)
        async with aclosing(self._generate(turn)) as items:
            async for item in items:
                yield item
        self.spawn(self._post.run(turn))

    async def _generate(self, turn: Turn) -> AsyncGenerator[str | dict[str, Any], None]:
        """Prepare the context for *turn* and stream its answer into ``turn.response``."""
        started = time.monotonic()

        def elapsed_ms(since: float = started) -> int:
            return round((time.monotonic() - since) * 1000)

        mark_active()  # signal background tasks to yield
        if self._interact_lock.locked():
            yield {"_status": "Sto finendo un'altra risposta…"}
        async with self._interact_lock:
            self.last_turn = turn
            track(turn.metrics)
            mark_generating()
            answering = activity.doing("answering", turn.user_input[:120])
            answering.__enter__()
            try:
                await bus.publish(CognitiveEvent(
                    topic=EventTopic.USER_INPUT,
                    payload={"text": turn.user_input, "interaction_id": turn.id},
                ))
                if (self._interaction_count + 1) % settings.self_prediction_interval == 0:
                    # Runs alongside the answer and is compared with it afterwards. It is
                    # kept out of the prompt: a forecast the model can read is not one.
                    turn.prediction = self.spawn(
                        _predict_with_timeout(turn.user_input, self.meta_state)
                    )

                yield {"_status": "Recupero i ricordi…"}
                recall = Step("memory", "memory")
                yield recall.start()
                since = time.monotonic()
                await self._recall(turn)
                turn.metrics.retrieval_ms = elapsed_ms(since)
                yield recall.end(
                    found=turn.metrics.memories + turn.metrics.wiki_pages,
                    result="\n".join(f"- {m.content[:200]}" for m in turn.memories),
                )
                await self._fill_workspace(turn)
                self._start_trace(turn)

                context: dict[str, Any] = {
                    "memories": turn.memories,
                    "interaction_id": turn.id,
                    "history": turn.history,
                    "wiki": turn.wiki,
                    "beliefs": self.identity_graph.all_beliefs(),
                    "in_mind": [
                        i.content for i in self.workspace.snapshot.items
                        if i.source_agent != "archivist"  # memories have their own block
                    ],
                }
                parts: list[str] = []
                async with aclosing(self.orchestrator.stream(
                    turn.user_input, self.workspace.snapshot, self.meta_state, context
                )) as deltas:
                    async for delta in deltas:
                        if isinstance(delta, dict):
                            if "_agents" in delta:
                                turn.metrics.agents = delta["_agents"]
                            else:
                                turn.note_tool(delta.get("_step"))
                                yield delta
                            continue
                        if turn.metrics.first_token_ms is None:
                            turn.metrics.first_token_ms = elapsed_ms()
                        parts.append(delta)
                        yield delta
                turn.response = "".join(parts).strip()
                turn.metrics.answer = turn.response[:1000]
                if not turn.response:
                    raise RuntimeError(
                        "Il modello ha restituito una risposta vuota. Riprova; se succede "
                        "spesso, aumenta LLM_MAX_TOKENS_SYNTHESIS o cambia modello."
                    )
                if _is_moderation_text(turn.response):
                    logger.warning("Provider moderation text discarded: %.200s", turn.response)
                    raise RuntimeError("Il provider ha bloccato la risposta. Prova a riformulare.")
            except Exception as exc:
                turn.metrics.error = f"{type(exc).__name__}: {exc}"[:500]
                await turn.metrics.save()
                raise
            finally:
                answering.__exit__(None, None, None)
                mark_idle()
                track(None)
            turn.metrics.total_ms = elapsed_ms()
            turn.metrics.tools = list(llm._last_tools_used)
            turn.trace["step_times"] = {
                "retrieval_ms": turn.metrics.retrieval_ms,
                "generation_ms": turn.metrics.total_ms - (turn.metrics.retrieval_ms or 0),
                "total_ms": turn.metrics.total_ms,
            }
            try:
                # Saved again when learning ends; from here on the answer can be rated.
                await turn.metrics.save()
            except Exception:
                logger.warning("Metrics of turn %s not saved", turn.id, exc_info=True)

    async def _recall(self, turn: Turn) -> None:
        """Load the memories and wiki pages relevant to the message."""
        from echo.memory.wiki import wiki  # noqa: PLC0415

        facts, _ = await asyncio.gather(
            kernel_memory.recall(turn.user_input, turn.history), self._recall_own(turn)
        )
        if facts:
            known = {fact.content for fact in facts}
            turn.memories = facts + [m for m in turn.memories if m.content not in known]
            turn.memory_sources["memkernel"] = len(facts)

        try:
            turn.wiki, hits = wiki.prompt_context(turn.user_input)
            turn.memory_sources["wiki"] = hits
        except Exception:  # noqa: BLE001
            logger.warning("Wiki lookup failed", exc_info=True)

        turn.metrics.memories = len(turn.memories)
        turn.metrics.wiki_pages = turn.memory_sources["wiki"]

    async def _recall_own(self, turn: Turn) -> None:
        """Search ECHO's own episodic and semantic stores."""
        from echo.memory.associative import associative_memory  # noqa: PLC0415

        # Embedded once: both stores need the same vector.
        try:
            vector = await asyncio.wait_for(
                llm.embed_one(turn.user_input), timeout=_RECALL_EMBED_TIMEOUT_S
            )
        except TimeoutError:
            logger.warning("Memory query embedding timed out; using word search")
            vector = []
        n = settings.recall_results
        episodic, semantic = await asyncio.gather(
            self.episodic.retrieve_similar(turn.user_input, n_results=n, query_vector=vector),
            self.semantic.retrieve_similar(turn.user_input, n_results=n, query_vector=vector),
        )
        turn.memories = semantic + episodic  # semantic facts first (identity, name)
        turn.memory_sources |= {"episodic": len(episodic), "semantic": len(semantic)}

        # MODULE-6: follow causal links for lateral associations
        try:
            seeds = [m.id for m in episodic if m.linked_ids]
            if seeds:
                linked = await associative_memory.random_walk_retrieve(seeds, max_results=2)
                known = {m.id for m in turn.memories}
                linked = [m for m in linked if m.id not in known]
                turn.memories.extend(linked)
                turn.memory_sources["associative"] = len(linked)
        except Exception:  # noqa: BLE001
            logger.warning("Associative recall failed", exc_info=True)

    async def _fill_workspace(self, turn: Turn) -> None:
        """Broadcast memories, learning priors and maybe a curiosity finding."""
        self.workspace.advance_turn()  # age-penalty on stale items
        self.workspace.clear()
        self.workspace.load_memories(turn.memories, "archivist")

        # MODULE-16: prediction priors + personalisation hint
        for content, salience in self.learning.get_priors().workspace_items():
            self.workspace.broadcast(content, "learning", salience=salience)
        hint = self.learning.personalization.style_hint()
        if hint:
            self.workspace.broadcast(hint, "learning", salience=0.40)

        from echo.memory.goals import goal_store  # noqa: PLC0415
        from echo.motivation.adaptive_drives import adaptive_drives  # noqa: PLC0415

        for content, salience in adaptive_drives.behaviors(self.meta_state.drives):
            self.workspace.broadcast(content, "adaptive_drives", salience=salience)
        try:
            for goal in (await goal_store.list_active())[:1]:
                self.workspace.broadcast(
                    f"[My current goal] {goal['title']}", "planner",
                    salience=0.4 + 0.2 * goal["priority"],
                )
        except Exception:  # noqa: BLE001
            logger.warning("Goals left out of the workspace", exc_info=True)

        # CO-EVOLUTION: sometimes bring up something found while idle; p grows with arousal
        if random.random() < 0.2 + 0.3 * self.meta_state.arousal:  # noqa: S311
            try:
                await self._inject_stimulus(turn)
            except Exception:  # noqa: BLE001
                logger.warning("Curiosity stimulus failed", exc_info=True)

        turn.workspace_summary = "\n".join(
            f"  [{item.source_agent}] {item.content[:80]}"
            for item in self.workspace.snapshot.items
        )

    async def _inject_stimulus(self, turn: Turn) -> None:
        from echo.curiosity.stimulus_queue import stimulus_queue  # noqa: PLC0415

        stimulus = await stimulus_queue.pop_best()
        if not stimulus:
            return
        turn.stimulus_id = stimulus["id"]
        self.workspace.broadcast(
            f"[Curiosity Stimulus | topic: {stimulus['topic']}] {stimulus['content']}",
            source_agent="curiosity_stimulus",
            salience=0.55,
        )
        await bus.publish(CognitiveEvent(
            topic=EventTopic.CURIOSITY_STIMULUS,
            source_agent="curiosity_stimulus",
            payload={"stimulus_id": stimulus["id"], "topic": stimulus["topic"]},
        ))

    def _start_trace(self, turn: Turn) -> None:
        """Snapshot the state that led to the answer, for the Pipeline page."""
        priors = self.learning.get_priors()
        personal = self.learning.personalization
        state = self.meta_state
        by_type = {
            kind: [m.content[:100] for m in turn.memories if m.memory_type.value == kind][:3]
            for kind in ("episodic", "semantic")
        }
        turn.trace = {
            "interaction_id": turn.id,
            "timestamp": datetime.now(UTC).isoformat(),
            "retrieval": {
                "episodic_count": turn.memory_sources["episodic"],
                "semantic_count": (
                    turn.memory_sources["semantic"] + turn.memory_sources.get("memkernel", 0)
                ),
                "episodic_snippets": by_type["episodic"],
                "semantic_snippets": by_type["semantic"],
            },
            "self_prediction": "",
            "learning_priors": {
                "emotional_valence_forecast": round(priors.emotional_valence_forecast, 3),
                "curiosity_spike_prob": round(priors.curiosity_spike_prob, 3),
                "identity_drift_risk": round(priors.identity_drift_risk, 3),
                "consolidation_urgency": round(priors.consolidation_urgency, 3),
                "is_notable": priors.is_notable(),
                "workspace_items": [[c, round(s, 3)] for c, s in priors.workspace_items()],
            },
            "personalization": {
                "verbosity": round(personal.verbosity, 3),
                "topic_depth": round(personal.topic_depth, 3),
                "recall_frequency": round(personal.recall_frequency, 3),
                "style_hint": personal.style_hint(),
                "n_observations": personal._n,
            },
            "workspace_items": [
                {
                    "source": item.source_agent,
                    "content": item.content[:120],
                    "salience": round(item.salience, 3),
                    "competition_score": round(item.competition_score, 3),
                }
                for item in self.workspace.snapshot.items
            ],
            "drives_before": {
                name: round(getattr(state.drives, name), 3)
                for name in ("curiosity", "coherence", "stability", "competence")
            },
            "valence_before": round(state.emotional_valence, 3),
            "arousal_before": round(state.arousal, 3),
            "identity_drift": round(self._last_drift, 3),
            "post_interact_complete": False,
            "failed_steps": [],
            "drive_scores": {},
            "prediction_error": None,
            "valence_after": None,
            "arousal_after": None,
            "response_length": None,
            "step_times": {"retrieval_ms": turn.metrics.retrieval_ms,
                           "generation_ms": None, "total_ms": None},
        }


# Module-level singleton (lazily initialised at startup)
pipeline: CognitivePipeline = CognitivePipeline()
