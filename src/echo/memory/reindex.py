"""Repair missing vectors or rebuild the index when the embedding model changes."""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select, update

from echo.core.db import drop_collections, get_collection, get_session_factory, indexed_memory_heads
from echo.core.embeddings import embeddings
from echo.memory import autobiographical, episodic, semantic

logger = logging.getLogger(__name__)
_maintenance_lock = asyncio.Lock()


async def reindex_vectors() -> dict[str, object]:
    """Drop every vector and embed all memories again with the best available backend.

    The texts live in SQLite, so nothing is lost: if no backend answers, memories simply
    stay unsearchable by meaning until one does.
    """
    async with _maintenance_lock:
        return await _rebuild()


async def _rebuild() -> dict[str, object]:
    drop_collections(
        episodic._COLLECTION_NAME, semantic._COLLECTION_NAME, autobiographical._COLLECTION_NAME
    )
    embeddings.clear_pin()
    async with get_session_factory()() as session:
        await session.execute(update(episodic.MemoryRow).values(has_vector=False))
        await session.execute(update(semantic.SemanticRow).values(embedding_id=None))
        await session.execute(update(autobiographical.AutobioRow).values(embedding_id=None))
        await session.commit()

    counts = await _repair(episodic_limit=None)
    logger.info("Vector store rebuilt with %s: %s", embeddings.pinned, counts)
    return {"backend": embeddings.pinned, "embedded": counts}


async def _repair(episodic_limit: int | None) -> dict[str, int]:
    counts = {
        "semantic": await semantic.SemanticMemoryStore().backfill_embeddings(),
        "autobiographical": await autobiographical.AutobiographicalMemoryStore().re_embed_missing(),
        "episodic": await episodic.EpisodicMemoryStore().re_embed_missing(limit=episodic_limit),
    }
    if any(counts.values()):
        logger.info("Repaired missing embeddings with %s: %s", embeddings.pinned, counts)
    return counts


async def repair_missing_vectors(*, episodic_limit: int | None = 50) -> dict[str, int]:
    """Retry gaps during consolidation without dropping healthy vectors."""
    async with _maintenance_lock:
        return await _repair(episodic_limit=episodic_limit)


async def restore_vector_index() -> None:
    """At startup, keep the existing index unless the pinned model changed."""
    async with _maintenance_lock:
        if embeddings.pin_is_stale:
            logger.warning("Embedding model changed (was %s): re-indexing memories", embeddings.pinned)
            await _rebuild()
        else:
            await _repair(episodic_limit=None)


async def vector_coverage() -> tuple[tuple[int, int], tuple[int, int]]:
    """Return (saved, indexed) counts for episodes and facts, ignoring stale chunks."""
    async with get_session_factory()() as session:
        ep_ids = set(await session.scalars(select(episodic.MemoryRow.id)))
        sem_ids = set(await session.scalars(select(semantic.SemanticRow.id)))
    ep_index = await asyncio.to_thread(indexed_memory_heads, get_collection(episodic._COLLECTION_NAME))
    sem_index = await asyncio.to_thread(indexed_memory_heads, get_collection(semantic._COLLECTION_NAME))
    return (len(ep_ids), len(ep_ids & ep_index.keys())), (len(sem_ids), len(sem_ids & sem_index.keys()))
