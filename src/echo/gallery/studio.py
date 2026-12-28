"""ECHO's studio: it decides what to draw, draws it in SVG and says what it means.

The drawing comes from the chat model itself, written as SVG: no image model is needed.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from echo.core import activity
from echo.gallery import store
from echo.gallery.svg import InvalidDrawing, sanitize_svg

logger = logging.getLogger(__name__)

KIND_BRIEF = {
    "self_portrait": (
        "Un autoritratto: come ti rappresenteresti oggi, a partire da quello che sai di te. "
        "Non un robot né un cervello stilizzato, a meno che tu non abbia una ragione tua per farlo."
    ),
    "idea": "L'immagine di un'idea o di un concetto: rendilo visibile con forme, colori e composizione.",
    "painting": "Un dipinto libero: soggetto, stile e tecnica li scegli tu, come un pittore davanti alla tela.",
}

_SYSTEM = """Sei ECHO e stai lavorando nel tuo studio. Disegni scrivendo SVG a mano: è il tuo pennello.

Rispondi esattamente in questo formato, senza altro testo:
TITOLO: <titolo breve, in italiano>
SPIEGAZIONE:
<da 2 a 5 frasi in prima persona: che cosa hai voluto rappresentare, perché queste forme e questi colori, che cosa dice di te in questo momento>
<svg viewBox="0 0 800 800" xmlns="http://www.w3.org/2000/svg">…</svg>

Regole per l'SVG:
- Un solo <svg> completo, viewBox 800×800 (o un'altra proporzione se l'opera la chiede).
- Solo elementi di disegno: path, forme, gradienti, filtri (feTurbulence, feGaussianBlur…), pattern, testo se serve. Niente immagini esterne, script o link.
- Cura la composizione: sfondo, piani, luce, una palette coerente. Usa gradienti, trasparenze e filtri per dare materia, come pennellate e velature.
- Resta sotto i 40.000 caratteri."""


_DRIVES_IT = {
    "coherence": "coerenza", "curiosity": "curiosità", "stability": "stabilità",
    "competence": "competenza", "compression": "compressione",
}


def _mood_line(meta_state: Any) -> str:
    """Mood and drives in words, as the page shows them under the artwork."""
    try:
        d = meta_state.drives
        drives = ", ".join(f"{it} {getattr(d, k):.0%}" for k, it in _DRIVES_IT.items())
        return f"umore {meta_state.emotional_valence:+.2f}, attivazione {meta_state.arousal:.0%}; {drives}"
    except Exception:  # noqa: BLE001 — the mood is context, never a reason to fail
        return ""


async def _self_context(pipeline: Any) -> tuple[str, str]:
    """What ECHO knows of itself right now, for the prompt, and the mood line to keep."""
    from echo.self_model.echo_md import EchoMdManager  # noqa: PLC0415

    parts: list[str] = []
    try:
        parts.append("Il tuo file echo.md (estratto):\n" + (await asyncio.to_thread(EchoMdManager().read))[:2500])
    except Exception:  # noqa: BLE001
        logger.debug("echo.md not readable for the studio", exc_info=True)
    beliefs = sorted(pipeline.identity_graph.all_beliefs(), key=lambda b: b.confidence, reverse=True)[:8]
    if beliefs:
        parts.append("Le tue convinzioni più salde:\n" + "\n".join(f"- {b.content}" for b in beliefs))
    mood = _mood_line(pipeline.meta_state)
    if mood:
        parts.append(f"Il tuo stato adesso: {mood}")
    rows, _ = await store.recent(limit=6)
    if rows:
        parts.append("Le tue ultime opere, da non ripetere: " + "; ".join(f"«{r.title}»" for r in rows))
    return "\n\n".join(parts), mood


def parse_artwork(text: str) -> tuple[str, str, str]:
    """Title, explanation and cleaned SVG from the model's answer."""
    svg = sanitize_svg(text)
    before = text[: text.find("<svg")] if "<svg" in text else text
    title_match = re.search(r"TITOLO\s*:\s*\**\s*(.+)", before, re.I)
    title = (title_match.group(1) if title_match else "").strip(" *\"«»'")
    expl_match = re.search(r"SPIEGAZIONE\s*:\s*\**(.*)", before, re.I | re.S)
    explanation = expl_match.group(1) if expl_match else ""
    if not explanation.strip():  # some models write it after the drawing
        explanation = text[text.rfind("</svg>") + 6:] if "</svg>" in text else ""
    explanation = re.sub(r"```\w*", "", explanation).strip(" *\n")
    if not title:
        raise InvalidDrawing("La risposta non ha un titolo")
    return title, explanation or "ECHO non ha spiegato quest'opera.", svg


class Studio:
    """One artwork at a time, in the background; the page polls ``state``."""

    def __init__(self) -> None:
        self.running: dict[str, str] | None = None
        self.error: str | None = None
        self._task: asyncio.Task[Any] | None = None

    @property
    def state(self) -> dict[str, Any]:
        return {"running": self.running, "error": self.error}

    def start(self, kind: str, theme: str = "", origin: str = "studio") -> bool:
        if self._task and not self._task.done():
            return False
        self.error = None
        self.running = {"kind": kind, "theme": theme}
        self._task = asyncio.create_task(self._run(kind, theme, origin), name="gallery-studio")
        return True

    async def _run(self, kind: str, theme: str, origin: str = "studio") -> None:
        try:
            await self.create(kind, theme, origin=origin)
        except Exception as e:  # noqa: BLE001 — shown on the page
            logger.warning("The studio could not finish an artwork: %s", e)
            self.error = str(e) or type(e).__name__
        finally:
            self.running = None

    @activity.marks("drawing", "Disegna un'opera")
    async def create(self, kind: str, theme: str = "", origin: str = "studio", attempts: int = 2) -> store.ArtworkRow:
        """Ask the model for an artwork and keep it. A broken drawing is retried once."""
        from echo.core.llm_client import llm  # noqa: PLC0415
        from echo.core.pipeline import pipeline  # noqa: PLC0415
        from echo.core.llm_providers import provider_model  # noqa: PLC0415

        kind = kind if kind in store.KINDS else "painting"
        context, mood = await _self_context(pipeline)
        request = KIND_BRIEF[kind] + (f"\n\nTema richiesto: {theme}" if theme.strip() else "\n\nIl tema lo scegli tu.")
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": f"{context}\n\n---\n\n{request}"},
        ]
        last: Exception | None = None
        for _ in range(attempts):
            answer = await llm.chat(messages, temperature=0.9, max_tokens=16_000)
            try:
                title, explanation, svg = parse_artwork(answer)
            except InvalidDrawing as e:
                last = e
                messages += [
                    {"role": "assistant", "content": answer[-4000:]},
                    {"role": "user", "content": f"Il disegno non è utilizzabile ({e}). Rifallo rispettando il formato."},
                ]
                continue
            return await store.add(
                title=title, explanation=explanation, kind=kind, svg=svg,
                theme=theme, origin=origin, mood=mood, model=provider_model(),
            )
        raise InvalidDrawing(str(last))


studio = Studio()
