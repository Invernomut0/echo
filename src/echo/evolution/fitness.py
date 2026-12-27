"""The trial: the same scripted conversations, before and after a change.

A third of the cases is held out. ECHO is told only how many of them passed, never which
or why, so it cannot tune itself to them without it showing.

One run proves little: the same model answers the same question differently twice. A change
is kept only when it wins on more cases than it loses in two separate rounds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any
from urllib.parse import urlsplit

from dotenv import dotenv_values

from echo.core.config import settings
from echo.core.llm_providers import provider_model
from echo.core.revision import ROOT, revision
from echo.core.subprocess_env import child_env
from echo.core.user_activity import is_active
from echo.evaluation.runner import load_cases
from echo.evolution import params
from echo.self_modification.git_ops import stop_group
from echo.self_modification.sandbox import sandboxed

logger = logging.getLogger(__name__)

Records = list[dict[str, Any]]
# All a trial needs to know: which model answers, and how. The code under trial may have been
# written by a model, so it gets the key of that provider and nothing else.
_NEEDED = ("LLM_", "LM_STUDIO_", "OLLAMA_", "ECHO_LANGUAGE", "MAX_", "AGENT_ROUTING", "HF_EMBEDDING_")


def cases() -> tuple[list[str], frozenset[str]]:
    """Ids of the cases code can check, and the held-out ones among them."""
    by_kind: dict[str, list[str]] = {}
    for case in load_cases():
        if any(t.get("expect") or t.get("reject") for t in case["turns"]):
            by_kind.setdefault(case["kind"], []).append(case["id"])
    held = {i for ids in by_kind.values() for i in ids[2::3]}
    return [i for ids in by_kind.values() for i in ids], frozenset(held)


def subject() -> str:
    """What an evaluation of the version in use is valid for."""
    values = {k: v for k, v in params.current().items()}
    return f"{revision()}|{provider_model()}|{json.dumps(values, sort_keys=True)}"


def _environment(tmp: str, changes: dict[str, Any], tree: Path | None) -> dict[str, str]:
    configured = {k: v for k, v in dotenv_values(".env").items() if v is not None}
    needed: tuple[str, ...] = (*_NEEDED, f"{settings.llm_provider.upper()}_")
    if tree is None and settings.llm_provider == "copilot":  # it signs in with this
        needed += ("GITHUB_TOKEN",)
    env = child_env({
        name: value for name, value in {**configured, **os.environ}.items()
        if value and (name.upper().startswith(needed)
                      or name.upper().removeprefix("ECHO_").startswith(needed))
    })
    env |= params.as_env(changes)
    env |= {"SQLITE_PATH": f"{tmp}/echo.db", "CHROMA_PATH": f"{tmp}/chroma",
            "TMPDIR": tmp, "MEMORY_BACKEND": "echo", "EVOLUTION_ENABLED": "false"}
    if tree is not None:
        env["PYTHONPATH"] = str(tree / "src")
    return env


async def run(
    changes: dict[str, Any] | None = None,
    tree: Path | None = None,
    progress: Callable[[int, int], None] = lambda done, total: None,
) -> Records:
    """Play the cases on a separate ECHO with an empty memory.

    It runs with *changes* to the parameters and, if given, the source in *tree*. It is
    frozen while the user is talking to ECHO: they share the same model.
    """
    ids, _ = cases()
    turns = sum(len(c["turns"]) for c in load_cases() if c["id"] in ids)
    with tempfile.TemporaryDirectory(prefix="echo_trial_") as tmp:
        out = Path(tmp) / "result.json"
        command = [sys.executable, "-m", "echo.evaluation", "--child", "auto", str(out), *ids]
        if tree is not None:
            command = sandboxed(command, repo=ROOT, writable=[Path(tmp)], internet=True,
                                local_ports=_model_ports())
        proc = await asyncio.create_subprocess_exec(
            *command,
            cwd=tmp, env=_environment(tmp, changes or {}, tree), start_new_session=True,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        assert proc.stderr is not None
        tail: list[str] = []

        async def read() -> None:
            done = 0
            async for raw in proc.stderr:  # type: ignore[union-attr]
                line = raw.decode(errors="replace").rstrip()
                tail.append(line)
                del tail[:-15]
                if line.startswith("[auto] "):
                    done += 1
                    progress(done, turns)

        reader = asyncio.create_task(read())
        try:
            await _supervise(proc)
        finally:
            await stop_group(proc)
            await reader
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError("evaluation did not finish: " + "\n".join(tail)[-800:])
        records: Records = json.loads(out.read_text(encoding="utf-8"))
    failed = sum(1 for r in records if r["error"])
    if failed > len(records) / 3:
        first = next(r["error"] for r in records if r["error"])
        raise RuntimeError(f"{failed} answers out of {len(records)} failed, e.g. {first}")
    return records


def _model_ports() -> set[int]:
    """Ports of the models, chat and embeddings, that run on this computer."""
    names = {f"{settings.llm_provider}_base_url", "lm_studio_base_url", "ollama_base_url"}
    urls = [urlsplit(str(getattr(settings, name, ""))) for name in names]
    return {u.port for u in urls if u.port and u.hostname in ("localhost", "127.0.0.1", "::1")}


def _signal(proc: asyncio.subprocess.Process, number: signal.Signals) -> None:
    try:
        os.killpg(proc.pid, number)
    except ProcessLookupError:
        pass


async def _supervise(proc: asyncio.subprocess.Process) -> None:
    """Wait for *proc*, stopping it while the user is around. The clock stops too."""
    waiter = asyncio.create_task(proc.wait())
    spent, frozen = 0.0, False
    try:
        while True:
            started = time.monotonic()
            done, _ = await asyncio.wait({waiter}, timeout=2.0)
            if done:
                return
            if not frozen:
                spent += time.monotonic() - started
            if spent > settings.evolution_timeout_s:
                raise RuntimeError(
                    f"evaluation took more than {settings.evolution_timeout_s / 60:.0f} minutes"
                )
            if is_active() != frozen:
                frozen = not frozen
                _signal(proc, signal.SIGSTOP if frozen else signal.SIGCONT)
    finally:
        waiter.cancel()


# ── Comparison ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Tally:
    """Checks won and lost by the candidate, in the open cases and in the held-out ones."""

    won: int
    lost: int
    held_won: int
    held_lost: int
    tokens: float  # candidate / current, 1.0 = same cost
    time: float

    @property
    def net(self) -> int:
        return self.won - self.lost

    @property
    def held_net(self) -> int:
        return self.held_won - self.held_lost


def _ratio(new: list[float], old: list[float]) -> float:
    return round(median(new) / median(old), 3) if new and old and median(old) else 1.0


def compare(rounds: list[tuple[Records, Records]]) -> Tally:
    """Pair every checked answer of the candidate with the current version's."""
    _, held = cases()
    count = {"won": 0, "lost": 0, "held_won": 0, "held_lost": 0}
    old_all: Records = []
    new_all: Records = []
    for current, candidate in rounds:
        old_all += current
        new_all += candidate
        for old, new in zip(current, candidate, strict=True):
            # The provider failing on the old answer is no merit of the new one. The other
            # way round it counts against the change, which may be what broke it.
            if old["passed"] is None or old["error"] or old["passed"] == new["passed"]:
                continue
            key = "won" if new["passed"] else "lost"
            count[f"held_{key}" if old["case"] in held else key] += 1
    return Tally(
        **count,
        tokens=_ratio([r["tokens"] for r in new_all], [r["tokens"] for r in old_all]),
        time=_ratio([r["total_ms"] for r in new_all if r["total_ms"]],
                    [r["total_ms"] for r in old_all if r["total_ms"]]),
    )


