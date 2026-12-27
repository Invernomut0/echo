"""Consolidation sleep phase — synaptic pruning and memory consolidation.

Consolidation pipeline
----------------------
1. Load all active episodic memories.
2. **Synaptic deduplication** — find near-duplicate episodic memories via
   vector cosine similarity; keep the winner (highest salience × access_count),
   mark losers dormant (light) or delete them (deep/REM).
3. Promote high-salience episodic → semantic memories.
4. **Semantic dedup** — find near-duplicate semantic memories; keep the richer
   version (highest salience), delete redundant copies.
5. Back-fill missing embeddings.
6. Very-high salience memories → autobiographical note (self-reflection).
7. Pattern extraction from recent memories.
8. Apply time-based decay.
9. Mark dormant / prune weak memories.

Biological analogy
------------------
Steps 2 and 4 mirror **synaptic pruning** in the developing brain: redundant
connections (duplicate memories) are selectively eliminated so that the
surviving synapses (unique memories) are strengthened.  A memory that is
*similar but not identical* to an existing one is not purely redundant — it
may carry subtle contextual nuance — so we use a conservative similarity
threshold (0.92) for automatic pruning.  Pairs that are similar but not over
the threshold are left intact ("potentially valuable tomorrow, like gene reuse
in evolution").
"""

from __future__ import annotations
from echo.core.config import settings

import json
import logging
import math
from datetime import datetime, timezone

from echo.core.llm_client import llm
from echo.core.types import ConsolidationReport, MemoryEntry, MemoryType
from echo.memory.autobiographical import AutobiographicalMemoryStore
from echo.memory.episodic import EpisodicMemoryStore
from echo.memory.semantic import SemanticMemoryStore

logger = logging.getLogger(__name__)

# ── Similarity thresholds ──────────────────────────────────────────────────────
# Cosine similarity (0–1, 1 = identical).
# Pairs above HARD_DEDUP_SIM are true duplicates → always prune the weaker.
# Pairs between SOFT_DEDUP_SIM and HARD_DEDUP_SIM are near-duplicates →
#   pruned only in deep/REM cycles.
HARD_DEDUP_SIM: float = 0.97
SOFT_DEDUP_SIM: float = 0.92

# Max pairs to evaluate per cycle (cost guard)
# Bound the *candidate set*, not the pair count: capping pairs made the nested
# loop break out entirely after 300 comparisons, so only the newest memory was
# ever compared against anything (pairs (0, 1..300)) — a duplicate at indices
# (5, 6) was never found. 120 candidates is a full 7 140-pair scan, sub-second
# in pure Python, and it also caps how much gets embedded each cycle.
_MAX_CANDIDATES: int = 120


# ── Prompts ───────────────────────────────────────────────────────────────────

_PATTERN_PROMPT = """\
You are a memory consolidation system. Analyse the following recent memories
and extract 2-5 recurring themes or important patterns.

Memories:
{memories}

Respond ONLY with a JSON array of strings (themes/patterns), e.g.:
["theme1", "theme2"]"""

_AUTOBIO_PROMPT = """\
Based on this high-salience memory, write a brief (1 sentence) autobiographical note
that ECHO should retain about itself:

Memory: {content}

Autobiographical note:"""


# ── Dedup helpers ─────────────────────────────────────────────────────────────

