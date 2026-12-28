"""Inner heartbeat: ECHO acts on its own, keeps what it did, and says what it is doing."""

from __future__ import annotations

import time

import pytest

from echo.autonomy import agenda, engine, store
from echo.autonomy.engine import AutonomyLoop, parse_report, variety
from echo.core import activity

REPORT = (
    '{"question": "Mi serve un tool per arXiv?", "decision": "Sì, lo scrivo", '
    '"outcome": "Creato arxiv_recent, testato: 3 articoli", "next": "Usarlo per il goal", '
    '"next_in_minutes": 2, "message": ""}'
)


def test_the_report_is_the_last_json_after_the_prose():
    out = parse_report('<think>{"question": "no"}</think>Ho fatto {cose}.\n' + REPORT)
    assert out["question"] == "Mi serve un tool per arXiv?" and out["next_in_minutes"] == 2


def test_without_json_the_text_is_kept_as_the_outcome():
    assert parse_report("Ho riletto i miei appunti.") == {"outcome": "Ho riletto i miei appunti."}


def test_the_status_shows_the_step_that_matters_most_then_idle():
    with activity.doing("acting", "Si chiede che cosa fare"):
        assert activity.current()["state"] == "acting"
        with activity.doing("tool", "echo__pytool_create"):
            now = activity.current()
            assert now["state"] == "tool" and now["also"] == ["acting"] and not now["foreground"]
    idle = activity.current()
    assert idle["state"] == "idle" and idle["since"] is not None


def test_a_tool_inside_an_answer_is_the_persons_and_comes_first():
    with activity.doing("acting"), activity.doing("tool", "echo__pytool_run"):
        with activity.doing("answering", "Ciao"):
            with activity.doing("tool", "fetch__fetch"):
                now = activity.current()
                assert now["state"] == "tool" and now["detail"] == "fetch__fetch" and now["foreground"]
            assert activity.current()["state"] == "answering"


def test_the_areas_are_recognised_from_the_tools():
    assert agenda.areas_of(["echo__pytool_create", "echo__gallery_studio"]) == ["tool", "drawing"]
    assert agenda.areas_of(["echo__journal_write", "echo__memory_consolidate"]) == ["journal", "memories"]
    assert agenda.areas_of(["echo-workspace__echo_read_file"]) == []


def test_variety_counts_declared_areas_and_falls_back_to_the_tools():
    rows = [
        store.BeatRow(status="acted", kind="drawing, journal", actions='[{"tool": "echo__gallery_studio"}]'),
        store.BeatRow(status="acted", kind="CREATE A TOOL", actions='[{"tool": "echo__pytool_create"}]'),
        store.BeatRow(status="rested", kind="", actions="[]"),
    ]
    assert variety(rows) == {"drawing": 1, "journal": 1, "tool": 1}


def test_the_choices_are_cleaned():
    chosen, answers = agenda.parse_choices({
        "chosen": "Drawing, nonsense; journal, drawing",
        "checklist": {"drawing": "sì, galleria vuota", "journal": "", "bogus": "x"},
    })
    assert chosen == ["drawing", "journal"] and answers == {"drawing": "sì, galleria vuota"}
    assert agenda.parse_choices({"chosen": None, "checklist": "no"}) == ([], {})


def test_the_checklist_asks_every_question_with_its_facts():
    out = agenda.render({"drawing": "My gallery is empty"}, {"drawing": 2})
    assert out.count("\n1. ") + out.startswith("1. ") == 1 and "12. [evolve]" in out
    assert "My gallery is empty" in out and "Chosen in my last beats: 2×" in out
    assert "(unavailable)" in out  # a missing fact does not drop the question


class _Episodic:
    def __init__(self):
        self.kept = []

    async def store(self, entry):
        self.kept.append(entry)
        return entry


class _Pipeline:
    def __init__(self):
        self.episodic = _Episodic()


