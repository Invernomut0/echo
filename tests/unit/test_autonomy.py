"""Inner heartbeat: ECHO acts on its own, keeps what it did, and says what it is doing."""

from __future__ import annotations

import time

import pytest

from echo.autonomy import engine, store
from echo.autonomy.engine import AutonomyLoop, kinds_of, parse_report, variety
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


def test_the_repertoire_is_recognised_from_the_tools():
    assert kinds_of(["echo__pytool_create", "pytool__arxiv"]) == ["CREATE A TOOL", "IMPROVE OR USE YOUR TOOLS"]
    assert kinds_of(["echo__gallery_studio"]) == ["DRAW"]
    assert kinds_of(["echo-workspace__echo_read_file", "echo-workspace__echo_git"]) == ["INSPECT"]


def test_variety_says_what_was_chosen_and_what_was_left_out():
    rows = [
        store.BeatRow(status="acted", actions='[{"tool": "echo-workspace__echo_read_file"}]'),
        store.BeatRow(status="acted", actions='[{"tool": "echo-workspace__echo_git"}]'),
        store.BeatRow(status="rested", actions="[]"),
    ]
    out = variety(rows)
    assert "INSPECT ×2" in out and "REST ×1" in out
    assert "DRAW" in out.split("Not chosen lately:")[1] and "CREATE A TOOL" in out.split("Not chosen lately:")[1]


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

    async def stream(messages, **kwargs):
        seen["prompt"] = messages[1]["content"]
        assert activity.current()["state"] == "acting"
        yield {"_step": {"id": "s1", "kind": "tool", "name": "echo__pytool_create", "state": "running", "request": "{}"}}
        yield {"_step": {"id": "s1", "kind": "tool", "name": "echo__pytool_create", "state": "done"}}
        yield "Fatto.\n" + REPORT

    monkeypatch.setattr(proactive_echo, "_snapshot", snapshot)
    monkeypatch.setattr(llm, "stream_chat_with_tools", stream)
    loop = AutonomyLoop()
    loop._pipeline = _Pipeline()
    loop.next_beat_at = time.time() + 3600

    row = await loop.beat("manual")

    assert row.status == "acted" and row.question == "Mi serve un tool per arXiv?"
    assert row.kind == "CREATE A TOOL"  # not in the report: read from the tools it used
    assert store.to_dict(row)["actions"] == [{"tool": "echo__pytool_create", "request": "{}", "failed": False}]
    assert "first heartbeat" in seen["prompt"]
    assert "[Battito interiore]" in loop._pipeline.episodic.kept[0].content
    # It asked for 2 minutes; the floor is 5.
    assert 4 * 60 < loop.next_beat_at - time.time() <= 5 * 60
    assert activity.current()["state"] == "idle"

    second = await loop._state()
    assert "arxiv" in second["beats"].lower() and "echo__pytool_create" in second["beats"]
    assert "CREATE A TOOL ×1" in second["variety"] and "DRAW" in second["variety"]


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
