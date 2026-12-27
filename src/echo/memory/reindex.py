"""Rebuild the vector store when the embedding model changes."""

from __future__ import annotations

import logging

from sqlalchemy import update

from echo.core.db import drop_collections, get_session_factory
from echo.core.embeddings import embeddings
from echo.memory import autobiographical, episodic, semantic

logger = logging.getLogger(__name__)


async def reindex_vectors() -> dict[str, object]:
    """Drop every vector and embed all memories again with the best available backend.

    The texts live in SQLite, so nothing is lost: if no backend answers, memories simply
    stay unsearchable by meaning until one does.
    """
    drop_collections(
        episodic._COLLECTION_NAME, semantic._COLLECTION_NAME, autobiographical._COLLECTION_NAME
    )
    embeddings.clear_pin()
    async with get_session_factory()() as session:
        await session.execute(update(episodic.MemoryRow).values(has_vector=False))
        await session.execute(update(semantic.SemanticRow).values(embedding_id=None))
        await session.execute(update(autobiographical.AutobioRow).values(embedding_id=None))
        await session.commit()

    counts = {
        "semantic": await semantic.SemanticMemoryStore().backfill_embeddings(),
        "autobiographical": await autobiographical.AutobiographicalMemoryStore().re_embed_missing(),
        "episodic": 0,
    }
    while done := await episodic.EpisodicMemoryStore().re_embed_missing():
        counts["episodic"] += done
    logger.info("Vector store rebuilt with %s: %s", embeddings.pinned, counts)
    return {"backend": embeddings.pinned, "embedded": counts}


async def reindex_if_stale() -> None:
    """Re-index at startup when the configured embedding model is not the stored one."""
    if embeddings.pin_is_stale:
        logger.warning("Embedding model changed (was %s): re-indexing memories", embeddings.pinned)
        await reindex_vectors()
