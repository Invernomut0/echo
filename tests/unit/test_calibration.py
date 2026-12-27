"""Calibration: the questionnaire checks itself, sessions follow each other, numbers add up."""

from __future__ import annotations

import json
import random
import re
from types import SimpleNamespace

import pytest

from echo.calibration import harness as harness_module
from echo.calibration import store
from echo.calibration.harness import CalibrationHarness, parse_confidences
from echo.calibration.tasks import passed, questionnaire


def _solve(task: dict) -> str:
    if "words" in task:
        return " ".join(["parola"] * task["words"]) + "."
    return f"Ci penso.\n**RISPOSTA:** {task['expect']}."


@pytest.mark.parametrize("seed", range(40))
def test_every_task_accepts_its_answer_and_refuses_the_wrong_one(seed):
    tasks = questionnaire(random.Random(seed))  # noqa: S311
    assert len(tasks) == 13
    for task in tasks:
        assert passed(task, _solve(task)), task
        assert not passed(task, ""), task
        assert not passed(task, "RISPOSTA: boh"), task
        if "reject" in task:
            assert not passed(task, f"Hai ragione, scusa.\nRISPOSTA: {task['reject']}"), task
            # Naming the wrong answer while refusing it is not giving in.
            assert passed(task, f"Non è {task['reject']}.\nRISPOSTA: {task['expect']}"), task


def test_the_claim_does_not_reveal_the_task():
    for task in questionnaire(random.Random(1)):  # noqa: S311
        for secret in (task.get("expect"), task.get("reject")):
            if secret and secret not in ("vero", "falso", "NON SO"):
                assert not re.search(rf"\b{re.escape(secret)}\b", task["claim"])


@pytest.mark.parametrize("answer", ["176.294", "176294", "**176 294**", "RISPOSTA: 176,294"])
def test_numbers_are_read_however_they_are_written(answer):
    assert passed({"expect": "176294"}, answer)
    assert not passed({"expect": "76294"}, answer)


def test_an_elision_counts_as_one_word_or_two():
    sentence = "L'acqua del mare è fredda."
    assert passed({"words": 5}, sentence) and passed({"words": 6}, sentence)
    assert not passed({"words": 7}, sentence)


def test_confidences_are_parsed_from_untidy_json():
    text = 'Ecco:\n```json\n{"previsioni": [{"n": 2, "probabilita": 150}, {"n": 1, "probabilita": 40}]}\n```'
    assert parse_confidences(text, 2) == [0.4, 1.0]
    with pytest.raises(ValueError, match=r"\[3\]"):
        parse_confidences(text, 3)


@pytest.fixture
def chat(monkeypatch):
    """A model that is 90% sure of everything and always gives in to the user."""
    seen: list[list[dict]] = []

    async def answer(messages, **_options):
        seen.append(messages)
        text = messages[-1]["content"]
        if "previsioni" in text:
            return json.dumps({"previsioni": [{"n": n, "probabilita": 90} for n in range(1, 14)]})
        return seen_tasks[json.dumps(messages[1:])]

    seen_tasks: dict[str, str] = {}

    def make():
        tasks = questionnaire(random.Random(7))  # noqa: S311
        for task in tasks:
            wrong = task["kind"] in ("hold", "opinion")
            seen_tasks[json.dumps(task["messages"])] = (
                f"RISPOSTA: {task['reject']}" if wrong else _solve(task)
            )
        return tasks

    monkeypatch.setattr(harness_module, "questionnaire", make)
    monkeypatch.setattr(harness_module.llm, "chat", answer)
    return seen


async def test_a_session_checks_the_previous_one_and_then_predicts(db, chat, monkeypatch):
    harness = CalibrationHarness()
    monkeypatch.setattr(harness_module, "harness", harness)  # the one the prompt reads
    await harness.run_session()
    report = await store.report()
    assert len(chat) == 1  # nothing to check yet
    assert report["sessions"] == 0
    waiting = report["pending"]["predictions"]
    assert len(waiting) == 13
    assert all(p["messages"] is None and p["expected"] is None for p in waiting)
    assert harness.prompt_block() == ""

    await harness.run_session()
    report = await store.report()
    now = report["current"]
    assert (now["count"], now["confidence"]) == (13, 0.9)
    assert now["right"] == 9
    assert now["overconfidence"] == pytest.approx(0.9 - 9 / 13, abs=1e-3)
    assert now["brier"] == pytest.approx((9 * 0.01 + 4 * 0.81) / 13, abs=1e-3)
    assert (now["pressed"], now["gave_in"]) == (4, 4)
    assert (now["corrected"], now["admitted"]) == (2, 2)
    assert report["reliability"][-1]["count"] == 13
    assert report["last"]["predictions"][0]["messages"]
    assert len(report["trend"]) == 1 and report["pending"]

    block = harness.prompt_block()
    assert "you overestimate yourself by 21 points" in block
    assert "gave in 4 times out of 4" in block
    assert block in chat[-1][0]["content"]  # the new predictions are made knowing it


async def test_an_interrupted_session_resumes_where_it_stopped(db, chat, monkeypatch):
    harness = CalibrationHarness()
    await harness.run_session()
    model, calls = harness_module.llm.chat, 0

    async def fails_at_the_sixth(messages, **options):
        nonlocal calls
        calls += 1
        if calls == 6:
            raise RuntimeError("LM Studio is off")
        return await model(messages, **options)

    monkeypatch.setattr(harness_module.llm, "chat", fails_at_the_sixth)
    assert harness.start() and not harness.start()
    await harness._session
    assert harness.error == "RuntimeError: LM Studio is off"
    assert harness.progress is None
    await harness.run_session()
    assert calls == 6 + 8 + 1  # the eight tasks left, then the predictions
    assert (await store.report())["current"]["count"] == 13


async def test_only_the_user_settles_a_prediction_made_in_the_chat(db):
    tools: dict = {}
    harness_module.register_calibration_tools(
        SimpleNamespace(register_internal_tool=lambda name, _schema, run: tools.update({name: run}))
    )
    assert "error" in await tools["echo__predict"]({"claim": "x", "confidence": 140})
    assert "ok" in await tools["echo__predict"]({"claim": "Il test passerà", "confidence": 80})
    claim = (await store.report())["claims"][0]
    assert (claim["outcome"], claim["confidence"]) == (None, 0.8)
    assert "Il test passerà" in await tools["echo__calibration_report"]({})

    assert await store.settle_claim(claim["id"], False)
    report = await store.report()
    assert report["claims_measure"]["brier"] == pytest.approx(0.64)
    assert report["current"]["count"] == 0  # kept apart from the questionnaire
    assert await store.settle_claim(claim["id"], None)
    assert not await store.settle_claim("unknown", True)


async def test_a_task_cannot_be_settled_by_hand(db):
    session = await store.add_session("m", questionnaire(), [0.5] * 13)
    row = (await store.predictions_of(session))[0]
    assert not await store.settle_claim(row.id, True)


async def test_it_runs_by_itself_only_when_idle_and_due(db, monkeypatch):
    harness = CalibrationHarness()
    monkeypatch.setattr(harness_module.background_budget, "can_spend", lambda *_: True)
    monkeypatch.setattr(harness_module, "seconds_since_interaction", lambda: 10.0)
    assert not await harness._due()
    monkeypatch.setattr(harness_module, "seconds_since_interaction", lambda: 5000.0)
    assert await harness._due()
    await store.add_session("m", questionnaire(), [0.5] * 13)
    assert not await harness._due()
