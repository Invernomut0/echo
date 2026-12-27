"""A whole interaction with a scripted model: both entry points, learning, metrics."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text

from echo.agents import orchestrator as orch
from echo.core import embeddings as emb
from echo.core import pipeline as pl
from echo.core import post_interaction as post
from echo.core import turn_metrics
from echo.core.config import settings
from echo.core.db import _get_engine, migrate
from echo.core.llm_client import llm
from echo.core.types import MemoryEntry, MetaState, ReflectionResult
from echo.memory.episodic import EpisodicMemoryStore
from echo.memory.reindex import reindex_vectors
from echo.memory.wiki import WikiStore


def _vector(text: str) -> list[float]:
    """Bag-of-letters: same words → same direction."""
    return [float(text.lower().count(c)) + 0.01 for c in "abcdefghijklmnopqrstuvwxyz"]


@pytest.fixture
def backends(monkeypatch, tmp_path):
    """Two fake embedding backends; ``up`` says which ones answer."""
    up = {"one": True, "two": True}
    calls: list[str] = []

    def backend(name):
        async def call(texts):
            calls.append(name)
            if not up[name]:
                raise ConnectionError(name)
            return [_vector(t) for t in texts]
        return call

    service = emb.embeddings
    monkeypatch.setattr(service, "backends", lambda: {n: backend(n) for n in up})
    monkeypatch.setattr(service, "_pin_path", lambda: tmp_path / "pin.json")
    service.reset()
    yield up, calls
    service.reset()


@pytest.fixture
def pipeline(db, backends, monkeypatch, tmp_path):
    wiki = WikiStore(tmp_path / "wiki")
    wiki.startup()
    monkeypatch.setattr("echo.memory.wiki.wiki", wiki)
    prompts: list[str] = []

    async def stream(messages, **_):
        prompts.append(messages[-1]["content"])
        yield {"_status": "tool"}
        yield "Parigi "
        yield "è la capitale."

    async def chat(messages, **_):
        return "una risposta su Parigi capitale"

    async def reflect(*_args, **_kwargs):
        return ReflectionResult(interaction_id="x", insights=["Imparo"],
                                drive_adjustments={"curiosity": 0.1})

    async def score(*_):
        return dict.fromkeys(post._DRIVES, 0.9)

    monkeypatch.setattr(llm, "stream_chat_with_tools", stream)
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(post, "score_interaction", score)
    p = pl.CognitivePipeline()
    monkeypatch.setattr(p.reflection, "reflect", reflect)
    p.prompts = prompts
    p.wiki = wiki
    return p


async def _settle(p):
    while p._pending_tasks:
        await asyncio.gather(*p._pending_tasks)


async def _rows():
    return (await turn_metrics.summary(1))["turns"]


async def test_stream_answers_then_learns(pipeline):
    out = [i async for i in pipeline.stream_interact("Qual è la capitale della Francia?")]
    assert "".join(i for i in out if isinstance(i, str)) == "Parigi è la capitale."
    assert all("_agents" not in i for i in out if isinstance(i, dict))
    recall = [i["_step"] for i in out if isinstance(i, dict) and "_step" in i]
    assert [(s["kind"], s["state"]) for s in recall] == [("memory", "running"), ("memory", "done")]
    # The thumbs in the chat work at once, and learning does not erase the vote.
    assert await turn_metrics.rate(pipeline.last_turn.id, 1)
    await _settle(pipeline)
    assert (await _rows())[0]["rating"] == 1

    turn = pipeline.last_turn
    assert turn.trace["post_interact_complete"] and turn.trace["failed_steps"] == []
    memory = (await pipeline.episodic.get_recent(1))[0]
    assert "capitale della Francia" in memory.content
    assert memory.importance == 0.9 and memory.salience > 0.5
    assert (await _rows())[0]["agents"] == []
    assert not pipeline._interact_lock.locked()


async def test_interact_uses_the_same_path(pipeline):
    record = await pipeline.interact("Qual è la capitale della Francia?", source="telegram")
    assert record.assistant_response == "Parigi è la capitale."
    assert (await _rows())[0]["source"] == "telegram"


async def test_only_web_turns_are_mirrored_to_telegram(pipeline, monkeypatch):
    sent = []

    async def broadcast(text, *, prefix=""):
        sent.append(text)

    monkeypatch.setattr("echo.integrations.telegram_send.broadcast", broadcast)
    monkeypatch.setattr(settings, "telegram_enabled", True)
    await pipeline.interact("ciao", source="telegram")
    await _settle(pipeline)
    assert sent == []
    async for _ in pipeline.stream_interact("ciao"):
        pass
    await _settle(pipeline)
    assert len(sent) == 1


async def test_failing_step_does_not_stop_the_others(pipeline, monkeypatch):
    async def broken(**_):
        raise ValueError("boom")

    monkeypatch.setattr(pipeline.learning, "observe", broken)
    await pipeline.interact("Mi chiamo Lorenzo")
    trace = pipeline.last_turn.trace
    assert trace["failed_steps"] == ["learn"] and trace["post_interact_complete"]
    assert pipeline._interaction_count == 1
    assert any("Lorenzo" in m.content for m in await pipeline.semantic.get_all())


async def test_prediction_is_measured_on_reflection_turns_only(pipeline, monkeypatch):
    monkeypatch.setattr(settings, "reflection_trigger_interval", 3)
    monkeypatch.setattr(settings, "self_prediction_interval", 3)
    for _ in range(3):
        await pipeline.interact("Qual è la capitale della Francia?")
    errors = [t["prediction_error"] for t in await _rows()]
    assert errors[:2] == [None, None]
    assert 0 <= errors[2] < 0.5
    assert list(pipeline.recent_insights) == ["Imparo"]
    assert all("Self-Prediction" not in p for p in pipeline.prompts)


async def test_stopping_releases_the_pipeline_and_stores_nothing(pipeline):
    stream = pipeline.stream_interact("Qual è la capitale della Francia?")
    async for item in stream:
        if isinstance(item, str):
            break
    await stream.aclose()
    assert not pipeline._interact_lock.locked()
    assert await pipeline.episodic.acount() == 0


@pytest.mark.parametrize(("reply", "message"), [([], "vuota"), (["User Safety: ok"], "bloccato")])
async def test_unusable_answers_are_errors(pipeline, monkeypatch, reply, message):
    async def stream(*_a, **_k):
        for part in reply:
            yield part

    monkeypatch.setattr(llm, "stream_chat_with_tools", stream)
    with pytest.raises(RuntimeError, match=message):
        await pipeline.interact("domanda")
    summary = await turn_metrics.summary(1)
    assert summary["current"]["failed"] == 1
    assert await pipeline.episodic.acount() == 0


async def test_metrics_summary_and_rating(pipeline):
    record = await pipeline.interact("Qual è la capitale della Francia?")
    assert await turn_metrics.rate(record.id, 1)
    assert not await turn_metrics.rate("missing", 1)
    current = (await turn_metrics.summary(7))["current"]
    assert current["interactions"] == 1 and current["positive_rate"] == 1.0


# ── Routing ───────────────────────────────────────────────────────────────────


def test_agents_only_deliberate_on_complex_requests(monkeypatch):
    state = MetaState()
    monkeypatch.setattr(settings, "agent_routing", "auto")
    assert orch._plan_agents("Qual è la capitale della Francia?", state) == frozenset()
    mixed = "Fammi un piano per il progetto e spiega perché è davvero la scelta giusta"
    assert 1 < len(orch._plan_agents(mixed, state)) <= 3
    state.agent_weights["planner"] = 1.9
    long = orch._plan_agents("parola " * 60, state)
    assert len(long) == 3 and "planner" in long
    monkeypatch.setattr(settings, "agent_routing", "off")
    assert orch._plan_agents(mixed, state) == frozenset()


class _Agent:
    routing_weight = 1.0

    def __init__(self, action):
        self.process = action


async def _consult(agents):
    o = orch.Orchestrator()
    o._agents = {orch.AgentRole(k): _Agent(v) for k, v in agents.items()}
    outputs: dict[str, str] = {}
    return o._run_agents_bounded("x", None, MetaState(), None, frozenset(agents), outputs), outputs


async def test_agents_report_as_they_work(monkeypatch):
    async def fine(*_):
        orch.agent_thinking.get().append("ragiono")
        return "un parere"

    async def broken(*_):
        raise ValueError("boom")

    events, outputs = await _consult({"analyst": fine, "skeptic": broken})
    steps = [e["_step"] async for e in events]
    ends = {s["name"]: s for s in steps if s["state"] != "running"}
    assert len(steps) == 4
    assert outputs == {"analyst": "un parere", "skeptic": ""}
    assert (ends["analyst"]["state"], ends["analyst"]["thinking"]) == ("done", "ragiono")
    assert (ends["skeptic"]["state"], ends["skeptic"]["result"]) == ("failed", "boom")
    assert ends["skeptic"]["thinking"] == ""  # each agent only has its own
    assert orch.agent_thinking.get() is None


async def test_stopping_cancels_the_agents():
    cancelled = asyncio.Event()

    async def slow(*_):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    events, _ = await _consult({"analyst": slow})
    assert (await anext(events))["_step"]["state"] == "running"
    await asyncio.sleep(0)
    await events.aclose()
    await asyncio.wait_for(cancelled.wait(), 1)


# ── Embeddings ────────────────────────────────────────────────────────────────


async def test_backend_is_pinned_and_never_mixed(backends):
    up, calls = backends
    up["one"] = False
    assert await emb.embeddings.embed(["ciao"])
    assert emb.embeddings.pinned == "two"
    up.update(one=True, two=False)
    emb.embeddings.reset()  # as after a restart
    calls.clear()
    assert await emb.embeddings.embed(["ciao"]) == []
    assert calls == ["two"]
    assert await emb.embeddings.embed(["ciao"]) == []
    assert calls == ["two"]  # left alone for a while


async def test_reindex_switches_backend(db, backends):
    up, _ = backends
    store = EpisodicMemoryStore()
    await store.store(MemoryEntry(content="il gatto dorme"))
    up["one"] = False
    emb.embeddings.reset()
    assert emb.embeddings.pinned == "one"
    result = await reindex_vectors()
    assert result == {"backend": "two",
                      "embedded": {"semantic": 0, "autobiographical": 0, "episodic": 1}}
    assert [m.content for m in await store.retrieve_similar("il gatto dorme")] == ["il gatto dorme"]


async def test_prediction_error_compares_meaning(backends):
    assert await post.compute_prediction_error("abc", "abc") == 0
    assert await post.compute_prediction_error("", "abc") is None


# ── Wiki and database ─────────────────────────────────────────────────────────


def test_wiki_prompt_stays_small(tmp_path):
    wiki = WikiStore(tmp_path)
    wiki.startup()
    for i in range(200):
        wiki._write_page("concepts", f"p{i}", f"che di pagina {i} " + "x" * 500)
        wiki._update_index(f"p{i}", f"Pagina {i}", "concepts", [], "Un riassunto " * 8)
    wiki._write_page("concepts", "plasticita", "La plasticità adatta i pesi.")
    wiki._update_index("plasticita", "Plasticità", "concepts", [], "Pesi degli agenti")
    blocks, hits = wiki.prompt_context("che cosa è la plasticità?")
    assert hits >= 1 and "Plasticità" in blocks[1]
    assert sum(map(len, blocks)) < 3500
    assert wiki.prompt_context("che di")[1] == 0


async def test_old_database_is_migrated_once(db):
    engine = _get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE episodic_memories DROP COLUMN has_vector"))
        await conn.execute(text("PRAGMA user_version = 0"))
    assert await migrate(engine) == 1
    assert await migrate(engine) == 0
    assert await EpisodicMemoryStore().acount() == 0
