"""What ECHO does with an exchange once the user has the answer.

Each step is independent: one that fails is logged, named in the turn's trace and does
not stop the others. They run in order because later steps read what earlier ones changed.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import select

from echo.core import runtime_state
from echo.core.config import settings
from echo.core.db import get_session_factory
from echo.core.embeddings import embeddings
from echo.core.event_bus import bus
from echo.core.turn_metrics import track
from echo.core.types import CognitiveEvent, EventTopic, IdentityBelief, MemoryEntry
from echo.core.user_activity import wait_if_generating
from echo.memory.kernel import kernel_memory
from echo.motivation.motivational_scorer import score_interaction

if TYPE_CHECKING:
    from echo.core.pipeline import CognitivePipeline, Turn

logger = logging.getLogger(__name__)

# Patterns that suggest the user is introducing their name. The generic "I'm X" is left
# out on purpose: it fires on "I'm curious", "I'm not sure", …
_NAME_PATTERNS = [
    re.compile(
        r"\b(?:mi chiamo|my name is|chiamami|call me)\s+([A-Za-zÀ-ÖØ-öø-ÿ]{2,30})",
        re.IGNORECASE,
    ),
    # "sono X" only with a capital: "sono allergica alle noci" once renamed the user
    re.compile(r"\b[Ss]ono\s+([A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ]{1,29})"),
    # "i am X" only when followed by end-of-clause
    re.compile(r"\bi am\s+([A-Za-zÀ-ÖØ-öø-ÿ]{2,30})(?:\s*[,.!?]|\s*$)", re.IGNORECASE),
]
_NAME_BLACKLIST: frozenset[str] = frozenset({
    "curious", "happy", "sad", "sure", "just", "not", "here", "sorry",
    "ok", "okay", "yes", "no", "going", "trying", "asking", "thinking",
    "looking", "wondering", "doing", "getting", "having", "being",
    "interested", "confused", "glad", "good", "fine", "ready", "back",
    "new", "only", "also", "still", "already", "always",
    "curioso", "felice", "triste", "sicuro", "pronto", "interessato",
})

_DRIVES = ("coherence", "curiosity", "stability", "competence", "compression")
_DRIVE_ATTRACTION = 0.08
_AGENT_WEIGHT_LR = 0.03  # weights should drift slowly

# (drive, agent, direction): direction > 0 means the drive boosts the agent.
_DRIVE_AGENT_MAP: list[tuple[str, str, float]] = [
    ("curiosity", "explorer", +1.0),
    ("curiosity", "archivist", -0.4),  # exploration ↔ conservation trade-off
    ("coherence", "analyst", +1.0),
    ("coherence", "skeptic", +0.6),
    ("coherence", "explorer", -0.3),
    ("stability", "archivist", +1.0),
    ("stability", "explorer", -0.5),
    ("competence", "planner", +1.0),
    ("competence", "analyst", +0.4),
    ("compression", "analyst", +0.8),
    ("compression", "planner", +0.4),
]

# Neutral surprise, for affect and plasticity only: learning gets None instead.
_NEUTRAL_ERROR = 0.5

# Minimum workspace competition score for an item to become an identity belief.
_BELIEF_PROMOTION_THRESHOLD: float = 0.8
# Jaccard token overlap above which a candidate belief is considered a duplicate.
_BELIEF_DUPLICATE_SIMILARITY: float = 0.6


def _extract_user_name(text: str) -> str | None:
    """Return the user's name if they introduce themselves, else None."""
    for pattern in _NAME_PATTERNS:
        match = pattern.search(text)
        if match and match.group(1).lower() not in _NAME_BLACKLIST:
            return match.group(1).strip().capitalize()
    return None


def _is_similar_belief(content: str, existing: list[IdentityBelief]) -> bool:
    """True if *content* substantially restates an already-held belief.

    Jaccard overlap on lowercased word sets: cheap enough to run on every interaction and
    sufficient to stop the workspace from re-promoting the same thought turn after turn.
    """
    tokens = set(content.lower().split())
    if not tokens:
        return True  # nothing to add
    for belief in existing:
        other = set(belief.content.lower().split())
        if other and len(tokens & other) / len(tokens | other) >= _BELIEF_DUPLICATE_SIMILARITY:
            return True
    return False


