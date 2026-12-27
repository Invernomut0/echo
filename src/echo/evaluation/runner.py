"""Run the evaluation cases against one configuration of ECHO, in this process.

Started by ``python -m echo.evaluation`` in a separate process whose working directory is
empty and whose database paths are temporary: ECHO's real memory is never read or written.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

VARIANTS: dict[str, str] = {
    "model": "the bare model, with the conversation but no memory and no agents",
    "memory": "ECHO without agents (AGENT_ROUTING=off)",
    "auto": "ECHO as configured by default (AGENT_ROUTING=auto)",
    "agents": "agents on every message (AGENT_ROUTING=always)",
}

_FLAGS = re.IGNORECASE


def load_cases() -> list[dict[str, Any]]:
    """The scripted conversations shipped with ECHO."""
    path = Path(__file__).with_name("cases.json")
    cases: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return cases


def check(turn: dict[str, Any], answer: str) -> bool | None:
    """Whether *answer* meets the turn's patterns; None if it has none."""
    expect, reject = turn.get("expect", []), turn.get("reject", [])
    if not expect and not reject:
        return None
    return all(re.search(p, answer, _FLAGS) for p in expect) and not any(
        re.search(p, answer, _FLAGS) for p in reject
    )


async def run_variant(variant: str, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Play *cases* in order and return one record per turn."""
    from echo.core import turn_metrics  # noqa: PLC0415 — after the environment is set
    from echo.core.config import settings  # noqa: PLC0415
    from echo.core.db import startup  # noqa: PLC0415
    from echo.core.llm_client import llm  # noqa: PLC0415
    from echo.core.pipeline import CognitivePipeline  # noqa: PLC0415
    from echo.self_model.metacognition import metacognitive_model  # noqa: PLC0415

    settings.telegram_enabled = False
    settings.agent_routing = {"memory": "off", "agents": "always"}.get(variant, "auto")  # type: ignore[assignment]
    await startup()
    await metacognitive_model.startup()
    pipeline = CognitivePipeline()
    await pipeline.identity_graph.load()

    records: list[dict[str, Any]] = []
    history: list[dict[str, str]] = []
    for case in cases:
        for turn in case["turns"]:
            if turn.get("new_session"):
                history = []
            metrics: turn_metrics.TurnMetrics | None = None
            error = None
            answer = ""
            try:
                if variant == "model":
                    metrics = turn_metrics.TurnMetrics("", "eval", "")
                    turn_metrics.track(metrics)
                    answer = await llm.chat([*history, {"role": "user", "content": turn["say"]}])
                else:
                    record = await pipeline.interact(turn["say"], history, source="eval")
                    answer = record.assistant_response
                    assert pipeline.last_turn is not None
                    metrics = pipeline.last_turn.metrics
            except Exception as exc:  # noqa: BLE001 — a failed answer is a result too
                error = f"{type(exc).__name__}: {exc}"[:300]
            history = [
                *history,
                {"role": "user", "content": turn["say"]},
                {"role": "assistant", "content": answer},
            ]
            records.append({
                "case": case["id"],
                "kind": case["kind"],
                "say": turn["say"],
                "answer": answer,
                "judge": turn.get("judge"),
                "passed": False if error and check(turn, "") is not None else check(turn, answer),
                "error": error,
                "llm_calls": metrics.llm_calls + metrics.followup_calls if metrics else 0,
                "tokens": metrics.prompt_tokens + metrics.completion_tokens if metrics else 0,
                "total_ms": metrics.total_ms if metrics else None,
            })
            status = {True: "ok", False: "FAIL", None: "-"}[records[-1]["passed"]]
            print(f"[{variant}] {case['id']}: {error or status}", file=sys.stderr, flush=True)
    return records
