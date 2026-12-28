"""The loop: notice, try, decide, keep or take back.

One trial at a time, when nobody is using ECHO. Every decision is made by code on measured
results; the model only proposes. Whatever is kept stays under watch for a while, and goes
if the answers get worse.
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from echo.core import activity
from echo.core import runtime_state, turn_metrics
from echo.core.config import settings
from echo.core.llm_client import llm
from echo.core.revision import revision
from echo.core.user_activity import is_active, seconds_since_interaction
from echo.evolution import agenda, fitness, params, store
from echo.evolution.agenda import Opportunity
from echo.evolution.charter import charter
from echo.evolution.guard_link import guard_link
from echo.evolution.store import TrialRow
from echo.evolution.text import parse_json
from echo.self_modification import git_ops
from echo.self_modification.engine import Rejected, write_change
from echo.self_modification.limits import fingerprint

if TYPE_CHECKING:
    from echo.core.pipeline import CognitivePipeline

logger = logging.getLogger(__name__)

_TICK_S = 60.0
_EVAL_VALID = timedelta(days=7)
_WATCH_TURNS = 20
_WATCH_DAYS = 7
_MAX_OWN_GOALS = 3
_GOAL_DAYS = 21

_PROPOSE = """\
Sei ECHO e stai cercando di migliorare le tue risposte regolando te stesso.

PROBLEMA: {title}
{evidence}

CIÒ CHE PUOI REGOLARE (nome, valore attuale, limiti, significato)
{specs}

GIÀ PROVATO
{tried}

Proponi la modifica che ha più probabilità di risolvere il problema senza peggiorare il \
resto: uno o due parametri. Verrà provata sulle stesse conversazioni, prima e dopo.