def _cosine_distance(a: list[float], b: list[float]) -> float | None:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return 1.0 - dot / norm if norm else None


async def compute_prediction_error(prediction: str, response: str) -> float | None:
    """How far the answer was from ECHO's forecast of it: 0 = as expected, 1 = unrelated.

    Compares meaning, not words: a forecast ("a warm explanation of X") shares almost no
    tokens with the text it correctly anticipates. None when it cannot be measured.
    """
    if not prediction or not response:
        return None
    vectors = await embeddings.embed([prediction, response])
    if len(vectors) != 2:
        return None
    distance = _cosine_distance(vectors[0], vectors[1])
    return None if distance is None else round(min(1.0, max(0.0, distance)), 4)


def _identity_drift(previous: dict[str, float], current: dict[str, float]) -> float:
    """Cosine distance between two agent_weights vectors: 0 = identical, 1 = orthogonal."""
    keys = sorted(set(current) | set(previous))
    distance = _cosine_distance(
        [previous.get(k, 0.0) for k in keys], [current.get(k, 0.0) for k in keys]
    )
    return distance or 0.0


@dataclass
class _Learning:
    """Values passed from one step to the next, with usable defaults if one fails."""

    turn: Turn
    error: float | None = None
    scores: dict[str, float] = field(default_factory=lambda: dict.fromkeys(_DRIVES, 0.5))
    drive_deltas: dict[str, float] = field(default_factory=dict)
    memory: MemoryEntry | None = None