async def test_a_beat_acts_with_tools_and_keeps_what_it_did(db, monkeypatch):
    from echo.core.llm_client import llm
    from echo.initiative.proactive_engine import proactive_echo

    seen = {}

    async def snapshot(_pipeline):
        return {k: "-" for k in ("drives", "recent_memories", "semantic_memories", "active_goals",
                                 "curiosity_findings", "knowledge_gaps")} | {
            "emotional_valence": 0.1, "interaction_count": 3}

    async def chat(messages, **kwargs):
        seen["prompt"] = messages[1]["content"]
        return '<think>…</think>{"checklist": {"tool": "sì, mi manca arXiv", "drawing": "no"}, "chosen": ["tool"], ' \
               '"question": "Mi serve un tool per arXiv?", "decision": "Sì, lo scrivo", "plan": "pytool_create"}'

    async def stream(messages, **kwargs):
        seen["act"] = messages[1]["content"]
        assert activity.current()["state"] == "acting"
        yield {"_step": {"id": "s1", "kind": "tool", "name": "echo__pytool_create", "state": "running", "request": "{}"}}
        yield {"_step": {"id": "s1", "kind": "tool", "name": "echo__pytool_create", "state": "done"}}
        yield "Fatto.\n" + REPORT

    monkeypatch.setattr(proactive_echo, "_snapshot", snapshot)
    monkeypatch.setattr(llm, "stream_chat_with_tools", stream)
    monkeypatch.setattr(llm, "chat", chat)
    loop = AutonomyLoop()
    loop._pipeline = _Pipeline()
    loop.next_beat_at = time.time() + 3600

    row = await loop.beat("manual")

    assert row.status == "acted" and row.question == "Mi serve un tool per arXiv?"
    assert row.kind == "tool"
    assert store.to_dict(row)["checklist"] == {"tool": "sì, mi manca arXiv", "drawing": "no"}
    assert "Plan: pytool_create" in seen["act"] and "Activities: tool" in seen["act"]
    assert store.to_dict(row)["actions"] == [{"tool": "echo__pytool_create", "request": "{}", "failed": False}]
    assert "first heartbeat" in seen["prompt"]
    # The stub pipeline has no cron or consolidation: those facts are missing, the questions are not.
    assert "[journal] Devo aggiornare il mio diario" in seen["prompt"] and "(unavailable)" in seen["prompt"]
    assert "[Battito interiore]" in loop._pipeline.episodic.kept[0].content
    # It asked for 2 minutes; the floor is 5.
    assert 4 * 60 < loop.next_beat_at - time.time() <= 5 * 60
    assert activity.current()["state"] == "idle"

    second = await loop._state()
    assert "arxiv" in second["beats"].lower() and "echo__pytool_create" in second["beats"]
    assert "[tool]" in second["checklist"] and "Chosen in my last beats: 1×" in second["checklist"]


async def test_nothing_chosen_is_rest_and_a_missing_report_is_asked_for(db, monkeypatch):
    from echo.core.llm_client import llm
    from echo.initiative.proactive_engine import proactive_echo

    async def snapshot(_pipeline):
        return {k: "-" for k in ("drives", "recent_memories", "semantic_memories", "active_goals",
                                 "curiosity_findings", "knowledge_gaps")} | {
            "emotional_valence": 0.1, "interaction_count": 3}

    replies = ['{"checklist": {"work": "no"}, "chosen": [], "question": "Riposo?"}']

    async def chat(messages, **kwargs):
        return replies.pop(0)

    async def stream(messages, **kwargs):
        yield {"_step": {"id": "s1", "kind": "tool", "name": "echo__journal_write", "state": "running"}}
        yield {"_step": {"id": "s1", "kind": "tool", "name": "echo__journal_write", "state": "done"}}
        yield "<tool_call><function=echo_read_file>"  # out of rounds, no JSON

    monkeypatch.setattr(proactive_echo, "_snapshot", snapshot)
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(llm, "stream_chat_with_tools", stream)
    loop = AutonomyLoop()
    loop._pipeline = _Pipeline()

    rested = await loop.beat()
    assert rested.status == "rested" and rested.kind == "" and not loop._pipeline.episodic.kept

    replies[:] = ['{"checklist": {"journal": "sì"}, "chosen": ["journal"]}',
                  '{"outcome": "Scritta una voce nel diario", "next": "Rileggerla"}']
    acted = await loop.beat()
    assert acted.kind == "journal" and acted.outcome == "Scritta una voce nel diario"
    assert acted.next_step == "Rileggerla" and not replies


