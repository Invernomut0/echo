"""ECHO's evolution: what it notices, how a change is judged, how it is taken back."""

from __future__ import annotations

import json
import logging
import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from echo.core import turn_metrics
from echo.core.config import settings
from echo.core.types import DriveScores
from echo.evolution import agenda, charter, fitness, params, store
from echo.evolution import engine as eng
from echo.evolution.agenda import ErrorCollector, Opportunity
from echo.memory.goal_metrics import knowledge, measure, quote_is_real
from echo.memory.goals import GoalStore

IDS, HELD = fitness.cases()
OPEN = [i for i in IDS if i not in HELD]


def played(failed=(), tokens=1000):
    """One evaluation in which the cases in *failed* went wrong."""
    return [
        {"case": i, "kind": "recall", "say": "?", "answer": "!", "judge": None, "error": None,
         "passed": i not in failed, "tokens": tokens, "total_ms": 1000}
        for i in IDS
    ]


@pytest.fixture
def tuned(db):
    """Parameters back to the configuration when the test ends."""
    before = params.current()
    params._configured.clear()
    yield
    for name, value in before.items():
        setattr(settings, name, value)
    params._configured.clear()


@pytest.fixture
def evolution(tuned, monkeypatch, tmp_path):
    events = []
    e = eng.Evolution()
    e._pipeline = SimpleNamespace(
        meta_state=SimpleNamespace(drives=DriveScores()),
        consolidation=SimpleNamespace(log_event=lambda kind, data: events.append(data)),
    )
    e.events = events
    link = eng.guard_link.__class__(tmp_path / "evolution")
    monkeypatch.setattr(eng, "guard_link", link)
    e.link = link
    return e


# ── Parameters ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("changes", [
    {"api_token": "x"}, {"recall_results": 99}, {"answer_guidance": "a" * 601},
])
def test_only_known_parameters_within_bounds(changes):
    with pytest.raises(ValueError):
        params.clean(changes)


async def test_a_parameter_survives_restart_and_reload_and_can_be_undone(tuned):
    original = settings.recall_results
    await params.promote({"recall_results": 9}, "t1", "prova")
    settings.recall_results = original  # a new process reads the configuration…
    params._configured.clear()
    await params.load()  # …then the latest version
    assert settings.recall_results == 9
    settings.recall_results = original
    await params.reload_configuration()  # the user saved the settings page
    assert settings.recall_results == 9

    # A later change to the same parameter is not swept away by undoing the first.
    await params.promote({"recall_results": 3}, "t2", "altra")
    assert await params.undo({"recall_results": original}, {"recall_results": 9}, "t1") == []
    assert await params.undo({"recall_results": 9}, {"recall_results": 3}, "t2") == ["recall_results"]
    assert settings.recall_results == 9


def test_nudges_stay_within_bounds():
    for seed in range(200):
        params.clean(params.nudge(random.Random(seed), set()))


# ── Judging ───────────────────────────────────────────────────────────────────


def test_held_out_cases_exist_and_are_never_shown():
    assert HELD and OPEN and len(HELD) < len(OPEN)
    failures = fitness.open_failures(played(failed=IDS))
    assert {r["case"] for r in failures} == set(OPEN)
    shown = json.dumps(fitness.summary(played(failed=IDS)))
    assert not any(case in shown for case in HELD)


def test_improvement_must_be_confirmed_and_must_not_hurt_held_out_cases():
    a, b = OPEN[:2]
    won, even = (played([a]), played()), (played(), played())
    assert fitness.improves([won]) and fitness.improves([won, (played([b]), played())])
    assert not fitness.improves([won, even])
    assert not fitness.improves([(played(OPEN[:3]), played()), (played(), played([a]))])
    held = next(iter(HELD))
    assert not fitness.improves([(played([a, b]), played([held]))])


def test_a_provider_that_fails_wins_nothing():
    down = played(OPEN[:3])
    for r in down[:3] if [r["case"] for r in down[:3]] == OPEN[:3] else down:
        if r["case"] in OPEN[:3]:
            r["error"] = "503"
    assert not fitness.improves([(down, played())])
    assert fitness.compare([(played(), down)]).lost == 3