class PostInteraction:
    """Stores the exchange and updates everything that learns from it."""

    def __init__(self, pipeline: CognitivePipeline) -> None:
        self._p = pipeline
        self._weights_snapshot: dict[str, float] = {}
        self._lock = asyncio.Lock()  # quick messages must not interleave their updates

    async def run(self, turn: Turn) -> None:
        """Run every step for *turn*, then save its metrics and complete its trace."""
        async with self._lock:
            await self._run_steps(turn)

    async def _run_steps(self, turn: Turn) -> None:
        track(turn.metrics)
        state = _Learning(turn)

        steps: list[Callable[[_Learning], Awaitable[None]]] = [
            self._store_memory,
            self._extract_facts,
            self._note_correction,
            self._yield_to_user,
            self._measure_prediction,
            self._score_drives,
            self._adjust_agent_weights,
            self._learn,
            self._update_drive_dynamics,
            self._update_affect,
            self._weigh_memory,
            self._link_memory,
            self._mirror_to_telegram,
            self._queue_background_work,
            self._reinforce_stimulus,
            self._promote_belief,
            self._remember_user_name,
            self._reflect,
        ]
        for step in steps:
            try:
                await step(state)
            except Exception:  # noqa: BLE001 — isolate the step, never hide it
                name = step.__name__.strip("_")
                turn.trace.setdefault("failed_steps", []).append(name)
                logger.exception("Post-interaction step '%s' failed", name)

        track(None)
        await turn.metrics.save()
        meta = self._p.meta_state
        turn.trace.update({
            "drive_scores": {k: round(v, 3) for k, v in state.scores.items()},
            "prediction_error": turn.metrics.prediction_error,
            "identity_drift": round(self._p._last_drift, 3),
            "valence_after": round(meta.emotional_valence, 3),
            "arousal_after": round(meta.arousal, 3),
            "response_length": len(turn.response),
            "post_interact_complete": True,
        })

    async def _note_correction(self, s: _Learning) -> None:
        """The user says the previous answer was wrong: evidence for ECHO's own agenda."""
        from echo.evolution import store  # noqa: PLC0415
        from echo.evolution.agenda import is_correction  # noqa: PLC0415

        history = s.turn.history
        if len(history) < 2 or not is_correction(s.turn.user_input):
            return
        await store.signal("correction", f"correction:{s.turn.id}", (
            f"Domanda: {history[-2]['content'][:400]}\nRisposta: {history[-1]['content'][:600]}\n"
            f"Correzione dell'utente: {s.turn.user_input[:400]}"
        ))

    async def _yield_to_user(self, _s: _Learning) -> None:
        """A follow-up message may already be generating: let it have the backend."""
        await wait_if_generating()

    # ── Prediction ────────────────────────────────────────────────────────────

    async def _measure_prediction(self, s: _Learning) -> None:
        if s.turn.prediction is None:
            return
        prediction = await s.turn.prediction
        s.turn.trace["self_prediction"] = prediction
        error = await compute_prediction_error(prediction, s.turn.response)
        if error is None:
            return
        s.error = error
        s.turn.metrics.prediction_error = error
        logger.info("Self-prediction error: %.3f (0 = as expected, 1 = unrelated)", error)

    # ── Memory ────────────────────────────────────────────────────────────────

    async def _store_memory(self, s: _Learning) -> None:
        """Store the exchange before any LLM call, so nothing later can lose it."""
        entry = MemoryEntry(
            content=f"User: {s.turn.user_input}\nECHO: {s.turn.response}",
            source_agent="pipeline",
        )
        s.memory = await self._p.episodic.store(entry)

    async def _extract_facts(self, s: _Learning) -> None:
        """Hand the exchange to MemKernel, which reads it a little later on its own thread."""
        if s.memory is not None:
            await kernel_memory.remember(
                s.turn.user_input, s.turn.response, s.memory.created_at, s.turn.tool_results[:3]
            )

    async def _weigh_memory(self, s: _Learning) -> None:
        """Set the salience of the stored exchange from drives and emotional state."""
        if s.memory is None:
            return
        meta = self._p.meta_state
        emotion = 0.5 * abs(meta.emotional_valence) + 0.5 * meta.drives.weighted_sum(s.scores)
        s.memory.importance = s.scores["competence"]
        s.memory.novelty = s.scores["curiosity"]
        s.memory.self_relevance = s.scores["coherence"]
        s.memory.emotional_weight = min(1.0, max(0.1, emotion))
        await self._p.episodic.update_salience(s.memory)

    async def _link_memory(self, s: _Learning) -> None:
        """NEW-3: temporal causal link, from this memory to the previous one."""
        if s.memory is None:
            return
        recent = await self._p.episodic.get_recent(n=2)
        previous = next((m for m in recent if m.id != s.memory.id), None)
        if previous is not None:
            await self._p.episodic.add_causal_link(s.memory.id, previous.id)

    # ── Drives and affect ─────────────────────────────────────────────────────

    async def _score_drives(self, s: _Learning) -> None:
        """Ask the LLM every ``drive_scoring_interval`` turns, else relax toward neutral."""
        meta = self._p.meta_state
        s.scores = {k: getattr(meta.drives, k) * 0.97 + 0.5 * 0.03 for k in _DRIVES}
        if self._p._interaction_count % settings.drive_scoring_interval == 0:
            s.scores |= await score_interaction(s.turn.user_input, s.turn.response, meta)

    async def _adjust_agent_weights(self, s: _Learning) -> None:
        """Boost the agents whose specialty matches the current drives."""
        tracker = self._p.meta_tracker
        for drive, agent, direction in _DRIVE_AGENT_MAP:
            tracker.update_agent_weight(
                agent, (s.scores[drive] - 0.5) * direction * _AGENT_WEIGHT_LR
            )
        # social_self follows emotional valence directly
        tracker.update_agent_weight(
            "social_self", self._p.meta_state.emotional_valence * 0.5 * _AGENT_WEIGHT_LR
        )

    async def _learn(self, s: _Learning) -> None:
        """MODULE-16: personalisation, predictor, meta-learning."""
        meta = self._p.meta_state
        learning = self._p.learning
        await learning.observe(
            response=s.turn.response,
            user_input=s.turn.user_input,
            novelty_score=s.scores["curiosity"],
            curiosity=meta.drives.curiosity,
            coherence=meta.drives.coherence,
            emotional_valence=meta.emotional_valence,
            identity_drift=self._p._last_drift,
            memory_count=len(s.turn.memories),
            prediction_error=s.error,
        )

    async def _update_drive_dynamics(self, s: _Learning) -> None:
        """MODULE-4: momentum, conflicts and the goals they suggest."""
        from echo.motivation.adaptive_drives import adaptive_drives  # noqa: PLC0415

        meta = self._p.meta_state
        # NEW-2: attractor deltas scaled by drive weight, applied by the last step
        s.drive_deltas = {
            k: (v - getattr(meta.drives, k)) * _DRIVE_ATTRACTION
            * (meta.drives.weights.get(k, 0.2) / 0.2)
            for k, v in s.scores.items()
            if k in _DRIVES
        }
        dynamics = await adaptive_drives.update(
            drive_scores=s.scores,
            current_drives=meta.drives,
            interaction_count=self._p._interaction_count,
        )
        if dynamics["momentum_deltas"]:
            self._p.meta_tracker.update_drives(dynamics["momentum_deltas"])
        memories = s.turn.memories
        quality = sum(m.salience for m in memories) / len(memories) if memories else 0.5
        for conflict in dynamics.get("conflicts_resolved", []):
            winner, found, _ = conflict.partition(" wins over ")
            if found:
                adaptive_drives.record_conflict_outcome(winner.strip(), quality)
        await adaptive_drives.persist()

    async def _update_affect(self, s: _Learning) -> None:
        """NEW-6: valence follows the drives, arousal follows surprise."""
        meta = self._p.meta_state
        valence = (
            s.scores["coherence"] + s.scores["competence"] - s.scores["stability"] * 0.3
        ) / 2.0 - 0.5
        self._p.meta_tracker.update_valence((valence - meta.emotional_valence) * 0.15)
        activation = sum(s.scores.values()) / len(s.scores)
        surprise = _NEUTRAL_ERROR if s.error is None else s.error
        arousal = 0.3 + 0.5 * surprise + 0.2 * activation
        self._p.meta_tracker.update_arousal((arousal - meta.arousal) * 0.10)

    # ── Side effects ──────────────────────────────────────────────────────────

    async def _mirror_to_telegram(self, s: _Learning) -> None:
        """Copy web chat answers to Telegram. Telegram's own turns are already there."""
        if s.turn.source != "web" or not settings.telegram_enabled:
            return
        from echo.integrations.telegram_send import broadcast  # noqa: PLC0415

        question = s.turn.user_input
        label = f"💬 [{question[:60]}{'…' if len(question) > 60 else ''}]\n\n"
        self._p.spawn(broadcast(s.turn.response, prefix=label))

    async def _queue_background_work(self, s: _Learning) -> None:
        """Queue interest and wiki extraction: one batched LLM call while ECHO is idle."""
        if len(s.turn.user_input) < settings.wiki_update_min_chars:
            return
        from echo.curiosity.interest_profile import interest_profile  # noqa: PLC0415
        from echo.memory.wiki import wiki  # noqa: PLC0415

        interest_profile.queue_interaction(s.turn.user_input, s.turn.response)
        wiki.queue_interaction(s.turn.user_input, s.turn.response)

    async def _reinforce_stimulus(self, s: _Learning) -> None:
        """Implicit positive feedback when a curiosity finding met a relevant exchange."""
        if s.turn.stimulus_id and s.scores["coherence"] > 0.7:
            from echo.curiosity.stimulus_queue import stimulus_queue  # noqa: PLC0415

            await stimulus_queue.record_feedback(s.turn.stimulus_id, score=0.8)

    # ── Identity ──────────────────────────────────────────────────────────────

    async def _promote_belief(self, _s: _Learning) -> None:
        """NEW-4: turn the most competitive workspace item into a weak belief.

        The bar is deliberately high: a lower one grew the graph by thousands of
        near-duplicates, which slows coherence scoring (O(n²)) and dilutes the rest.
        """
        candidates = [
            item for item in self._p.workspace.snapshot.items[:3]
            if item.competition_score > _BELIEF_PROMOTION_THRESHOLD
            and item.source_agent not in ("archivist", "self_model")
            and len(item.content.strip()) > 20
        ]
        if not candidates:
            return
        content = max(candidates, key=lambda i: i.competition_score).content[:200]
        if not _is_similar_belief(content, self._p.identity_graph.all_beliefs()):
            await self._p.identity_graph.add_belief(
                IdentityBelief(content=content, confidence=0.25, tags=["workspace"])
            )

    async def _remember_user_name(self, s: _Learning) -> None:
        """Store the user's name, replacing any other name held so far."""
        name = _extract_user_name(s.turn.user_input)
        if not name:
            return
        from echo.memory.semantic import SemanticRow  # noqa: PLC0415

        fact = f"The user's name is {name}."
        async with get_session_factory()() as session:
            held = (
                await session.execute(
                    select(SemanticRow).where(SemanticRow.content.like("The user's name is %"))
                )
            ).scalars().all()
        for row in held:
            if row.content != fact:
                await self._p.semantic.delete(str(row.id))
        await self._p.semantic.store(content=fact, tags=["user_identity", "name"], salience=0.95)

    async def _reflect(self, s: _Learning) -> None:
        """Apply drive deltas, and every ``reflection_trigger_interval`` turns reflect."""
        p = self._p
        p._interaction_count += 1
        await runtime_state.save("interaction_count", p._interaction_count)
        deltas = dict(s.drive_deltas)
        try:
            if p._interaction_count % settings.reflection_trigger_interval != 0:
                return
            reflection = await p.reflection.reflect(
                s.turn.id, s.turn.user_input, s.turn.response, p.meta_state,
                workspace_summary=s.turn.workspace_summary,
            )
            for name, value in reflection.drive_adjustments.items():
                deltas[name] = deltas.get(name, 0.0) + value
        finally:
            # Also when reflection fails: the drives must stay live.
            p.meta_tracker.update_drives(deltas)
            await p.meta_tracker.save()

        p.recent_insights.extend(reflection.insights)
        # IM-11: surprise ↑ → learning ↑
        p.plasticity.apply(
            p.meta_state, reflection.insights,
            prediction_error=_NEUTRAL_ERROR if s.error is None else s.error,
        )
        await self._check_drift()
        await p.meta_tracker.save()
        await bus.publish(CognitiveEvent(
            topic=EventTopic.REFLECTION_COMPLETE,
            payload={
                "interaction_id": s.turn.id,
                "insights": reflection.insights,
                "new_beliefs": len(reflection.new_beliefs),
                "prediction_error": s.turn.metrics.prediction_error,
                "emotional_valence": round(p.meta_state.emotional_valence, 3),
                "arousal": round(p.meta_state.arousal, 3),
            },
        ))

        from echo.self_model.metacognition import metacognitive_model  # noqa: PLC0415

        await metacognitive_model.update_from_reflection(reflection.insights)
        await metacognitive_model.save_if_dirty()

    async def _check_drift(self) -> None:
        """NEW-5: how much the agent weights moved since the previous reflection."""
        weights = dict(self._p.meta_state.agent_weights)
        if self._weights_snapshot:
            drift = _identity_drift(self._weights_snapshot, weights)
            self._p._last_drift = drift
            if drift > 0.15:
                logger.info("Identity drift detected: %.3f", drift)
                await bus.publish(CognitiveEvent(
                    topic=EventTopic.META_STATE_UPDATE,
                    payload={
                        "type": "identity_drift",
                        "drift": round(drift, 4),
                        "interaction_count": self._p._interaction_count,
                    },
                ))
        self._weights_snapshot = weights
