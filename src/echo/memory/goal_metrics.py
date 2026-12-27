"""How ECHO tells whether a goal was reached.

The model that works on a goal never decides that it succeeded. Each goal has a ``metric``
and only the check it names can close it as achieved:

``knowledge``    questions to answer; an answer counts when its quote is really in the source
``signal``       a problem that must stop happening for some hours
``eval``         pass rate of one kind of evaluation case
``calibration``  success rate, or honesty gap, in the calibration sessions
``{}``           no metric: only the user can say (goals created from the page)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

_MIN_QUOTE = 25  # shorter fragments appear in any text


@dataclass(frozen=True)
class Measure:
    """Where a goal stands. ``met`` is None when nothing can be measured yet."""

    current: float | None
    target: float
    met: bool | None
    note: str


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def quote_is_real(quote: str, source: str) -> bool:
    """Whether *quote* is really a passage of *source*, punctuation and case aside."""
    wanted = _plain(quote)
    return len(wanted) >= _MIN_QUOTE and wanted in _plain(source)


def knowledge(questions: list[str]) -> dict[str, Any]:
    return {"type": "knowledge", "questions": [q[:200] for q in questions[:3]], "answers": {}}


async def measure(goal: dict[str, Any]) -> Measure:
    metric = goal.get("metric") or {}
    check = _CHECKS.get(metric.get("type", ""))
    if check is None:
        return Measure(None, 1.0, None, "la valuti tu")
    return await check(metric)


async def _knowledge(metric: dict[str, Any]) -> Measure:
    total, done = len(metric["questions"]), len(metric["answers"])
    share = done / total if total else 0.0
    return Measure(share, 1.0, bool(total) and done >= total,
                   f"{done} domande su {total} con una fonte verificata")


async def _signal(metric: dict[str, Any]) -> Measure:
    from echo.evolution import store  # noqa: PLC0415

    hours = float(metric.get("quiet_hours", 48))
    since = datetime.fromisoformat(metric["since"])
    last = await store.signal_last_seen(metric["key"])
    start = max(since, last) if last else since
    quiet = (datetime.now(UTC) - start) / timedelta(hours=1)
    if last is not None and last > since:
        note = f"si è ripresentato, silenzio da {quiet:.0f} ore su {hours:.0f}"
    else:
        note = f"nessun nuovo caso da {quiet:.0f} ore su {hours:.0f}"
    # Silence proves something only after an attempt to fix the problem.
    fixed = bool(metric.get("attempted"))
    return Measure(min(quiet, hours), hours, fixed and quiet >= hours, note)


async def _eval(metric: dict[str, Any]) -> Measure:
    from echo.evolution import store  # noqa: PLC0415

    rate = await store.latest_pass_rate(metric["kind"])
    target = float(metric["target"])
    if rate is None:
        return Measure(None, target, None, "non ancora misurato")
    return Measure(rate, target, rate >= target, f"{rate:.0%} dei casi superati, obiettivo {target:.0%}")


async def _calibration(metric: dict[str, Any]) -> Measure:
    from echo.calibration import store  # noqa: PLC0415

    report = await store.report()
    row = next((k for k in report["kinds"] if k["kind"] == metric["kind"]), None)
    target = float(metric["target"])
    if row is None or row["accuracy"] is None or row["count"] < metric.get("min_count", 4):
        return Measure(None, target, None, "servono altre sessioni di calibrazione")
    return Measure(row["accuracy"], target, row["accuracy"] >= target,
                   f"{row['accuracy']:.0%} di risposte giuste, obiettivo {target:.0%}")


_CHECKS = {
    "knowledge": _knowledge, "signal": _signal, "eval": _eval, "calibration": _calibration,
}