def improves(rounds: list[tuple[Records, Records]]) -> bool:
    """Whether a change of parameters won every round so far, without losing held-out cases.

    Time is left out: it says more about what else the computer was doing.
    """
    tallies = [compare([r]) for r in rounds]
    total = compare(rounds)
    if total.held_net < 0:
        return False
    if all(t.net + t.held_net >= 1 for t in tallies):
        return True
    return all(t.tokens <= 0.85 and t.net >= 0 and t.held_net >= 0 for t in tallies)


def harmless(tally: Tally) -> bool:
    """Whether a fix, judged by its own test, leaves the answers as good as before.

    One lost check is within what repeating the same run gives.
    """
    return tally.net + tally.held_net >= -1 and tally.held_net >= -1


def summary(records: Records) -> dict[str, Any]:
    """Pass rates by kind, without saying which held-out cases failed."""
    _, held = cases()
    kinds: dict[str, list[bool]] = {}
    for r in records:
        if r["passed"] is not None:
            kinds.setdefault(r["kind"], []).append(r["passed"])
    hidden = [r["passed"] for r in records if r["case"] in held and r["passed"] is not None]
    every = [p for v in kinds.values() for p in v]
    return {
        "passed": sum(every), "total": len(every),
        "kinds": {k: {"passed": sum(v), "total": len(v)} for k, v in kinds.items()},
        "held_out": {"passed": sum(hidden), "total": len(hidden)},
        "tokens": round(median([r["tokens"] for r in records])) if records else 0,
        "total_ms": round(median([r["total_ms"] for r in records if r["total_ms"]] or [0])),
    }


def open_failures(records: Records) -> Records:
    """Failed checks ECHO may look at."""
    _, held = cases()
    return [r for r in records if r["passed"] is False and r["case"] not in held]
