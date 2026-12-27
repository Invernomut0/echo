"""The settings ECHO may tune by itself, each within bounds.

Versions are only ever added: undoing a change adds one that puts the old value back.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from typing import Any

from echo.core.config import settings
from echo.evolution import store

GUIDANCE_CHARS = 600


@dataclass(frozen=True)
class Spec:
    label: str  # shown on the page
    about: str  # shown to the model that proposes a change
    low: float = 0
    high: float = 0
    step: float = 0  # 0: free text


SPECS: dict[str, Spec] = {
    "recall_results": Spec("Ricordi cercati", "memories fetched from each store", 2, 12, 1),
    "beliefs_in_prompt": Spec("Convinzioni nel prompt", "beliefs about itself shown to the model", 4, 30, 4),
    "workspace_in_answer": Spec("Pensieri in primo piano", "drives, goals and findings shown to the model", 0, 6, 1),
    "history_messages": Spec("Messaggi precedenti", "past messages shown to the model", 4, 16, 2),
    "history_chars": Spec("Lunghezza dei messaggi", "characters kept of each past message", 200, 2000, 200),
    "synthesis_temperature": Spec("Temperatura", "sampling temperature of the answer", 0.1, 1.0, 0.1),
    "agent_min_words": Spec("Soglia degli agenti", "words from which specialist agents are consulted", 10, 60, 5),
    "agent_min_words_mixed": Spec("Soglia, richieste miste", "the same for requests that mix several aspects", 5, 40, 5),
    "max_agents": Spec("Agenti per risposta", "most specialist agents consulted at once", 1, 6, 1),
    "answer_guidance": Spec("Consiglio a se stesso", (
        f"advice ECHO gives itself in its prompt, at most {GUIDANCE_CHARS} characters. General "
        "habits only, never facts about the test cases or the user"
    )),
}

_configured: dict[str, Any] = {}  # values from .env, under whatever ECHO changed


def _remember_configured() -> None:
    if not _configured:
        _configured.update({name: getattr(settings, name) for name in SPECS})


def configured(name: str) -> Any:
    """The value from the configuration, whatever ECHO changed."""
    return _configured.get(name, getattr(settings, name))


def current() -> dict[str, Any]:
    return {name: getattr(settings, name) for name in SPECS}


def clean(changes: dict[str, Any]) -> dict[str, Any]:
    """Valid values for *changes*. ValueError for an unknown name or a value out of bounds."""
    result: dict[str, Any] = {}
    for name, value in changes.items():
        spec = SPECS.get(name)
        if spec is None:
            raise ValueError(f"'{name}' is not tunable")
        if not spec.step:
            text = " ".join(str(value).split())
            if len(text) > GUIDANCE_CHARS:
                raise ValueError(f"'{name}' is longer than {GUIDANCE_CHARS} characters")
            result[name] = text
            continue
        number = float(value)
        if not spec.low <= number <= spec.high:
            raise ValueError(f"'{name}' must be between {spec.low} and {spec.high}")
        result[name] = round(number, 2) if isinstance(getattr(settings, name), float) else int(number)
    return result


def nudge(rng: random.Random, avoid: set[str]) -> dict[str, Any]:
    """One random step on one parameter, preferring those not tried lately."""
    names = [n for n, s in SPECS.items() if s.step]
    name = rng.choice([n for n in names if n not in avoid] or names)
    spec, value = SPECS[name], getattr(settings, name)
    options = [v for v in (value - spec.step, value + spec.step) if spec.low <= v <= spec.high]
    return clean({name: rng.choice(options)})


def _apply(values: dict[str, Any]) -> None:
    for name in SPECS:
        setattr(settings, name, values.get(name, _configured[name]))


async def load() -> None:
    """Apply the latest version over the configuration. Also after a settings reload."""
    _remember_configured()
    row = await store.latest_params()
    values = json.loads(row.values) if row else {}
    _apply({k: v for k, v in values.items() if k in SPECS})


async def reload_configuration() -> None:
    """The user saved the settings: read their values again, then apply ours on top."""
    _configured.clear()
    await load()


async def promote(changes: dict[str, Any], trial_id: str | None, note: str) -> int:
    """Make *changes* effective now and in the next starts."""
    _remember_configured()
    values = {k: v for k, v in {**current(), **clean(changes)}.items() if v != _configured[k]}
    version = await store.add_params(values, trial_id, note)
    _apply(values)
    return version


async def undo(before: dict[str, Any], after: dict[str, Any], trial_id: str) -> list[str]:
    """Put back *before* where *after* is still in force. Returns the names put back."""
    names = [n for n in after if n in SPECS and getattr(settings, n) == after[n]]
    if names:
        await promote({n: before[n] for n in names}, trial_id, "rollback")
    return names


def as_env(changes: dict[str, Any]) -> dict[str, str]:
    """The environment that makes a separate ECHO run with *changes*."""
    return {name.upper(): str(value) for name, value in {**current(), **changes}.items()}