def _cosine(a: list[float], b: list[float]) -> float:
    """Numpy-free cosine similarity between two equal-length vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _memory_score(mem: MemoryEntry) -> float:
    """Winner selection score: salience² × log(access_count + e).

    Squaring salience prevents high-access/low-salience memories from
    outlasting high-quality ones; log dampens runaway access counts.
    """
    ac = getattr(mem, "access_count", 0) or 0
    return (mem.salience ** 2) * math.log(ac + math.e)


async def _embed_memories(memories: list[MemoryEntry]) -> dict[str, list[float]]:
    """Return {memory_id: vector} for all memories. Batches 32 at a time."""
    vectors: dict[str, list[float]] = {}
    batch_size = 32
    for i in range(0, len(memories), batch_size):
        batch = memories[i : i + batch_size]
        texts = [m.content[:512] for m in batch]
        try:
            vecs = await llm.embed(texts)
            if vecs and len(vecs) == len(batch):
                for mem, vec in zip(batch, vecs):
                    if vec:
                        vectors[mem.id] = vec
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Dedup] embed batch failed: %s", exc)
    return vectors


def _find_duplicate_pairs(
    memories: list[MemoryEntry],
    vectors: dict[str, list[float]],
    threshold: float,
) -> list[tuple[str, str, float]]:
    """Return (winner_id, loser_id, similarity) for pairs above threshold.

    Winner = higher _memory_score(). Every pair within the first
    _MAX_CANDIDATES memories is compared.
    """
    ids = [m.id for m in memories if m.id in vectors][:_MAX_CANDIDATES]
    score = {m.id: _memory_score(m) for m in memories}
    pairs: list[tuple[str, str, float]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            sim = _cosine(vectors[ids[i]], vectors[ids[j]])
            if sim >= threshold:
                a, b = ids[i], ids[j]
                winner, loser = (a, b) if score[a] >= score[b] else (b, a)
                pairs.append((winner, loser, sim))
    return pairs


def _find_exact_duplicates(memories: list[MemoryEntry]) -> list[tuple[str, str, float]]:
    """Hash-based fallback dedup when embedding is unavailable.

    Groups memories by SHA-256 of their content; for each group of duplicates
    keeps the winner (highest _memory_score) and marks all others as losers.
    Returns the same (winner_id, loser_id, 1.0) format as _find_duplicate_pairs.
    """
    from hashlib import sha256

    score = {m.id: _memory_score(m) for m in memories}
    buckets: dict[str, list[str]] = {}
    for mem in memories:
        h = sha256(mem.content.encode()).hexdigest()
        buckets.setdefault(h, []).append(mem.id)

    pairs: list[tuple[str, str, float]] = []
    for group in buckets.values():
        if len(group) < 2:
            continue
        winner = max(group, key=lambda mid: score[mid])
        for mid in group:
            if mid != winner:
                pairs.append((winner, mid, 1.0))
    return pairs


# ── Main consolidation phase ──────────────────────────────────────────────────

class ConsolidationPhase:
    """Off-line consolidation: synaptic pruning, promotion, pattern extraction."""

    def __init__(self) -> None:
        self._episodic = EpisodicMemoryStore()
        self._semantic = SemanticMemoryStore()
        self._autobio = AutobiographicalMemoryStore()

    async def _dedup_episodic(
        self, memories: list[MemoryEntry], *, hard_prune: bool
    ) -> tuple[int, int, list]:
        """Synaptic pruning for episodic memories.

        Light cycle: silence only exact duplicates (sim ≥ HARD_DEDUP_SIM).
        Deep/REM: also remove strong near-duplicates (sim ≥ SOFT_DEDUP_SIM).

        Returns (pairs_found, memories_pruned, pair_snippets).
        """
        if len(memories) < 2:
            return 0, 0, []

        # Embed only the candidate slice: this ran over the entire store on every
        # light cycle (~300 s) to perform a few hundred comparisons.
        memories = memories[:_MAX_CANDIDATES]
        vectors = await _embed_memories(memories)
        threshold = SOFT_DEDUP_SIM if hard_prune else HARD_DEDUP_SIM
        if len(vectors) >= 2:
            pairs = _find_duplicate_pairs(memories, vectors, threshold)
        else:
            # Embedding unavailable (Ollama down) — fall back to exact hash dedup
            logger.debug("[Dedup·episodic] embedding unavailable, using hash fallback")
            pairs = _find_exact_duplicates(memories)
        if not pairs:
            return 0, 0, []

        id_to_mem = {m.id: m for m in memories}
        loser_ids = list({loser for _, loser, _ in pairs})
        logger.info(
            "[Synaptic pruning·episodic] %d duplicate pair(s) (sim≥%.2f) — "
            "%s %d memor%s",
            len(pairs), threshold,
            "deleting" if hard_prune else "silencing",
            len(loser_ids),
            "ies" if len(loser_ids) != 1 else "y",
        )

        if hard_prune:
            pruned = await self._episodic.delete_by_ids(loser_ids)
        else:
            pruned = await self._episodic.mark_dormant_by_ids(loser_ids)

        # Build deduped pair snippets for UI
        pair_snippets = []
        for winner_id, loser_id, _sim in pairs[:10]:
            w = id_to_mem.get(winner_id)
            l = id_to_mem.get(loser_id)
            if w and l:
                pair_snippets.append((w.content[:80], l.content[:80]))

        return len(pairs), pruned, pair_snippets

    async def _dedup_semantic(self, *, hard_prune: bool) -> tuple[int, int]:
        """Synaptic pruning for semantic memories.

        Always uses HARD threshold — semantic memories are already abstract;
        near-exact duplicates carry no contextual value.

        Returns (pairs_found, memories_deleted).
        """
        all_rows = await self._semantic._get_all_rows()
        if len(all_rows) < 2:
            return 0, 0

        proxies = [
            MemoryEntry(
                id=r.id,
                content=r.content,
                memory_type=MemoryType.SEMANTIC,
                salience=r.salience,
                decay_lambda=r.decay_lambda,
                tags=json.loads(r.tags or "[]"),
                embedding_id=r.embedding_id,
                access_count=r.access_count,
            )
            for r in all_rows
        ]

        proxies = proxies[:_MAX_CANDIDATES]
        vectors = await _embed_memories(proxies)
        # Semantic dedup always uses HARD threshold regardless of cycle type —
        # semantic memories are already abstract, even soft similarity is enough
        # to call something a duplicate. Only deep/REM cycle crosses SOFT.
        threshold = SOFT_DEDUP_SIM if hard_prune else HARD_DEDUP_SIM
        if len(vectors) >= 2:
            pairs = _find_duplicate_pairs(proxies, vectors, threshold)
        else:
            # Embedding unavailable — fall back to exact hash dedup
            logger.debug("[Dedup·semantic] embedding unavailable, using hash fallback")
            pairs = _find_exact_duplicates(proxies)
        if not pairs:
            return 0, 0

        loser_ids = list({loser for _, loser, _ in pairs})
        logger.info(
            "[Synaptic pruning·semantic] %d conceptual duplicate(s) (sim≥%.2f) — "
            "deleting %d",
            len(pairs), threshold, len(loser_ids),
        )

        deleted = 0
        for lid in loser_ids:
            if await self._semantic.delete(lid):
                deleted += 1

        return len(pairs), deleted

    async def run(self, elapsed_seconds: float = 300.0, *, prune: bool = False) -> ConsolidationReport:
        """Execute one full consolidation cycle.

        Args:
            elapsed_seconds: Real wall-clock seconds since the last decay run.
                Pass 0 to skip decay (e.g. in deep/REM cycles where the
                preceding light cycle already applied decay).
            prune: When True (deep/REM cycle) permanently delete sub-threshold
                and duplicate memories. When False (light cycle) only silence
                exact duplicates and mark weak memories as dormant.
        """
        report = ConsolidationReport(started_at=datetime.now(timezone.utc))
        from echo.memory.reindex import repair_missing_vectors

        # 1. Load all active episodic memories
        memories = await self._episodic.get_all(limit=500)
        report.memories_processed = len(memories)
        logger.info("Consolidation: processing %d episodic memories", len(memories))

        if not memories:
            report.re_embedded = (await repair_missing_vectors())["episodic"]
            report.finished_at = datetime.now(timezone.utc)
            return report

        # 2. Synaptic pruning — episodic deduplication
        ep_pairs, ep_pruned, ep_pair_snippets = await self._dedup_episodic(memories, hard_prune=prune)
        report.deduped_pairs.extend(ep_pair_snippets)

        # Refresh list after dedup (dormant ones excluded by default)
        if ep_pruned:
            memories = await self._episodic.get_all(limit=500)

        # 3. Promote high-salience episodic → semantic (skip already-promoted content)
        high_salience = [m for m in memories if m.salience >= 0.7]
        promoted = 0
        for mem in high_salience[:20]:
            # Direct DB lookup — more reliable than loading all semantic rows into a set
            # (which silently fails if >limit entries or get_all() throws)
            try:
                from echo.core.db import get_session_factory as _gsf  # noqa: PLC0415
                from echo.memory.semantic import SemanticRow as _SR  # noqa: PLC0415
                from sqlalchemy import select as _sel  # noqa: PLC0415
                _factory = _gsf()
                async with _factory() as _sess:
                    _exists = (await _sess.execute(
                        _sel(_SR.id).where(_SR.content == mem.content.strip()).limit(1)
                    )).scalars().first()
                if _exists:
                    logger.debug("Promotion skipped — already in semantic: %s…", mem.content[:60])
                    continue
            except Exception as _ex:  # noqa: BLE001
                logger.warning("Semantic existence check failed: %s — skipping promotion", _ex)
                continue
            try:
                await self._semantic.store(
                    content=mem.content,
                    salience=mem.salience,
                    tags=mem.tags,
                )
                promoted += 1
                report.promoted_snippets.append(mem.content[:120])
            except Exception as exc:  # noqa: BLE001
                logger.warning("Semantic promotion failed: %s", exc)
        report.memories_promoted = promoted

        # 4. Semantic deduplication (after promotion so new entries are included)
        sem_all_rows = await self._semantic._get_all_rows()
        report.semantic_processed = len(sem_all_rows)
        sem_pairs, sem_pruned = await self._dedup_semantic(hard_prune=prune)

        # 5. Back-fill vectors for memories missing embeddings
        report.re_embedded = (await repair_missing_vectors())["episodic"]

        # 6. Very high salience → autobiographical note
        very_high = [m for m in high_salience if m.salience >= 0.85 and m.self_relevance >= 0.7]
        for mem in very_high[:5]:
            try:
                raw = await llm.chat(
                    [{"role": "user", "content": _AUTOBIO_PROMPT.format(content=mem.content[:300])}],
                    temperature=0.4,
                    max_tokens=settings.llm_max_tokens_consolidation_dedup,
                )
                if raw.strip():
                    await self._autobio.store(raw.strip(), salience=0.9)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Autobio promotion failed: %s", exc)

        # 7. Pattern extraction — blend episodic + semantic for richer context
        try:
            ep_sample = "\n".join(f"- [episodic] {m.content[:120]}" for m in memories[:20])
            sem_sample = "\n".join(
                f"- [semantic] {r.content[:120]}" for r in sem_all_rows[:15]
            )
            sample = (ep_sample + "\n" + sem_sample).strip()
            raw_patterns = await llm.chat(
                [{"role": "user", "content": _PATTERN_PROMPT.format(memories=sample)}],
                temperature=0.3,
                max_tokens=settings.llm_max_tokens_consolidation_patterns,
            )
            start = raw_patterns.find("[")
            end = raw_patterns.rfind("]") + 1
            if start != -1 and end > 0:
                patterns = json.loads(raw_patterns[start:end])
                report.patterns_found = [str(p) for p in patterns]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Pattern extraction failed: %s", exc)

        # 8. Apply decay
        if elapsed_seconds > 0:
            await self._episodic.apply_decay(elapsed_seconds)
            await self._semantic.apply_decay(elapsed_seconds)

        # 9. Restructure or prune weak memories
        if prune:
            report.memories_pruned = await self._episodic.prune_weak()
        else:
            report.memories_pruned = await self._episodic.mark_dormant()

        report.episodic_deduped = ep_pruned
        report.semantic_deduped = sem_pruned
        total_deduped = ep_pruned + sem_pruned
        report.finished_at = datetime.now(timezone.utc)
        logger.info(
            "Consolidation complete: promoted=%d %s=%d re_embedded=%d "
            "deduped=%d(ep=%d sem=%d) patterns=%d",
            report.memories_promoted,
            "pruned" if prune else "dormant",
            report.memories_pruned,
            report.re_embedded,
            total_deduped, ep_pruned, sem_pruned,
            len(report.patterns_found),
        )
        return report