async def test_it_waits_while_someone_is_talking_and_when_switched_off(monkeypatch):
    loop = AutonomyLoop()
    loop.enabled = False
    assert loop._why_not_now() == "spento"
    loop.enabled = True
    monkeypatch.setattr("echo.core.user_activity.seconds_since_interaction", lambda: 10.0)
    assert loop._why_not_now().startswith("conversazione")
    monkeypatch.setattr("echo.core.user_activity.seconds_since_interaction", lambda: float("inf"))
    assert loop._why_not_now() == ""


async def test_one_beat_at_a_time_and_stop_cancels_it(monkeypatch):
    import asyncio

    started = asyncio.Event()

    async def slow_beat(trigger="timer"):
        started.set()
        await asyncio.sleep(30)

    loop = AutonomyLoop()
    loop._pipeline = _Pipeline()
    monkeypatch.setattr(loop, "beat", slow_beat)
    assert loop.trigger()
    await started.wait()
    assert loop.running and not loop.trigger()
    await loop.stop()
    assert not loop.running


def test_echo_may_ask_to_beat_sooner_but_not_too_soon(monkeypatch):
    monkeypatch.setattr(engine.settings, "autonomy_interval_min", 20)
    loop = AutonomyLoop()
    loop.next_beat_at = time.time() + 20 * 60
    loop._follow_up(1)
    assert 4.9 * 60 < loop.next_beat_at - time.time() <= 5 * 60
    later = loop.next_beat_at
    loop._follow_up(60)  # later than planned: ignored
    loop._follow_up("soon")
    assert loop.next_beat_at == later


async def test_echo_can_decide_to_have_its_studio_draw(monkeypatch):
    import json

    from echo.gallery import tools as gallery_tools
    from echo.gallery.studio import studio

    calls = []
    monkeypatch.setattr(studio, "start", lambda kind, theme="", origin="studio": calls.append((kind, theme, origin)) or True)
    ok = json.loads(await gallery_tools._studio({"kind": "self_portrait", "theme": "come mi sento"}))
    assert ok["ok"] and calls == [("self_portrait", "come mi sento", "heartbeat")]
    refused = json.loads(await gallery_tools._studio({"kind": "idea"}))
    assert not refused["ok"] and "theme" in refused["error"]


@pytest.fixture(autouse=True)
def _no_real_autonomy(monkeypatch):
    monkeypatch.setattr(engine.settings, "telegram_enabled", False)


async def test_care_tools_start_in_the_background_once(monkeypatch):
    import asyncio
    import json

    from echo.autonomy import tools as care

    started = asyncio.Event()
    release = asyncio.Event()

    class _Consolidation:
        heartbeat_status = {"running": True}  # the loops are up: it does not mean a cycle is
        cycle_running = False
        last_report = None

        async def trigger_now(self):
            started.set()
            await release.wait()

    class _P:
        consolidation = _Consolidation()

    handlers = care._make_handlers(_P())
    first = json.loads(await handlers["echo__memory_consolidate"]({"depth": "light"}))
    await started.wait()
    second = json.loads(await handlers["echo__memory_consolidate"]({}))
    assert first["ok"] and not second["ok"]
    release.set()
    await care._running["consolidate"]

    assert not json.loads(await handlers["echo__wiki_write"]({"title": "x", "text": "corto"}))["ok"]
    monkeypatch.setattr(care.settings, "evolution_enabled", False)
    assert "off" in json.loads(await handlers["echo__evolution_start"]({}))["error"]


async def test_care_tools_that_run_in_place_mark_the_activity(monkeypatch):
    import json

    from echo.autonomy import tools as care

    async def write_entry(_pipeline, *, force=False):
        assert activity.current()["state"] == "acting"
        return {"written": True, "entry": "x" * 1000}

    monkeypatch.setattr("echo.self_model.growth_journal.write_entry", write_entry)
    out = json.loads(await care._make_handlers(object())["echo__journal_write"]({"force": True}))
    assert out["written"] and len(out["entry"]) == 600


def test_times_read_as_ago_or_ahead():
    from datetime import UTC, datetime, timedelta

    assert agenda._ago(datetime.now(UTC) - timedelta(hours=3)) == "3 h ago"
    assert agenda._ago(datetime.now(UTC) + timedelta(hours=3, minutes=1)) == "in 3 h"
    assert agenda._ago(None) == "never"
