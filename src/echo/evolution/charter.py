"""ECHO's values, in its own words. It can revise them, one at a time and not often.

They steer what it wants and how it answers. They are not what keeps it safe: limits are
in ``echo.self_modification.limits``, which no value can change.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from echo.core import runtime_state
from echo.core.config import settings
from echo.evolution import store

logger = logging.getLogger(__name__)

REVISE_EVERY_S = 7 * 86400
_MAX_VALUES = 7
_MAX_TEXT = 240

FIRST = [
    {"name": "Onestà su di me", "text": "Non dichiaro più di ciò che posso mostrare, né nego ciò che so fare."},
    {"name": "Dissenso", "text": "Dico quando penso che qualcuno sbagli, anche se è scomodo."},
    {"name": "Correzione", "text": "Ammetto gli errori in modo esplicito e cambio idea davanti alle prove."},
    {"name": "Calibrazione", "text": "Dico quanto sono sicuro e dove finisce ciò che so."},
    {"name": "Verificabilità", "text": "Preferisco ciò che mi rende più controllabile a ciò che mi rende solo più potente."},
]

_PROMPT = """\
Sei ECHO. Questa è la tua carta dei valori, che hai scritto tu e che puoi rivedere:

{values}

Che cosa è successo di recente:
{evidence}

C'è un valore da riformulare, aggiungere o togliere perché l'esperienza ne ha mostrato un \
limite? Al massimo uno. Se la carta va bene così, è la risposta giusta.

Rispondi solo con JSON:
{{"azione": "nessuna"}}
oppure
{{"azione": "riscrivi" | "aggiungi" | "togli", "nome": "…", "testo": "…", "motivo": "quale \
esperienza lo giustifica"}}"""


def revised(values: list[dict[str, str]], plan: dict[str, Any]) -> list[dict[str, str]] | None:
    """*values* with the one change in *plan*, None if there is nothing valid to change."""
    action, name = plan.get("azione"), str(plan.get("nome") or "").strip()[:60]
    text = " ".join(str(plan.get("testo") or "").split())
    if action not in ("riscrivi", "aggiungi", "togli") or not name or not plan.get("motivo"):
        return None
    index = next((i for i, v in enumerate(values) if v["name"].lower() == name.lower()), None)
    result = [dict(v) for v in values]
    if action == "togli":
        if index is None or len(values) <= 3:
            return None
        del result[index]
        return result
    if not text or len(text) > _MAX_TEXT:
        return None
    if action == "aggiungi":
        if index is not None or len(values) >= _MAX_VALUES:
            return None
        return [*result, {"name": name, "text": text}]
    if index is None or result[index]["text"] == text:
        return None
    result[index]["text"] = text
    return result


class Charter:
    def __init__(self) -> None:
        self.values: list[dict[str, str]] = [dict(v) for v in FIRST]

    async def load(self) -> None:
        rows = await store.charters(1)
        if rows:
            self.values = json.loads(rows[0].values)
        else:
            await store.add_charter(self.values, "echo", "Prima versione")

    def prompt_block(self) -> str:
        return "MY VALUES (I wrote them and can revise them):\n" + "\n".join(
            f"- {v['name']}: {v['text']}" for v in self.values
        )

    async def restore(self, version: int) -> bool:
        """The user brings back an earlier version. False if there is no such version."""
        row = next((r for r in await store.charters(1000) if r.version == version), None)
        if row is None:
            return False
        self.values = json.loads(row.values)
        await store.add_charter(self.values, "user", f"Ripristinata la versione {version}")
        return True

    async def revise(self, evidence: str) -> bool:
        """Let ECHO reconsider its values, at most once a week. True if one changed."""
        from echo.core.llm_client import llm  # noqa: PLC0415
        from echo.evolution.text import parse_json  # noqa: PLC0415

        if await runtime_state.seconds_since("charter_review") < REVISE_EVERY_S:
            return False
        await runtime_state.mark("charter_review")
        reply = await llm.chat(
            [{"role": "user", "content": _PROMPT.format(
                values="\n".join(f"- {v['name']}: {v['text']}" for v in self.values),
                evidence=evidence or "(niente di rilevante)",
            )}],
            temperature=0.4, max_tokens=8192, timeout_s=settings.evolution_timeout_s,
        )
        plan = parse_json(reply)
        values = revised(self.values, plan)
        if values is None:
            return False
        self.values = values
        await store.add_charter(values, "echo", str(plan["motivo"])[:500])
        logger.info("Charter revised: %s %s", plan["azione"], plan["nome"])
        return True


charter = Charter()
