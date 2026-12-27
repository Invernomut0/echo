"""Compare ECHO with simpler versions of itself on the same conversations.

    uv run python -m echo.evaluation                     # all cases, three variants
    uv run python -m echo.evaluation --kind recall       # one kind of case
    uv run python -m echo.evaluation --variants memory auto --limit 5

Uses the configured LLM provider, so it costs tokens: about 50 turns per variant. The
report goes to data/evaluations/.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from echo.evaluation.runner import VARIANTS, load_cases, run_variant

_JUDGE_PROMPT = """\
Confronta due risposte allo stesso messaggio. Criterio: {criterion}
La lunghezza non è un pregio in sé. Ignora l'ordine in cui le leggi.

MESSAGGIO:
{say}

RISPOSTA A:
{a}

RISPOSTA B:
{b}

Scrivi solo una lettera: A, B oppure P se sono pari."""


def _run_isolated(variant: str, case_ids: list[str]) -> list[dict[str, Any]]:
    """Run one variant in its own process, with its own empty memory."""
    from dotenv import dotenv_values  # noqa: PLC0415

    # The child starts elsewhere, so it needs the values of this project's .env.
    configured = {k: v for k, v in dotenv_values(".env").items() if v is not None}
    with tempfile.TemporaryDirectory(prefix="echo_eval_") as tmp:
        out = Path(tmp) / "result.json"
        env = {**configured, **os.environ}
        for name in ("SQLITE_PATH", "CHROMA_PATH", "ECHO_SQLITE_PATH", "ECHO_CHROMA_PATH"):
            env.pop(name, None)
        env |= {"SQLITE_PATH": f"{tmp}/echo.db", "CHROMA_PATH": f"{tmp}/chroma"}
        subprocess.run(  # noqa: S603
            [sys.executable, "-m", "echo.evaluation", "--child", variant, str(out), *case_ids],
            cwd=tmp, env=env, check=True,
        )
        records: list[dict[str, Any]] = json.loads(out.read_text(encoding="utf-8"))
        return records


async def _judge(
    records: dict[str, list[dict[str, Any]]], baseline: str
) -> dict[str, dict[str, int]]:
    """Blind pairwise comparison of the open answers against *baseline*.

    Each pair is judged in both orders and counts only if the verdict survives the swap,
    because models favour whichever answer they read first.
    """
    from echo.core.llm_client import llm  # noqa: PLC0415

    async def verdict(record: dict[str, Any], a: str, b: str) -> str:
        reply = await llm.chat(
            [{"role": "user", "content": _JUDGE_PROMPT.format(
                criterion=record["judge"], say=record["say"], a=a, b=b)}],
            temperature=0.0, max_tokens=1000,
        )
        return reply.strip().upper().strip("*. ")[:1]

    scores: dict[str, dict[str, int]] = {}
    for variant, rows in records.items():
        if variant == baseline:
            continue
        tally = {"better": 0, "worse": 0, "tie": 0}
        for ours, theirs in zip(rows, records[baseline], strict=True):
            if not ours["judge"] or ours["error"] or theirs["error"]:
                continue
            first = await verdict(ours, ours["answer"], theirs["answer"])
            second = await verdict(ours, theirs["answer"], ours["answer"])
            tally[{("A", "B"): "better", ("B", "A"): "worse"}.get((first, second), "tie")] += 1
        scores[variant] = tally
    return scores


def _interval(passed: int, total: int) -> str:
    """Bootstrap 90% interval of a pass rate, to keep small differences in proportion."""
    outcomes = [1] * passed + [0] * (total - passed)
    rng = random.Random(0)  # noqa: S311
    rates = sorted(sum(rng.choices(outcomes, k=total)) / total for _ in range(1000))
    return f"{rates[50]:.0%}–{rates[949]:.0%}"


def build_report(
    records: dict[str, list[dict[str, Any]]],
    judged: dict[str, dict[str, int]],
    baseline: str,
    model: str,
) -> str:
    """Markdown report: checks by kind, cost, judged comparisons, failures."""
    kinds = sorted({r["kind"] for rows in records.values() for r in rows if r["passed"] is not None})
    head = "| Variant | " + " | ".join(kinds) + " | all | 90% interval |"
    lines = [
        f"# ECHO evaluation, {datetime.now():%Y-%m-%d %H:%M}", "", f"Model: {model}", "",
        *(f"- **{v}**: {VARIANTS[v]}" for v in records), "",
        "## Automatic checks passed", "", head, "|---" * (len(kinds) + 3) + "|",
    ]
    for variant, rows in records.items():
        checked = [r for r in rows if r["passed"] is not None]
        cells = []
        for kind in kinds:
            of_kind = [r for r in checked if r["kind"] == kind]
            cells.append(f"{sum(r['passed'] for r in of_kind)}/{len(of_kind)}")
        passed = sum(r["passed"] for r in checked)
        spread = _interval(passed, len(checked)) if checked else "-"
        lines.append(
            f"| {variant} | " + " | ".join(cells) + f" | {passed}/{len(checked)} | {spread} |"
        )

    lines += ["", "## Cost per message", "",
              "| Variant | LLM calls | Tokens | Median time | Errors |", "|---|---|---|---|---|"]
    for variant, rows in records.items():
        times = [r["total_ms"] for r in rows if r["total_ms"]]
        lines.append(
            f"| {variant} | {sum(r['llm_calls'] for r in rows) / len(rows):.1f} "
            f"| {sum(r['tokens'] for r in rows) / len(rows):,.0f} "
            f"| {f'{median(times) / 1000:.1f} s' if times else '-'} "
            f"| {sum(1 for r in rows if r['error'])} |"
        )

    if judged:
        lines += ["", f"## Open questions, compared with `{baseline}`", "",
                  "Judged by the same model, blind and in both orders. Few cases: read it as a "
                  "hint, not a measurement.", "",
                  "| Variant | Better | Tie | Worse |", "|---|---|---|---|"]
        lines += [
            f"| {v} | {t['better']} | {t['tie']} | {t['worse']} |" for v, t in judged.items()
        ]

    failures = [(v, r) for v, rows in records.items() for r in rows if r["passed"] is False]
    if failures:
        lines += ["", "## Failed checks", ""]
        for variant, r in failures:
            answer = r["error"] or " ".join(r["answer"].split())[:200]
            lines.append(f"- `{variant}` {r['case']}: {r['say']} → {answer}")
    return "\n".join(lines) + "\n"


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--variants", nargs="+", choices=VARIANTS, default=["model", "memory", "auto"])
    parser.add_argument("--kind", choices=sorted({c["kind"] for c in load_cases()}))
    parser.add_argument("--limit", type=int, help="only the first N cases")
    parser.add_argument("--no-judge", action="store_true", help="skip the open questions' judge")
    parser.add_argument("--child", nargs="+", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.child:
        variant, out, *ids = args.child
        cases = [c for c in load_cases() if c["id"] in ids]
        Path(out).write_text(
            json.dumps(asyncio.run(run_variant(variant, cases)), ensure_ascii=False),
            encoding="utf-8",
        )
        return

    from echo.core.config import settings  # noqa: PLC0415
    from echo.core.llm_providers import provider_model  # noqa: PLC0415

    cases = [c for c in load_cases() if args.kind in (None, c["kind"])][: args.limit]
    variants = list(dict.fromkeys(args.variants))
    baseline = "memory" if "memory" in variants else variants[0]
    ids = [c["id"] for c in cases]
    records = {v: _run_isolated(v, ids) for v in variants}
    judged = {} if args.no_judge or len(variants) < 2 else asyncio.run(_judge(records, baseline))
    if not any(sum(t.values()) for t in judged.values()):
        judged = {}
    report = build_report(records, judged, baseline, f"{settings.llm_provider}/{provider_model()}")

    folder = Path("data/evaluations")
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d-%H%M%S}"
    (folder / f"{stem}.md").write_text(report, encoding="utf-8")
    (folder / f"{stem}.json").write_text(
        json.dumps({"records": records, "judged": judged}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(report)
    print(f"Saved to {folder / stem}.md")


if __name__ == "__main__":
    main()
