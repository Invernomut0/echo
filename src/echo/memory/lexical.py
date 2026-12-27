"""Search by words when vector search doesn't cover a memory."""

from __future__ import annotations

import math
import re
from collections import Counter

from echo.core.types import MemoryEntry

RECENT_MEMORY_LIMIT = 400
_STEM = 5  # enough to join "allergica" and "allergie" without a dictionary
_COMMON = frozenset(
    "come cosa quale quali quando quanto quanti dove sono siamo hai avere essere della delle "
    "dello degli nella nelle sulla questo questa quello quella anche pero perche dire detto "
    "user echo that this what which when where with from have your about there their would".split()
)


def _stems(text: str) -> set[str]:
    words = re.findall(r"[^\W_]+", text.lower())
    return {w[:_STEM] for w in words if (len(w) > 3 or w.isdigit()) and w not in _COMMON}


def rank(query: str, entries: list[MemoryEntry], limit: int) -> list[MemoryEntry]:
    """The *entries* that share the rarest words with *query*, best first."""
    wanted = _stems(query)
    if not wanted:
        return []
    texts = [_stems(e.content) for e in entries]
    seen_in = Counter(word for words in texts for word in words & wanted)
    scored = [
        (sum(math.log(1 + len(entries) / seen_in[w]) for w in words & wanted), e.created_at, e)
        for words, e in zip(texts, entries, strict=True) if words & wanted
    ]
    scored.sort(key=lambda item: item[:2], reverse=True)
    return [entry for _, _, entry in scored[:limit]]


def excerpt(query: str, text: str) -> str:
    """Keep the most relevant part of a recall hit under the prompt's size limit."""
    limit = 300
    if len(text) <= limit:
        return text
    wanted = _stems(query)
    step = limit // 2
    windows = (text[start:start + limit] for start in range(0, len(text) - step, step))
    return max(windows, key=lambda window: len(wanted & _stems(window)))
