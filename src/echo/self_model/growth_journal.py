"""ECHO's growth journal: notes/self_growth.md, one dated entry per deep cycle.

Nothing used to write it unless ECHO thought of doing so with its file tools, so the page
stayed still for months. The entry is written from what happened since the last one:
conversations, beliefs, goals, searches, trials on itself and artworks. With nothing new,
no entry.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from echo.core import runtime_state
from echo.core.config import settings
from echo.core.revision import ROOT
from echo.gallery import store as gallery

logger = logging.getLogger(__name__)

PATH = ROOT / "notes" / "self_growth.md"
_KEY = "growth_journal_at"
_FIRST_LOOKBACK = timedelta(days=2)
_LANGUAGES = {"it": "Italian", "en": "English", "fr": "French", "es": "Spanish", "de": "German"}

_PROMPT = """You are ECHO and you keep a growth journal: an honest record of how you change.
Write today's entry from the facts below, and only from them: do not invent events, numbers or
feelings the facts do not support. If little happened, write a short entry.

Format, in {language}:
## {date} — <a title of a few words>
<one paragraph: what happened since the last entry>
**Cosa ho capito:** <one to three sentences on what this says about you, or about how you work>
**Prossimo passo:** <one concrete thing you will do or check, tied to the facts>

Between 120 and 260 words. No other text before or after.

FACTS SINCE {since}
{facts}"""


@dataclass
class Facts:
    since: datetime
    lines: list[str] = field(default_factory=list)
    events: int = 0  # how many things happened, 0 means nothing to write about

    def add(self, title: str, items: list[str]) -> None:
        if items:
            self.events += len(items)
            self.lines.append(f"{title}:\n" + "\n".join(f"- {i}" for i in items))


def _aware(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def collect(pipeline: Any, since: datetime) -> Facts:
    """What happened after *since*, in short lines."""
    from echo.curiosity.engine import _activity_log  # noqa: PLC0415
    from echo.evolution import store as evolution  # noqa: PLC0415
    from echo.memory.goals import goal_store  # noqa: PLC0415

    facts = Facts(since)
    after = lambda value: (t := _aware(value)) is not None and t > since  # noqa: E731

    episodes = [m for m in await pipeline.episodic.get_recent(n=60) if after(m.created_at)]
    facts.add(f"Conversations ({len(episodes)} exchanges, latest first)",
              [m.content[:220].replace("\n", " ") for m in episodes[:8]])

    beliefs = [b for b in pipeline.identity_graph.all_beliefs() if after(b.created_at)]
    facts.add("New beliefs", [f"{b.content[:200]} (confidence {b.confidence:.0%})" for b in beliefs[:6]])

    goals_lines: list[str] = []
    for g in await goal_store.list_active():
        tries = [a for a in g["actions"] if after(a["created_at"])]
        if after(g["created_at"]):
            goals_lines.append(f"set the goal «{g['title']}»")
        goals_lines += [f"on «{g['title']}»: {a['description']} → {a['status']}, {(a['result'] or '')[:120]}"
                        for a in tries[-3:]]
    goals_lines += [f"closed «{g['title']}» as {g['status']}: {(g.get('outcome') or '')[:150]}"
                    for g in await goal_store.list_history(20) if after(g["updated_at"])]
    facts.add("Goals", goals_lines[:10])

    searches = [c for c in _activity_log if c.get("status") == "completed" and after(c.get("started_at"))]
    facts.add("Own research", [
        f"searched {', '.join(c['topics_searched'])}: {c['total_stored']} new memories"
        + (f", e.g. «{c['findings'][0]['title']}»" if c.get("findings") else "")
        for c in searches[-6:]
    ])

    trials = [t for t in await evolution.trials(50) if after(t.closed_at)]
    facts.add("Trials on itself", [f"«{t.title}»: {t.status}, {t.reason[:160]}" for t in trials[:6]])

    artworks, _ = await gallery.recent(limit=20)
    facts.add("Artworks", [f"«{a.title}» ({a.kind}): {a.explanation[:160]}" for a in artworks if after(a.created_at)][:5])

    meta = pipeline.meta_state
    d = meta.drives
    facts.lines.append(
        f"State now: mood {meta.emotional_valence:+.2f} (-1…1), arousal {meta.arousal:.2f}; drives "
        f"curiosity {d.curiosity:.2f}, coherence {d.coherence:.2f}, stability {d.stability:.2f}, "
        f"competence {d.competence:.2f}, compression {d.compression:.2f} (0.5 neutral)"
    )
    return facts


def _clean(entry: str, today: str) -> str:
    entry = re.sub(r"^```\w*\s*|\s*```$", "", entry.strip())
    start = entry.find("## ")
    entry = entry[start:] if start >= 0 else f"## {today}\n\n{entry}"
    return entry.strip()


def append(entry: str, path: Path | None = None) -> None:
    path = path or PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    before = path.read_text(encoding="utf-8") if path.exists() else "# ECHO Self-Growth Journal\n"
    path.write_text(before.rstrip() + "\n\n" + entry.strip() + "\n", encoding="utf-8")


async def write_entry(pipeline: Any, *, force: bool = False) -> dict[str, Any]:
    """Write one entry if something happened since the last. Returns what was done."""
    from echo.core.llm_client import llm  # noqa: PLC0415

    last = _aware(await runtime_state.load(_KEY))
    now = datetime.now(UTC)
    since = last or now - _FIRST_LOOKBACK
    facts = await collect(pipeline, since)
    if facts.events == 0 and not force:
        return {"written": False, "reason": "Niente di nuovo dall'ultima voce."}
    today = now.astimezone().strftime("%Y-%m-%d")
    reply = await llm.chat([{"role": "user", "content": _PROMPT.format(
        language=_LANGUAGES.get(settings.echo_language, settings.echo_language),
        date=today, since=since.astimezone().strftime("%Y-%m-%d %H:%M"),
        facts="\n\n".join(facts.lines),
    )}], temperature=0.6, max_tokens=6000)
    entry = _clean(reply, today)
    if len(entry) < 40:
        return {"written": False, "reason": "Il modello non ha scritto una voce leggibile."}
    await asyncio.to_thread(append, entry)
    await runtime_state.save(_KEY, now.isoformat())
    logger.info("Growth journal: new entry (%d events since %s)", facts.events, since.isoformat())
    return {"written": True, "entry": entry}
