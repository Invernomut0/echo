"""Learning uses what was measured, and what ECHO has in mind reaches the answer."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from echo.agents.orchestrator import _render_synthesis
from echo.consolidation.weight_evolution import WeightEvolution, credit
from echo.core import runtime_state, turn_metrics
from echo.core.config import settings
from echo.core.types import MetaState
from echo.learning.engine import LearningEngine
from echo.learning.growth_tracker import GrowthTracker
from echo.learning.self_evaluation import self_evaluation
from echo.motivation.adaptive_drives import AdaptiveDriveEngine


def turn(agents='["analyst"]', rating=None, error=None):
    return SimpleNamespace(agents=agents, rating=rating, error=error)


def test_agent_weights_move_only_on_evidence():
    assert WeightEvolution().evolve({}, credit([turn() for _ in range(20)])) == {}
    turns = [turn('["analyst"]', 1)] * 4 + [turn('["explorer"]', -1)] * 4
    credits = credit(turns)
    assert credits == {"analyst": 1.0, "explorer": -1.0}
    weights = {"analyst": 1.0, "explorer": 1.0, "skeptic": 1.0}
    for _ in range(40):
        for agent, delta in WeightEvolution().evolve(weights, credits).items():
            weights[agent] += delta
    assert weights["analyst"] > 1.0 > weights["explorer"] and weights["skeptic"] == 1.0


async def test_a_missing_prediction_is_not_learned_from(db):
    learning = LearningEngine()
    learning.growth = GrowthTracker()
    seen = learning.meta._n
    common = {
        "response": "r", "user_input": "u", "novelty_score": 0.5, "curiosity": 0.5,
        "coherence": 0.5, "emotional_valence": 0.0, "identity_drift": 0.0, "memory_count": 0,
    }
    await learning.observe(**common)
    assert learning.meta._n == seen and not learning.growth._prediction_errors
    await learning.observe(**common, prediction_error=0.3)
    assert learning.meta._n == seen + 1 and list(learning.growth._prediction_errors) == [0.3]


async def test_counters_survive_a_restart(db):
    growth = GrowthTracker()
    growth.observe(0.4, 0.5, {"curiosity": 0.5})
    await growth.persist()
    again = GrowthTracker()
    await again.startup()
    assert again._n == 1 and list(again._prediction_errors) == [0.4]

    drives = AdaptiveDriveEngine()
    drives._states["curiosity"].consecutive_high = 4
    await drives.persist()
    fresh = AdaptiveDriveEngine()
    await fresh.startup()
    assert fresh._states["curiosity"].consecutive_high == 4

    assert await runtime_state.seconds_since("never") == float("inf")
    await runtime_state.mark("now")
    assert await runtime_state.seconds_since("now") < 5


async def test_votes_teach_and_leave_evidence(db, monkeypatch):
    from echo.api.server import app
    from echo.evolution import store

    monkeypatch.setattr(settings, "api_token", "")
    metrics = turn_metrics.TurnMetrics("i1", "web", "m", question="Perché?", answer="Perché sì.")
    await metrics.save()
    before = self_evaluation._engagement_score
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1))
    assert client.post("/api/metrics/i1/feedback", json={"rating": -1}).status_code == 200
    assert self_evaluation._engagement_score < before
    [signal] = await store.signals(eng_day())
    assert signal.kind == "rating" and "Perché sì." in signal.detail
    assert client.post("/api/metrics/i1/feedback", json={"rating": None}).status_code == 200
    assert not await store.signals(eng_day())
    assert client.post("/api/metrics/none/feedback", json={"rating": 1}).status_code == 404


def eng_day():
    from datetime import timedelta

    return timedelta(days=1)


def test_drives_and_goals_reach_the_answer_without_agents(monkeypatch):
    context = {"in_mind": ["[My current goal] capire il sonno", "secondo", "terzo", "quarto"]}
    prompt = _render_synthesis("ciao", context, "")
    assert "capire il sonno" in prompt and "terzo" in prompt and "quarto" not in prompt
    monkeypatch.setattr(settings, "workspace_in_answer", 0)
    assert "capire il sonno" not in _render_synthesis("ciao", context, "")


@pytest.mark.parametrize(("value", "words"), [(0.9, "Curiosity HIGH"), (0.1, "Curiosity LOW")])
def test_extreme_drives_speak_at_the_start_of_a_turn(value, words):
    state = MetaState()
    state.drives.curiosity = value
    assert any(words in text for text, _ in AdaptiveDriveEngine().behaviors(state.drives))


async def test_reflection_task_uses_the_prompt_it_was_given():
    from echo.cron.executor import _exec_reflection

    asked = []

    async def reflect(**kwargs):
        asked.append(kwargs["user_input"])
        return SimpleNamespace(insights=[], new_beliefs=[], updated_belief_ids=[])

    async def recent(n):
        return [SimpleNamespace(content="x")]

    pipeline = SimpleNamespace(
        episodic=SimpleNamespace(get_recent=recent), reflection=SimpleNamespace(reflect=reflect),
        meta_state=None, workspace=SimpleNamespace(snapshot=SimpleNamespace(items=[])),
    )
    await _exec_reflection({"prompt": "Rifletti su Lo"}, pipeline)
    assert asked == ["Rifletti su Lo"]


def test_memories_are_found_by_words_without_vectors():
    from echo.core.types import MemoryEntry
    from echo.memory.lexical import rank

    entries = [
        MemoryEntry(content="User: Sono allergica alle noci.\nECHO: Me lo segno."),
        MemoryEntry(content="User: Lavoro come veterinaria a Trieste.\nECHO: Bello."),
        MemoryEntry(content="User: Che tempo fa?\nECHO: Non lo so."),
    ]
    assert rank("Che allergie ho?", entries, 5) == entries[:1]
    assert rank("In quale città lavoro?", entries, 5) == entries[1:2]
    assert rank("Come si chiama mio fratello?", entries, 5) == []


@pytest.mark.parametrize(("text", "name"), [
    ("Ciao, sono Marta", "Marta"), ("mi chiamo marta", "Marta"),
    ("Sono allergica alle noci", None), ("sono stanco", None),
])
def test_names(text, name):
    from echo.core.post_interaction import _extract_user_name

    assert _extract_user_name(text) == name


def test_arxiv_needs_every_word():
    from echo.curiosity.web_search import _arxiv_query

    assert _arxiv_query("sycophancy in language models") == "all:sycophancy AND all:language AND all:models"
    assert _arxiv_query("??") == ""