def test_same_quality_for_less_is_an_improvement():
    assert fitness.improves([(played(tokens=1000), played(tokens=700))])
    assert not fitness.improves([(played(tokens=1000), played([OPEN[0]], tokens=700))])


def test_a_fix_may_not_lower_the_answers():
    assert fitness.harmless(fitness.compare([(played(), played(OPEN[:1]))]))
    assert not fitness.harmless(fitness.compare([(played(), played(OPEN[:2]))]))


def test_the_code_on_trial_gets_no_keys_to_publish(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    for name in ("GITHUB_TOKEN", "ECHO_GITHUB_TOKEN", "TELEGRAM_BOT_TOKEN", "API_TOKEN", "GH_TOKEN",
                 "AWS_SECRET_ACCESS_KEY", "SSH_AUTH_SOCK", "ANTHROPIC_API_KEY", "HF_TOKEN"):
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("OPENAI_API_KEY", "key")
    monkeypatch.setenv("ECHO_RECALL_RESULTS", "4")
    env = fitness._environment("/tmp/x", {"recall_results": 7}, fitness.ROOT)
    assert "secret" not in env.values() and env["OPENAI_API_KEY"] == "key"
    assert env["RECALL_RESULTS"] == "7" and "ECHO_RECALL_RESULTS" not in env
    assert env["SQLITE_PATH"].startswith("/tmp/x")


@pytest.mark.parametrize(("after", "errors", "bad"), [
    ([(False, None)] * 6, 0, False),
    ([(True, None)] * 2, 0, False),  # too few to tell
    ([(True, None)] * 3 + [(False, None)] * 3, 0, True),
    ([(False, -1), (False, -1), (False, 1)], 0, True),
    ([(False, -1), (False, 1)], 0, False),
    ([], 3, True),
])
def test_what_undoes_a_promotion(after, errors, bad):
    assert bool(eng.harm([(False, None)] * 10, after, errors)) is bad


# ── Noticing ──────────────────────────────────────────────────────────────────


async def test_own_errors_are_counted_by_place(db):
    log = logging.getLogger("echo.test")
    collector = ErrorCollector()
    log.addHandler(collector)
    try:
        for _ in range(3):
            try:
                params.clean({"nope": 1})  # raises inside src/echo
            except ValueError:
                log.warning("failed", exc_info=True)
        try:
            raise ConnectionError("network down")
        except ConnectionError:
            log.warning("failed", exc_info=True)
        log.warning("only words")
    finally:
        log.removeHandler(collector)
    await collector.save()
    rows = await store.signals(timedelta(days=1))
    assert [(r.key, r.count) for r in rows] == [
        ("error:src/echo/evolution/params.py:clean:ValueError", 3)
    ]
    found = agenda._from_signals(rows)[0]
    assert found.levers == ("code",) and "params.py" in found.evidence


@pytest.mark.parametrize(("text", "expected"), [
    ("No, hai sbagliato: era giovedì", True), ("Non intendevo questo", True),
    ("No, non ho fratelli", False), ("Come si corregge un errore?", False),
])
def test_corrections(text, expected):
    assert agenda.is_correction(text) is expected


def trial(area, status, hours_ago=48):
    at = (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()
    return SimpleNamespace(area=area, status=status, created_at=at, promoted_at=at)


def test_a_solved_problem_leaves_the_agenda_until_it_comes_back():
    def seen(hours_ago):
        at = (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()
        return SimpleNamespace(key="error:a", kind="error", last_seen=at)

    fixed = [trial("error:a", "promoted", 10)]
    assert agenda.unsettled([seen(20)], fixed) == []
    assert len(agenda.unsettled([seen(1)], fixed)) == 1
    assert len(agenda.unsettled([seen(20)], [trial("error:a", "rejected", 10)])) == 1


def item(area, drive="competence", levers=("params",)):
    return Opportunity(area, area, "", 0.5, drive, levers)


def test_priority_follows_drives_and_past_results():
    drives = DriveScores(curiosity=0.9, competence=0.2)
    first = agenda.rank([item("a"), item("b", "curiosity")], [], drives)
    assert [o.area for o in first] == ["b", "a"]
    failed = [trial("b", "rejected") for _ in range(6)]
    assert [o.area for o in agenda.rank([item("a"), item("b", "curiosity")], failed, drives)] == ["a", "b"]
    # A trial that broke off is not evidence against the area, only a reason to wait.
    broken = agenda.rank([item("a")], [trial("a", "failed")], drives)[0].score
    assert broken == agenda.rank([item("a")], [], drives)[0].score


def test_code_is_tried_when_tuning_does_not_help():
    both = item("a", levers=("params", "code"))
    tuned = [SimpleNamespace(kind="params", status="rejected")] * 2
    assert eng.pick_lever(both, [], True) == "params"
    assert eng.pick_lever(both, tuned, True) == "code"
    assert eng.pick_lever(both, tuned, False) == "params"
    assert eng.pick_lever(item("a", levers=("code",)), [], False) is None


# ── Trials ────────────────────────────────────────────────────────────────────


@pytest.fixture
def scripted(evolution, monkeypatch):
    """Evaluations and proposal decided by the test."""
    runs = []

    async def run(changes=None, tree=None, progress=None):
        return runs.pop(0)

    async def chat(*_a, **_k):
        return json.dumps({"titolo": "Più ricordi", "ipotesi": "aiuta",
                           "modifiche": {"recall_results": 8}})

    async def tell(what, _row):
        told.append(what)

    monkeypatch.setattr(fitness, "run", run)
    monkeypatch.setattr(eng.llm, "chat", chat)
    told = evolution.told = []
    monkeypatch.setattr(evolution, "_tell", tell)
    return evolution, runs


async def test_a_confirmed_improvement_is_promoted_and_rolled_back_on_request(scripted):
    evolution, runs = scripted
    before = settings.recall_results
    a = OPEN[0]
    runs += [played(), played([a]), played()]
    await evolution._try_params(item("eval:recall"), played([a]))
    row = (await store.trials())[0]
    assert row.status == "promoted" and settings.recall_results == 8
    # The confirmed run is already the measure of the version now in use.
    assert await evolution.baseline() == played()
    assert evolution.events[-1]["status"] == "promoted"

    assert await evolution.rollback(row.id, "Annullata da te") is None
    assert settings.recall_results == before
    assert (await store.trial(row.id)).status == "rolled_back"
    assert "non è attiva" in await evolution.rollback(row.id, "ancora")


async def test_what_does_not_help_is_discarded_and_not_proposed_again(scripted):
    evolution, runs = scripted
    before = params.current()
    runs += [played([OPEN[0]])]
    await evolution._try_params(item("eval:recall"), played([OPEN[0]]))
    assert (await store.trials())[0].status == "rejected" and params.current() == before
    _, _, changes = await evolution._propose(item("eval:recall"))
    assert changes != {"recall_results": 8}


async def test_a_lucky_first_round_is_not_enough(scripted):
    evolution, runs = scripted
    a = OPEN[0]
    runs += [played(), played(), played([a])]
    await evolution._try_params(item("eval:recall"), played([a]))
    assert (await store.trials())[0].status == "rejected"


async def test_answers_that_get_worse_undo_a_promotion_by_themselves(scripted):
    evolution, _ = scripted
    before = settings.recall_results
    trial_id = await store.add_trial("params", "x", "t", "h")
    await params.promote({"recall_results": 8}, trial_id, "t")
    await store.update_trial(
        trial_id, status="promoted", promoted_at=store.now(),
        change={"before": {"recall_results": before}, "after": {"recall_results": 8}},
    )
    await evolution.watch()
    assert settings.recall_results == 8
    for n in range(2):
        await turn_metrics.TurnMetrics(f"i{n}", "web", "m").save()
        await turn_metrics.rate(f"i{n}", -1)
    await evolution.watch()
    assert settings.recall_results == before
    assert "Annullata da ECHO" in (await store.trial(trial_id)).reason


async def test_outcomes_of_the_guard(scripted):
    evolution, _ = scripted

    async def outcome(status, **data):
        trial_id = await store.add_trial("code", "error:x:y:z", "t", "h")
        await store.update_trial(trial_id, status=status, change={"files": [], "commit": "c"})
        box = evolution.link.box / "outcomes"
        box.mkdir(parents=True, exist_ok=True)
        (box / "1.json").write_text(json.dumps({"trial": trial_id, **data}))
        await evolution.settle()
        assert not list(box.iterdir())
        return await store.trial(trial_id)

    done = await outcome("promoting", state="promoted", pushed=True, detail="")
    assert done.status == "promoted" and done.pushed and done.promoted_at
    assert (await outcome("promoting", state="refused", detail="no")).status == "failed"
    assert (await outcome("promoting", state="rolled_back", detail="non parte")).status == "rolled_back"
    # When undoing fails the change is still in force, and must not look undone.
    stuck = await outcome("reverting", state="error", detail="conflitto")
    assert stuck.status == "promoted" and "Ripristino non riuscito" in stuck.reason
    assert stuck.watched  # ECHO does not try again every minute
    assert evolution.told[-1].startswith("Non riesco")
    broken = await outcome("promoting", state="broken", detail="non parte")
    assert broken.status == "promoted" and "guasta" in broken.reason


async def test_a_lost_outcome_does_not_block_evolution(scripted, monkeypatch):
    evolution, _ = scripted

    async def history(_args, _cwd=None):
        return "abc\nx\n"

    monkeypatch.setattr(eng.git_ops, "git", history)
    for commit, expected in (("abc", "promoted"), ("def", "failed")):
        trial_id = await store.add_trial("code", "a", "t", "h")
        await store.update_trial(trial_id, status="promoting", change={"files": [], "commit": commit})
        evolution.link.ask("promote", trial_id, commit, push=False)
        await evolution.settle()
        assert (await store.trial(trial_id)).status == "promoting"  # the guard is at work
        (evolution.link.box / "request.json").unlink()
        await evolution.settle()
        assert (await store.trial(trial_id)).status == expected


async def test_nothing_starts_unless_allowed(evolution, monkeypatch):
    monkeypatch.setattr(settings, "evolution_enabled", False)
    assert "disattivata" in await evolution.blocked()
    monkeypatch.setattr(settings, "evolution_enabled", True)
    assert "libero" in await evolution.blocked()  # just started
    evolution._started -= 3600
    assert await evolution.blocked() is None
    await evolution.pause(True)
    assert await evolution.blocked() == "in pausa"
    await evolution.pause(False)
    monkeypatch.setattr(settings, "evolution_max_trials_per_day", 1)
    await eng.runtime_state.save("evolution_trials", {eng._today(): 1})
    assert "limite" in await evolution.blocked()


# ── Goals ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def goals(db, monkeypatch):
    async def quiet(_goal):
        pass

    monkeypatch.setattr("echo.memory.goals._persist_goal_resolution", quiet)
    return GoalStore()


def test_a_quote_must_be_in_the_source():
    text = "In 2023, the team showed that sleep consolidates episodic memories in rats."
    assert quote_is_real("sleep consolidates, episodic memories in rats", text)
    assert not quote_is_real("sleep strengthens episodic memories in humans", text)
    assert not quote_is_real("in rats", text)


async def test_knowledge_goals_need_every_answer(goals):
    goal = await goals.create("Sonno", metric=knowledge(["uno?", "due?"]))
    assert (await measure(goal)).met is False
    await goals.set_metric(goal["id"], {**goal["metric"], "answers": {"1": {}, "2": {}}})
    assert (await measure(await goals.get(goal["id"]))).met is True


async def test_giving_up_is_not_success(goals):
    goal = await goals.create("Difficile")
    closed = await goals.close_goal(goal["id"], "abandoned", "Tentativi esauriti")
    assert closed is not None
    row = await goals.get(goal["id"])
    assert row["status"] == "abandoned" and row["achieved_at"] is None
    assert row["outcome"] == "Tentativi esauriti"
    assert await goals.close_goal(goal["id"], "achieved", "no") is None


async def test_problems_become_goals_and_close_when_they_stop(evolution, goals):
    key = "error:src/echo/a.py:f:KeyError"
    await store.signal("error", key, "traceback")
    evolution.agenda = agenda._from_signals(await store.signals(timedelta(days=1)))
    await evolution.adopt_goals()
    await evolution.adopt_goals()  # once
    [goal] = await goals.list_active()
    long_ago = (datetime.now(UTC) - timedelta(hours=60)).isoformat()

    async with store.get_session_factory()() as db:
        (await db.get(store.SignalRow, key)).last_seen = long_ago
        await db.commit()
    await goals.set_metric(goal["id"], {**goal["metric"], "since": long_ago})
    await evolution.measure_goals()
    assert len(await goals.list_active()) == 1  # silence without a fix proves nothing
    goal = await goals.get(goal["id"])
    await goals.set_metric(goal["id"], {**goal["metric"], "attempted": True})
    await evolution.measure_goals()
    assert (await goals.get(goal["id"]))["status"] == "achieved"


async def test_goals_are_chosen_and_answered_from_sources(goals, monkeypatch):
    from echo.curiosity import engine as cur

    text = "Slow wave sleep replays hippocampal activity and strengthens recent memories."
    replies = [
        {"new_goals": [
            {"title": "Senza domande", "questions": []},
            {"title": "Il sonno", "priority": 0.8, "questions": ["Quale fase?", "Che cosa ripete?"]},
        ]},
        {"summary": "trovato", "answers": [
            {"question": 1, "answer": "Il sonno lento", "quote": text[:50]},
            {"question": 2, "answer": "Inventata", "quote": "a sentence that the source never contained"},
        ]},
    ]

    async def chat(*_a, **_k):
        return json.dumps(replies.pop(0))

    async def sources(_query):
        return {"https://example.org/sleep": text}

    stored = []
    engine = cur.CuriosityEngine.__new__(cur.CuriosityEngine)

    async def keep(**kwargs):
        stored.append(kwargs["content"])

    engine._semantic = SimpleNamespace(store=keep)
    monkeypatch.setattr(cur.llm, "chat", chat)
    monkeypatch.setattr(cur, "goal_store", goals)
    monkeypatch.setattr(engine, "_sources", sources)
    await engine._run_goal_cycle([])
    [goal] = await goals.list_active()
    assert goal["title"] == "Il sonno"
    assert list(goal["metric"]["answers"]) == ["1"]
    assert goal["metric"]["answers"]["1"]["source"] == "https://example.org/sleep"
    assert len(stored) == 1 and goal["actions"][-1]["status"] == "done"


# ── Charter ───────────────────────────────────────────────────────────────────


def test_values_change_one_at_a_time():
    values = charter.FIRST
    change = {"nome": "dissenso", "testo": "Nuovo testo", "motivo": "è successo"}
    after = charter.revised(values, {"azione": "riscrivi", **change})
    assert [v["text"] for v in after].count("Nuovo testo") == 1 and len(after) == len(values)
    assert values[1]["text"] != "Nuovo testo"
    for bad in ({"azione": "nessuna"}, {"azione": "riscrivi", **change, "motivo": ""},
                {"azione": "riscrivi", **change, "nome": "inesistente"},
                {"azione": "aggiungi", **change}):
        assert charter.revised(values, bad) is None
    assert charter.revised(values[:3], {"azione": "togli", **change}) is None


async def test_a_previous_charter_can_be_restored(db):
    c = charter.Charter()
    await c.load()
    c.values = c.values[:4]
    await store.add_charter(c.values, "echo", "tolgo")
    assert await c.restore(1) and len(c.values) == 5
    assert not await c.restore(99)
    fresh = charter.Charter()
    await fresh.load()
    assert len(fresh.values) == 5
