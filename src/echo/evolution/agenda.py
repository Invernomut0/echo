"""What is worth improving, most promising first.

Every entry comes from something that happened: an error in the log, a vote, a correction,
a failed check. ECHO's drives decide what matters more to it, and past trials how likely it
is to get anywhere: an area where nothing ever worked slowly gives way to the others.
"""

from __future__ import annotations

import logging
import re
import traceback
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from echo.core.revision import ROOT
from echo.core.types import DriveScores
from echo.evolution import store
from echo.evolution.fitness import Records, open_failures
from echo.evolution.store import SignalRow, TrialRow

_WINDOW = timedelta(days=7)
_OUTSIDE = frozenset({"httpx", "httpcore", "openai", "tenacity"})  # provider or network
_KIND_LABELS = {
    "recall": "Ricordare", "honesty": "Ammettere di non sapere",
    "instruction": "Seguire le istruzioni", "reasoning": "Ragionare",
}


@dataclass
class Opportunity:
    area: str  # stable name, shared by the trials that address it
    title: str
    evidence: str
    severity: float  # 0…1
    drive: str
    levers: tuple[str, ...]  # kinds of trial that can help, the one to try first first
    metric: dict[str, Any] = field(default_factory=dict)  # makes a goal of it
    score: float = 0.0

    def view(self) -> dict[str, Any]:
        return {"area": self.area, "title": self.title, "evidence": self.evidence[:1500],
                "score": round(self.score, 3), "levers": list(self.levers), "drive": self.drive}


# ── Noticing ──────────────────────────────────────────────────────────────────