Rispondi solo con JSON:
{{"titolo": "che cosa cambi, in una riga", "ipotesi": "perché dovrebbe aiutare", \
"modifiche": {{"nome": valore}}}}"""


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _signed(value: int) -> str:
    return f"{value:+d}" if value else "0"


def describe(tally: fitness.Tally) -> str:
    return (
        f"{tally.won} prove guadagnate e {tally.lost} perse, su quelle nascoste "
        f"{_signed(tally.held_net)}; token ×{tally.tokens:.2f}, tempo ×{tally.time:.2f}"
    )


def pick_lever(item: Opportunity, past: list[TrialRow], can_code: bool) -> str | None:
    """How to work on *item*: the first lever, or the next once it was tried in vain twice."""
    levers = [lever for lever in item.levers if lever != "code" or can_code]
    vain = [t.kind for t in past if t.status in ("rejected", "rolled_back")]
    fresh = [lever for lever in levers if vain.count(lever) < 2]
    return next(iter(fresh or levers), None)


def harm(
    before: list[tuple[bool, int | None]], after: list[tuple[bool, int | None]], new_errors: int
) -> str | None:
    """Why what was promoted should go, from (failed, vote) of the turns around it."""
    if new_errors >= 3:
        return f"{new_errors} errori nuovi nei file modificati"
    votes = [vote for _, vote in after if vote]
    if votes.count(-1) >= 2 and votes.count(-1) > votes.count(1):
        return f"{votes.count(-1)} risposte giudicate non utili"
    if len(after) >= 5:
        rate = sum(failed for failed, _ in after) / len(after)
        usual = sum(failed for failed, _ in before) / len(before) if before else 0.0
        if rate - usual > 0.25:
            return f"risposte fallite dal {usual:.0%} al {rate:.0%}"
    return None


class Evolution:
    def __init__(self) -> None:
        self.progress: dict[str, Any] | None = None
        self.last_error: str | None = None
        self.agenda: list[Opportunity] = []
        self._collector = agenda.ErrorCollector()
        self._pipeline: CognitivePipeline | None = None
        self._loop: asyncio.Task[None] | None = None
        self._work: asyncio.Task[None] | None = None
        self._rng = random.Random()  # noqa: S311
        self._started = time.monotonic()
        # A request and the record of it must not be seen one without the other.
        self._handover = asyncio.Lock()
        # trial id → goal actions shown as "in corso" while it runs
        self._goal_actions: dict[str, list[str]] = {}

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    async def startup(self, pipeline: CognitivePipeline) -> None:
        self._pipeline = pipeline
        self._started = time.monotonic()
        revision()  # read now: a later commit is not what is running
        await params.load()
        await charter.load()
        logging.getLogger("echo").addHandler(self._collector)
        for row in await store.trials(50, status="running"):
            await self._close(row.id, "failed", "ECHO è stato riavviato durante la prova")
        if settings.evolution_enabled:
            await self._safely(git_ops.clean_leftovers)
        self._loop = asyncio.create_task(self._run_loop(), name="evolution")

    async def stop(self) -> None:
        logging.getLogger("echo").removeHandler(self._collector)
        for task in (self._loop, self._work):
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def _run_loop(self) -> None:
        while True:
            for step in (self._collector.save, self.settle, self.watch, self.measure_goals):
                await self._safely(step)
            try:
                if await self.blocked() is None:
                    self.start()
            except Exception:  # noqa: BLE001
                logger.warning("Evolution check failed", exc_info=True)
            await asyncio.sleep(_TICK_S)

    @staticmethod
    async def _safely(step: Callable[[], Awaitable[None]]) -> None:
        try:
            await step()
        except Exception:  # noqa: BLE001 — one broken step must not stop the watch
            logger.warning("Evolution step failed", exc_info=True)

    # ── When ──────────────────────────────────────────────────────────────────

    async def trials_today(self) -> int:
        saved = await runtime_state.load("evolution_trials", {})
        return int(saved.get(_today(), 0))

    async def blocked(self) -> str | None:
        """Why no trial can start by itself now, None if one can."""
        if not settings.evolution_enabled:
            return "disattivata nella configurazione"
        if await runtime_state.load("evolution_paused", False):
            return "in pausa"
        if self._work is not None and not self._work.done():
            return "prova in corso"
        if await self._waiting_for_guard():
            return "una modifica al codice aspetta il guardiano"
        if await self.trials_today() >= settings.evolution_max_trials_per_day:
            return "limite di prove di oggi raggiunto"
        # Someone who has just started ECHO is about to use it, even if they have not yet.
        idle = min(seconds_since_interaction(), time.monotonic() - self._started)
        if idle < settings.evolution_idle_minutes * 60:
            return f"aspetta che ECHO sia libero da {settings.evolution_idle_minutes} minuti"
        return None

    async def _waiting_for_guard(self) -> bool:
        return any([await store.trials(1, status=s) for s in ("promoting", "reverting")])

    def start(self) -> bool:
        """Start a trial in the background. False if one is already running."""
        if self._work is not None and not self._work.done():
            return False
        self.last_error = None
        self._work = asyncio.create_task(self._run(), name="evolution-trial")
        return True

    async def cancel(self) -> bool:
        if self._work is None or self._work.done():
            return False
        self._work.cancel()
        await asyncio.gather(self._work, return_exceptions=True)
        return True

    @activity.marks("evolving", "Prova un miglioramento su sé stesso")
    async def _run(self) -> None:
        saved = await runtime_state.load("evolution_trials", {})
        await runtime_state.save("evolution_trials", {_today(): int(saved.get(_today(), 0)) + 1})
        try:
            await self.run_once()
        except asyncio.CancelledError:
            await self._close_running("interrotta")
            raise
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"{type(exc).__name__}: {exc}"[:400]
            logger.warning("Trial interrupted: %s", self.last_error)
            await self._close_running(self.last_error)
        finally:
            self.progress = None

    async def _close_running(self, reason: str) -> None:
        for row in await store.trials(10, status="running"):
            await self._close(row.id, "failed", reason)

    def _phase(self, phase: str, done: int = 0, total: int = 0) -> None:
        started = self.progress["started_at"] if self.progress else store.now()
        self.progress = {"phase": phase, "done": done, "total": total, "started_at": started}

    # ── One trial ─────────────────────────────────────────────────────────────

    async def run_once(self) -> None:
        self._phase("Misuro la versione attuale")
        current = await self.baseline()
        assert self._pipeline is not None
        self._phase("Scelgo che cosa migliorare")
        self.agenda = await agenda.build(current, self._pipeline.meta_state.drives)
        await self.adopt_goals()
        can_code = settings.self_modification_enabled and await self.code_problem() is None
        for item in await self._goals_first(self.agenda):
            lever = pick_lever(item, await self._tried(item.area), can_code)
            if lever is None:
                continue
            if lever == "code":
                await self._try_code(item, current)
            else:
                await self._try_params(item, current)
            break
        await charter.revise("\n".join(f"- {o.title}" for o in self.agenda[:5]))

    async def code_problem(self) -> str | None:
        """Why ECHO cannot change its own code here, None if it can."""
        if problem := git_ops.unavailable():
            return problem
        if settings.llm_provider == "copilot":
            return "con Copilot il codice in prova avrebbe il token che può pubblicare su GitHub"
        if not guard_link.alive():
            return "il guardiano non è attivo: avvia ECHO con ./start.sh"
        if await git_ops.git(["status", "--porcelain", "--", "src/echo"]):
            return "ci sono modifiche non committate in src/echo: lavorerebbe su un codice diverso"
        return None

    async def _evaluate(
        self, phase: str, changes: dict[str, Any] | None = None, tree: Path | None = None
    ) -> fitness.Records:
        self._phase(phase)
        return await fitness.run(changes, tree, lambda done, total: self._phase(phase, done, total))

    async def baseline(self) -> fitness.Records:
        """The evaluation of the version in use, repeated once a week."""
        subject = fitness.subject()
        row = await store.latest_eval(subject)
        if row and datetime.now(UTC) - datetime.fromisoformat(row.created_at) < _EVAL_VALID:
            return list(json.loads(row.records))
        records = await self._evaluate("Misuro la versione attuale")
        await store.add_eval(subject, records)
        return records

    async def _tried(self, area: str) -> list[TrialRow]:
        return [t for t in await store.trials(200) if t.area == area and t.status not in store.OPEN]

    async def _propose(self, item: Opportunity) -> tuple[str, str, dict[str, Any]]:
        """(title, hypothesis, changes) for *item*, never one that already failed."""
        past = await self._tried(item.area)
        now = params.current()
        failed = [
            {**now, **json.loads(t.change).get("after", {})} for t in past if t.status != "promoted"
        ]
        if item.area != "explore" or self._rng.random() < 0.5:
            reply = await llm.chat([{"role": "user", "content": _PROPOSE.format(
                title=item.title, evidence=item.evidence[:5000],
                specs="\n".join(
                    f"- {name} = {json.dumps(now[name], ensure_ascii=False)}"
                    + (f" [{s.low:g}…{s.high:g}]" if s.step else "") + f": {s.about}"
                    for name, s in params.SPECS.items()
                ),
                tried="\n".join(f"- {t.title}: {t.reason}" for t in past[:8]) or "(niente)",
            )}], temperature=0.5, max_tokens=12_000, timeout_s=settings.evolution_timeout_s)
            plan = parse_json(reply)
            try:
                changes = params.clean(dict(plan.get("modifiche") or {}))
            except (TypeError, ValueError) as exc:
                logger.info("Proposal discarded: %s", exc)
                changes = {}
            changes = {k: v for k, v in changes.items() if v != now[k]}
            if 0 < len(changes) <= 2 and {**now, **changes} not in failed:
                return (str(plan.get("titolo") or "Regolazione")[:200],
                        str(plan.get("ipotesi") or "")[:1000], changes)
        for _ in range(20):
            changes = params.nudge(self._rng, set())
            if {**now, **changes} not in failed:
                break
        name, value = next(iter(changes.items()))
        return (f"{params.SPECS[name].label}: da {now[name]} a {value}",
                "Una variazione a caso, per vedere se si può fare meglio.", changes)

    async def _try_params(self, item: Opportunity, current: fitness.Records) -> None:
        self._phase("Penso a una regolazione")
        title, hypothesis, after = await self._propose(item)
        before = {name: params.current()[name] for name in after}
        trial = await store.add_trial("params", item.area, title, hypothesis)
        await self._start_on_goal(trial, item.area, title)
        await store.update_trial(trial, change={"before": before, "after": after})

        first = await self._evaluate("Provo la modifica", after)
        rounds = [(current, first)]
        tally = fitness.compare(rounds)
        await store.update_trial(trial, result=asdict(tally))
        if not fitness.improves(rounds):
            await self._close(trial, "rejected", f"Nessun miglioramento: {describe(tally)}")
            return
        again = await self._evaluate("Ripeto la misura attuale")
        second = await self._evaluate("Ripeto la prova", after)
        rounds.append((again, second))
        tally = fitness.compare(rounds)
        await store.update_trial(trial, result=asdict(tally))
        if not fitness.improves(rounds):
            await self._close(trial, "rejected", f"Non confermato alla seconda prova: {describe(tally)}")
            return
        if any(params.current()[name] != value for name, value in before.items()):
            await self._close(trial, "failed", "Le impostazioni sono cambiate durante la prova")
            return
        await params.promote(after, trial, title)
        await store.add_eval(fitness.subject(), second)
        await store.update_trial(trial, promoted_at=store.now())
        await self._close(trial, "promoted", describe(tally))

    async def _try_code(self, item: Opportunity, current: fitness.Records) -> None:
        trial = await store.add_trial("code", item.area, item.title, "")
        await self._start_on_goal(trial, item.area, item.title)
        tried = "\n".join(f"- {t.title}: {t.reason[:300]}" for t in (await self._tried(item.area))[:5])
        branch = f"echo/auto/{trial}"
        async with git_ops.isolated_worktree(branch) as tree:
            if fingerprint(tree) != revision():
                await self._close(trial, "failed", "Il codice in esecuzione non è quello committato")
                return
            try:
                change = await write_change(tree, f"{item.title}\n\n{item.evidence}", tried, self._phase)
            except Rejected as exc:
                await self._close(trial, "rejected", f"Nessun tentativo ha superato i controlli: {exc}"[:1500])
                return
            if change is None:
                await self._close(trial, "rejected", "Non ha trovato una causa da correggere nel codice")
                return
            await store.update_trial(
                trial, title=change.title, hypothesis=change.why,
                change={"files": change.paths, "diff": change.diff[:60_000]},
            )
            records = None
            if any(p.endswith(".py") and p.startswith("src/") for p in change.paths):
                records = await self._evaluate("Provo la nuova versione", tree=tree)
                rounds = [(current, records)]
                # A fix is proved by its test and must only do no harm. A change meant to
                # raise a score has to raise it, twice.
                aims_higher = item.metric.get("type") == "eval"
                good = fitness.improves(rounds) if aims_higher else fitness.harmless(
                    fitness.compare(rounds))
                if good == aims_higher:  # a gain to confirm, or a loss that may be chance
                    again = await self._evaluate("Ripeto la misura attuale")
                    records = await self._evaluate("Ripeto la prova", tree=tree)
                    rounds = [*rounds, (again, records)] if aims_higher else [(again, records)]
                    good = fitness.improves(rounds) if aims_higher else fitness.harmless(
                        fitness.compare(rounds))
                tally = fitness.compare(rounds)
                await store.update_trial(trial, result=asdict(tally))
                if not good:
                    verdict = "Non migliora" if aims_higher else "Peggiora"
                    await self._close(trial, "rejected", f"{verdict} le risposte: {describe(tally)}")
                    return
            await git_ops.confirm(tree, change.texts)
            source = fingerprint(tree)
            commit = await git_ops.commit(
                tree, change.paths, f"feat(autonomous): {change.title}\n\n{change.why}", trial
            )
        await store.update_trial(trial, change={
            "files": change.paths, "diff": change.diff[:60_000],
            "commit": commit, "branch": branch, "revision": source,
        })
        if records is not None:
            await runtime_state.save("evolution_pending_eval", {"trial": trial, "records": records})
        self._phase("Aspetto un momento libero per riavviarmi")
        while is_active():
            await asyncio.sleep(5.0)
        async with self._handover:
            await store.update_trial(trial, status="promoting", reason="In attesa del guardiano")
            guard_link.ask("promote", trial, commit, push=settings.evolution_push)

    # ── After ─────────────────────────────────────────────────────────────────

    async def _close(self, trial_id: str, status: str, reason: str, **values: Any) -> None:
        await store.update_trial(trial_id, status=status, reason=reason[:1500], **values)
        row = await store.trial(trial_id)
        if row is None:
            return
        logger.info("Trial %s '%s' %s: %.200s", trial_id, row.title, status, reason)
        await self._note_on_goal(row)
        if self._pipeline is not None:
            self._pipeline.consolidation.log_event(
                "evolution", {"title": row.title, "status": status, "reason": reason[:300]}
            )
        if status in ("promoted", "rolled_back"):
            what = "il mio codice" if row.kind == "code" else "le mie regolazioni"
            verb = "Ho cambiato" if status == "promoted" else "Ho riportato indietro"
            await self._tell(f"{verb} {what}", row)

    async def _tell(self, what: str, row: TrialRow) -> None:
        from echo.integrations.telegram_send import broadcast  # noqa: PLC0415

        try:
            await broadcast(f"🧬 {what}: {row.title}\n\n{row.reason}")
        except Exception:  # noqa: BLE001
            logger.warning("Telegram not reached", exc_info=True)

    async def _still_in_force(self, row: TrialRow, reason: str) -> None:
        """Undoing failed. Say it once, and leave the next attempt to the user."""
        await store.update_trial(row.id, status="promoted", reason=reason[:1500], watched=True)
        row.reason = reason
        await self._tell("Non riesco a riportare indietro una modifica al mio codice", row)

    async def settle(self) -> None:
        """Record what the guard did."""
        async with self._handover:
            for path, outcome in guard_link.outcomes():
                row = await store.trial(str(outcome.get("trial")))
                if row is not None:
                    await self._record(row, outcome)
                path.unlink(missing_ok=True)
            if guard_link.busy():
                return
            for status in ("promoting", "reverting"):
                for row in await store.trials(20, status=status):
                    await self._record(row, await self._look(row))

    @staticmethod
    async def _look(row: TrialRow) -> dict[str, Any]:
        """The outcome got lost: work it out from the history."""
        commit = json.loads(row.change).get("commit", "")
        history = await git_ops.git(["log", "--format=%H%n%b", "-500"])
        if f"Reverts {commit}." in history:
            return {"state": "rolled_back", "detail": row.reason}
        applied = commit in history
        if row.status == "reverting":
            return {"state": "error", "detail": "il guardiano non ha risposto"}
        return {"state": "promoted" if applied else "error",
                "detail": "" if applied else "il guardiano non ha risposto"}

    async def _record(self, row: TrialRow, outcome: dict[str, Any]) -> None:
        state, detail = outcome.get("state"), str(outcome.get("detail") or "")
        pushed, change = bool(outcome.get("pushed")), json.loads(row.change)
        if state == "promoted":
            pending = await runtime_state.load("evolution_pending_eval")
            if pending and pending["trial"] == row.id and revision() == change.get("revision"):
                await store.add_eval(fitness.subject(), pending["records"])
            await self._close(row.id, "promoted", detail or "Attiva", pushed=pushed,
                              promoted_at=store.now())
        elif state == "rolled_back":
            await self._close(row.id, "rolled_back", detail or row.reason, pushed=pushed)
        elif state == "broken":
            await store.update_trial(row.id, promoted_at=row.promoted_at or store.now())
            await self._still_in_force(row, f"In vigore ma guasta: {detail}")
        elif row.status == "reverting":
            await self._still_in_force(row, f"Ripristino non riuscito: {detail}")
        else:
            await self._close(row.id, "failed", f"Non applicata: {detail}")
        if branch := change.get("branch"):
            await git_ops.delete_branch(branch)

    async def watch(self) -> None:
        """Look at how the answers go after a promotion."""
        for row in await store.trials(20, status="promoted"):
            if row.watched or row.promoted_at is None:
                continue
            since = datetime.fromisoformat(row.promoted_at)
            after = await turn_metrics.recent(since)
            before = (await turn_metrics.recent(since - timedelta(days=14), since))[-40:]
            files = json.loads(row.change).get("files", [])
            errors = sum(
                s.count for s in await store.signals(datetime.now(UTC) - since)
                if s.kind == "error" and s.first_seen >= row.promoted_at and s.key.split(":")[1] in files
            )
            reason = harm(
                [(t.error is not None, t.rating) for t in before],
                [(t.error is not None, t.rating) for t in after], errors,
            )
            if reason:
                await self.rollback(row.id, f"Annullata da ECHO: {reason}")
            elif len(after) >= _WATCH_TURNS or datetime.now(UTC) - since > timedelta(days=_WATCH_DAYS):
                await store.update_trial(row.id, watched=True)

    async def rollback(self, trial_id: str, reason: str) -> str | None:
        """Take back a promoted change. Returns why it cannot be done, None if it was asked."""
        row = await store.trial(trial_id)
        if row is None or row.status != "promoted":
            return "Questa modifica non è attiva"
        change = json.loads(row.change)
        if row.kind == "params":
            if not await params.undo(change["before"], change["after"], row.id):
                return "Valori già cambiati da una modifica successiva: annulla prima quella"
            await self._close(row.id, "rolled_back", reason)
            return None
        if not guard_link.alive():
            return "Il guardiano non è attivo: avvia ECHO con ./start.sh"
        if await self._waiting_for_guard():
            return "Il guardiano sta già lavorando a un'altra modifica"
        async with self._handover:
            await store.update_trial(row.id, status="reverting", reason=reason)
            guard_link.ask("rollback", row.id, change["commit"], push=settings.evolution_push)
        return None

    # ── Goals ─────────────────────────────────────────────────────────────────

    async def adopt_goals(self) -> None:
        """Turn the most promising problems into goals with a check attached."""
        from echo.memory.goals import MAX_ACTIVE_GOALS, goal_store  # noqa: PLC0415

        active = await goal_store.list_active()
        own = [g for g in active if "evolution" in g["tags"]]
        closed = {
            tag for g in await goal_store.list_history(30) for tag in g["tags"]
            if datetime.now(UTC) - datetime.fromisoformat(g["updated_at"]).replace(tzinfo=UTC)
            < timedelta(days=7)
        }
        taken = {tag for g in own for tag in g["tags"]} | closed
        for item in self.agenda:
            if len(own) >= _MAX_OWN_GOALS or len(active) >= MAX_ACTIVE_GOALS - 1:
                return  # one place stays free for what ECHO is curious about
            tag = f"area:{item.area}"
            if not item.metric or tag in taken:
                continue
            goal = await goal_store.create(
                item.title, description=item.evidence[:800], priority=min(1.0, item.score),
                tags=["evolution", tag], metric={**item.metric, "since": store.now()},
            )
            own.append(goal)
            active.append(goal)

    async def _goals_first(self, items: list[Opportunity]) -> list[Opportunity]:
        """The agenda with the problems ECHO made goals of first: a goal nobody works on
        only waits to expire."""
        from echo.memory.goals import goal_store  # noqa: PLC0415

        tags = {t for g in await goal_store.list_active() if "evolution" in g["tags"] for t in g["tags"]}
        return sorted(items, key=lambda i: f"area:{i.area}" not in tags)  # stable: score order stays

    async def _start_on_goal(self, trial_id: str, area: str, title: str) -> None:
        """Show the trial on its goal while it runs; it is settled when the trial closes."""
        from echo.memory.goals import goal_store  # noqa: PLC0415

        for goal in await goal_store.list_active():
            if f"area:{area}" in goal["tags"]:
                action = await goal_store.add_action(
                    goal["id"], description=f"Prova: {title}", result="In corso…", status="pending"
                )
                if action:
                    self._goal_actions.setdefault(trial_id, []).append(action["id"])

    async def _note_on_goal(self, row: TrialRow) -> None:
        from echo.memory.goals import goal_store  # noqa: PLC0415

        started = self._goal_actions.pop(row.id, [])
        status = "done" if row.status == "promoted" else "failed"
        for action_id in started:
            await goal_store.update_action(action_id, status, row.reason[:400])
        for goal in await goal_store.list_active():
            if f"area:{row.area}" not in goal["tags"]:
                continue
            if started:
                continue
            # After a restart the running action is no longer known by id.
            waiting = [a for a in goal["actions"]
                       if a["status"] == "pending" and a["description"] == f"Prova: {row.title}"]
            if waiting:
                for a in waiting:
                    await goal_store.update_action(a["id"], status, row.reason[:400])
            else:
                await goal_store.add_action(
                    goal["id"], description=f"Prova: {row.title}", result=row.reason[:400],
                    status=status,
                )
            if row.status in ("promoted", "rolled_back"):
                await goal_store.set_metric(goal["id"], {
                    **goal["metric"], "since": store.now(), "attempted": row.status == "promoted",
                })

    async def measure_goals(self) -> None:
        """Close the goals their check says are reached, and those that led nowhere."""
        from echo.memory.goal_metrics import measure  # noqa: PLC0415
        from echo.memory.goals import goal_store  # noqa: PLC0415

        for goal in await goal_store.list_active():
            if not goal["metric"]:
                continue
            found = await measure(goal)
            if found.met:
                await goal_store.close_goal(goal["id"], "achieved", found.note)
                continue
            age = datetime.now(UTC) - datetime.fromisoformat(goal["created_at"]).replace(tzinfo=UTC)
            if "evolution" in goal["tags"] and age > timedelta(days=_GOAL_DAYS):
                await goal_store.close_goal(
                    goal["id"], "abandoned", f"Non raggiunto in {_GOAL_DAYS} giorni: {found.note}"
                )
                continue
            shown = {"current": found.current, "target": found.target, "note": found.note}
            if goal["metric"].get("progress") != shown:
                await goal_store.set_metric(goal["id"], {**goal["metric"], "progress": shown})

    # ── Pause ─────────────────────────────────────────────────────────────────

    async def pause(self, paused: bool) -> None:
        await runtime_state.save("evolution_paused", paused)
        if paused:
            await self.cancel()

    # ── What the page shows ───────────────────────────────────────────────────

    async def status(self) -> dict[str, Any]:
        history = await store.eval_history()
        latest = json.loads(history[-1].records) if history else None
        now = params.current()
        return {
            "enabled": settings.evolution_enabled,
            "code_enabled": settings.self_modification_enabled,
            "code_problem": await self.code_problem() if settings.self_modification_enabled else None,
            "push": settings.evolution_push,
            "paused": await runtime_state.load("evolution_paused", False),
            "blocked": await self.blocked(),
            "running": self._work is not None and not self._work.done(),
            "progress": self.progress,
            "last_error": self.last_error,
            "trials_today": await self.trials_today(),
            "max_trials_per_day": settings.evolution_max_trials_per_day,
            "revision": revision(),
            "agenda": [o.view() for o in self.agenda],
            "fitness": fitness.summary(latest) if latest else None,
            "fitness_at": history[-1].created_at if history else None,
            "history": [
                {"created_at": r.created_at,
                 **{k: v for k, v in fitness.summary(json.loads(r.records)).items()
                    if k in ("passed", "total", "tokens")}}
                for r in history
            ],
            "params": [
                {"name": name, "label": spec.label, "value": now[name],
                 "configured": params.configured(name), "low": spec.low, "high": spec.high,
                 "text": not spec.step}
                for name, spec in params.SPECS.items()
            ],
            "charter": [
                {"version": r.version, "created_at": r.created_at, "author": r.author,
                 "reason": r.reason, "values": json.loads(r.values)}
                for r in await store.charters()
            ],
            "trials": [_trial_view(t) for t in await store.trials(100)],
        }


def _trial_view(row: TrialRow) -> dict[str, Any]:
    return {
        "id": row.id, "created_at": row.created_at, "kind": row.kind, "area": row.area,
        "title": row.title, "hypothesis": row.hypothesis, "change": json.loads(row.change),
        "status": row.status, "result": json.loads(row.result), "reason": row.reason,
        "promoted_at": row.promoted_at, "closed_at": row.closed_at,
        "watched": row.watched, "pushed": row.pushed,
    }


evolution = Evolution()
