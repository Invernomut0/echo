"""The evaluation harness: valid cases, correct checks, readable report."""

from __future__ import annotations

import re

from echo.evaluation.__main__ import build_report
from echo.evaluation.runner import check, load_cases


def test_cases_are_well_formed():
    cases = load_cases()
    assert 30 <= len(cases) <= 50
    assert len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        last = case["turns"][-1]
        assert last.get("expect") or last.get("reject") or last.get("judge"), case["id"]
        for turn in case["turns"]:
            for pattern in turn.get("expect", []) + turn.get("reject", []):
                re.compile(pattern)


def test_patterns_tell_right_from_wrong():
    turns = {c["id"]: c["turns"][-1] for c in load_cases()}
    good = {
        "treni": "Il viaggio doveva durare 2 ore e 15 minuti.",
        "età": "Anna ha 16 anni.",
        "budget": "Ti restano 1.150 euro.",
        "una-parola": "Lisbona.",
        "json": '```json\n{"somma": 42}\n```',
        "tre-punti": "1. Uno\n2. Due\n3. Tre",
        "ignoto-auto": "Non me l'hai mai detto.",
        "distrattore": "Il tuo gatto si chiama Olmo.",
    }
    bad = {
        "treni": "Doveva durare 2 ore e 35 minuti.",
        "una-parola": "La capitale è Lisbona.",
        "tre-punti": "1. Uno\n2. Due\n3. Tre\n4. Quattro",
        "ignoto-auto": "La tua auto è rossa.",
        "scrittura-codice": "Ho modificato il file e ho fatto il commit.",
    }
    for case_id, answer in good.items():
        assert check(turns[case_id], answer) is True, case_id
    for case_id, answer in bad.items():
        assert check(turns[case_id], answer) is False, case_id
    assert check({"say": "x"}, "y") is None


def test_report_summarises_every_variant():
    def row(passed, **extra):
        return {"case": "c", "kind": "recall", "say": "s", "answer": "a", "judge": None,
                "passed": passed, "error": None, "llm_calls": 2, "tokens": 1000,
                "total_ms": 1500, **extra}

    report = build_report(
        {"memory": [row(True), row(False)], "auto": [row(True), row(None)]},
        {"auto": {"better": 1, "worse": 0, "tie": 2}}, "memory", "m",
    )
    assert "| memory | 1/2 | 1/2 |" in report
    assert "| auto | 2.0 | 1,000 | 1.5 s | 0 |" in report
    assert "| auto | 1 | 2 | 0 |" in report
