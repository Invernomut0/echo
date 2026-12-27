"""ECHO's own work reaches somewhere: research it asks for, goals with attempts, a journal."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from echo.core import runtime_state
from echo.core.types import IdentityBelief, MemoryEntry, MetaState
from echo.curiosity import engine as curiosity
from echo.curiosity import tools as curiosity_tools
from echo.memory.goals import goal_store
from echo.self_model import growth_journal


async def test_research_requests_are_queued_once_and_dropped_when_done(db):
    assert await curiosity.request_topic("  spiking   neural networks ", "why not") == 1
    assert await curiosity.request_topic("Spiking neural networks") == 1
    assert [q["topic"] for q in await curiosity.requested_topics()] == ["spiking neural networks"]
    await curiosity._drop_requests(["spiking neural networks"])
    assert await curiosity.requested_topics() == []


async def test_a_goal_set_in_chat_has_questions_and_a_first_search(db):
    bad = json.loads(await curiosity_tools._create_goal({"title": "X", "questions": ["solo una"]}))
    assert not bad["ok"]
    made = json.loads(await curiosity_tools._create_goal({
        "title": "Capire LoRA", "questions": ["Che cos'è?", "Quanta memoria serve?"], "first_search": "LoRA memory",
    }))
    assert made["ok"]
    goal = (await goal_store.list_active())[0]
    assert goal["tags"] == ["curiosity"] and len(goal["metric"]["questions"]) == 2
    assert (await runtime_state.load(curiosity._FIRST_SEARCH_KEY))[goal["id"]] == "LoRA memory"
    listed = json.loads(await curiosity_tools._list({}))
    assert listed["goals"][0]["title"] == "Capire LoRA"


async def test_activity_survives_a_restart(db, monkeypatch):
    monkeypatch.setattr(curiosity, "_activity_log", [{"status": "completed", "started_at": "x"}, {"status": "running"}])
    await curiosity._persist_activity()
    monkeypatch.setattr(curiosity, "_activity_log", [])
    await curiosity.restore_activity()
    assert curiosity._activity_log == [{"status": "completed", "started_at": "x"}]


async def test_evolution_works_first_on_the_problems_it_made_goals_of(db):
    from echo.evolution.agenda import Opportunity
    from echo.evolution.engine import Evolution

    await goal_store.create("Ragionare meglio", tags=["evolution", "area:eval:reasoning"], metric={"type": "eval"})
    items = [Opportunity("idea:x", "x", "", 0.9, "competence", ("params",), score=0.9),
             Opportunity("eval:reasoning", "r", "", 0.5, "competence", ("params",), score=0.5)]
    evo = Evolution()
    assert [i.area for i in await evo._goals_first(items)] == ["eval:reasoning", "idea:x"]

    await evo._start_on_goal("t1", "eval:reasoning", "Prova uno")
    goal = (await goal_store.list_active())[0]
    assert [(a["description"], a["status"]) for a in goal["actions"]] == [("Prova: Prova uno", "pending")]
    row = SimpleNamespace(id="t1", area="eval:reasoning", title="Prova uno", status="rejected", reason="Non migliora")
    await evo._note_on_goal(row)
    goal = (await goal_store.list_active())[0]
    assert [(a["status"], a["result"]) for a in goal["actions"]] == [("failed", "Non migliora")]


def _pipeline(episodes, beliefs=()):
    async def get_recent(n=1):
        return list(episodes)
    return SimpleNamespace(
        episodic=SimpleNamespace(get_recent=get_recent),
        identity_graph=SimpleNamespace(all_beliefs=lambda: list(beliefs)),
        meta_state=MetaState(),
    )


async def test_the_journal_writes_only_when_something_happened(db, monkeypatch, tmp_path):
    path = tmp_path / "self_growth.md"
    monkeypatch.setattr(growth_journal, "PATH", path)
    asked = []

    async def chat(messages, **_):
        asked.append(messages[0]["content"])
        return "```\n## 2026-12-27 — Prima voce\nHo parlato con Lorenzo.\n**Cosa ho capito:** poco.\n```"

    from echo.core import llm_client
    monkeypatch.setattr(llm_client.llm, "chat", chat)

    old = MemoryEntry(content="vecchio", created_at=datetime.now(UTC) - timedelta(days=5))
    assert not (await growth_journal.write_entry(_pipeline([old])))["written"]
    assert not asked

    new = MemoryEntry(content="User: ciao ECHO, disegnami")
    belief = IdentityBelief(content="Disegno per capirmi", confidence=0.7)
    done = await growth_journal.write_entry(_pipeline([new, old], [belief]))
    assert done["written"] and done["entry"].startswith("## 2026-12-27 — Prima voce")
    assert "disegnami" in asked[0] and "Disegno per capirmi" in asked[0] and "vecchio" not in asked[0]
    assert path.read_text().count("## 2026-12-27") == 1
    # The next entry starts where this one ended.
    assert not (await growth_journal.write_entry(_pipeline([new])))["written"]