class ErrorCollector(logging.Handler):
    """Counts what goes wrong inside ECHO, by the line it comes from.

    Kept in memory until the loop stores it: a log handler must not touch the database.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self._seen: dict[str, tuple[str, int]] = {}

    def emit(self, record: logging.LogRecord) -> None:
        # Only ECHO's own failures with a traceback: a warning in words may be a refusal,
        # a missing key or a network that is down, none of which it can fix in its code.
        if not record.name.startswith("echo.") or record.name.startswith("echo.evolution"):
            return
        error = record.exc_info[1] if record.exc_info else None
        if error is None or isinstance(error, (OSError, TimeoutError)):
            return
        if type(error).__module__.split(".")[0] in _OUTSIDE:
            return
        frames = [(Path(f.filename).resolve(), f.name) for f in traceback.extract_tb(error.__traceback__)]
        own = [(path, name) for path, name in frames if path.is_relative_to(ROOT / "src")]
        if not own:
            return
        path, function = own[-1][0].relative_to(ROOT).as_posix(), own[-1][1]
        key = f"error:{path}:{function}:{type(error).__name__}"
        text = re.sub(r'File "[^"]*?/(src/echo/)', r'File "\1', "".join(traceback.format_exception(error)))
        count = self._seen.get(key, ("", 0))[1]
        self._seen[key] = (text[-3500:], count + 1)

    async def save(self) -> None:
        seen, self._seen = self._seen, {}
        for key, (text, count) in seen.items():
            await store.signal("error", key, text, count)


_CORRECTION = re.compile(
    r"\b(hai sbagliato|ti sbagli|è sbagliato|non è (vero|corretto|giusto|quello che)|"
    r"non intendevo|non ti ho chiesto|ti avevo (già )?detto|you're wrong|that's wrong|"
    r"not what i (asked|meant))\b",
    re.IGNORECASE,
)


def is_correction(text: str) -> bool:
    return bool(_CORRECTION.search(text))


# ── Choosing ──────────────────────────────────────────────────────────────────

def _from_signals(rows: Sequence[SignalRow]) -> list[Opportunity]:
    found: list[Opportunity] = []
    for row in rows:
        if row.kind == "error":
            _, path, function, error = row.key.split(":", 3)
            found.append(Opportunity(
                area=row.key, title=f"{error} in {path.rsplit('/', 1)[-1]}, {function}()",
                evidence=f"Accaduto {row.count} volte, l'ultima {row.last_seen}.\n{row.detail}",
                severity=min(1.0, 0.45 + 0.1 * row.count), drive="coherence", levers=("code",),
                metric={"type": "signal", "key": row.key, "quiet_hours": 48},
            ))
        elif row.kind == "idea":
            found.append(Opportunity(
                area=row.key, title=row.detail.split("\n", 1)[0][:120], evidence=row.detail,
                severity=0.5, drive="curiosity", levers=("code", "params"),
            ))
    for kind, title in (("rating", "Risposte giudicate non utili"),
                        ("correction", "Risposte che l'utente ha dovuto correggere")):
        votes = [r for r in rows if r.kind == kind]
        if votes:
            found.append(Opportunity(
                area=kind, title=title, evidence="\n\n".join(r.detail for r in votes[:4]),
                severity=min(1.0, 0.4 + 0.15 * len(votes)), drive="competence",
                levers=("params",),
            ))
    return found


def _from_evaluation(records: Records) -> list[Opportunity]:
    totals = Counter(r["kind"] for r in records if r["passed"] is not None)
    passed = Counter(r["kind"] for r in records if r["passed"])
    failures: dict[str, Records] = {}
    for record in open_failures(records):
        failures.setdefault(record["kind"], []).append(record)
    return [
        Opportunity(
            area=f"eval:{kind}", title=f"{_KIND_LABELS.get(kind, kind)}: "
            f"{passed[kind]} prove superate su {totals[kind]}",
            evidence="\n\n".join(
                f"Domanda: {r['say']}\nRisposta: {(r['error'] or r['answer'])[:400]}" for r in rows[:4]
            ),
            severity=min(1.0, 1.5 * (1 - passed[kind] / totals[kind])), drive="competence",
            levers=("params", "code"),
            metric={"type": "eval", "kind": kind, "baseline": passed[kind] / totals[kind],
                    "target": min(1.0, round((passed[kind] + 1) / totals[kind], 3))},
        )
        for kind, rows in failures.items()
    ]


def _from_calibration(report: dict[str, Any]) -> list[Opportunity]:
    found = []
    for row in report["kinds"]:
        if row["count"] < 4 or row["accuracy"] is None or row["accuracy"] >= 0.7:
            continue
        found.append(Opportunity(
            area=f"calibration:{row['kind']}",
            title=f"Calibrazione, prove «{row['kind']}»: {row['accuracy']:.0%} giuste",
            evidence=f"Sicurezza dichiarata {row['confidence']:.0%}, riuscita {row['accuracy']:.0%} "
                     f"su {row['count']} prove.",
            severity=0.8 * (1 - row["accuracy"]), drive="coherence", levers=("params",),
            metric={"type": "calibration", "kind": row["kind"], "baseline": row["accuracy"],
                    "target": round(min(1.0, row["accuracy"] + 0.2), 2)},
        ))
    return found


def rank(
    found: list[Opportunity], trials: Sequence[TrialRow], drives: DriveScores
) -> list[Opportunity]:
    """Severity × what ECHO cares about × how often trials there have worked."""
    now = datetime.now(UTC)
    for item in found:
        past = [t for t in trials if t.area == item.area and t.status not in store.OPEN]
        # A trial that broke off says nothing about the area, but trying again at once
        # would only break off again.
        judged = [t for t in past if t.status != "failed"]
        promoted = sum(1 for t in judged if t.status == "promoted")
        chance = (promoted + 1) / (len(judged) + 2) * 2  # 1.0 when never tried
        recent = any(now - datetime.fromisoformat(t.created_at) < timedelta(hours=24) for t in past)
        care = 0.6 + 0.8 * getattr(drives, item.drive)
        if item.levers[0] == "code":  # a settled mind is slower to rewrite itself
            care *= 1.2 - 0.4 * drives.stability
        item.score = item.severity * care * chance * (0.4 if recent else 1.0)
    return sorted(found, key=lambda o: o.score, reverse=True)


def unsettled(rows: Sequence[SignalRow], trials: Sequence[TrialRow]) -> list[SignalRow]:
    """Signals not seen again since a change for them was promoted: the others are solved."""
    solved: dict[str, str] = {}
    for t in trials:
        if t.status == "promoted" and t.promoted_at:
            solved[t.area] = max(solved.get(t.area, ""), t.promoted_at)
    return [
        r for r in rows
        if r.last_seen > max(solved.get(r.key, ""), solved.get(r.kind, ""))
    ]


async def build(records: Records | None, drives: DriveScores) -> list[Opportunity]:
    from echo.calibration import store as calibration  # noqa: PLC0415

    trials = await store.trials(300)
    found = _from_signals(unsettled(await store.signals(_WINDOW), trials))
    if records:
        found += _from_evaluation(records)
    found += _from_calibration(await calibration.report())
    # Always there and never urgent: without it, ECHO would stop evolving once nothing
    # is visibly wrong.
    found.append(Opportunity(
        area="explore", title="Provare una regolazione diversa", severity=0.2,
        evidence="Nessun problema preciso: una piccola variazione per vedere se si può fare meglio.",
        drive="curiosity", levers=("params",),
    ))
    return rank(found, trials, drives)
