"""Autobiographical memory — long-running narrative self-representation."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone

from chromadb import Collection
from sqlalchemy import Column, Float, String, Text, select

from echo.core.db import Base, get_collection, get_session_factory, indexed_memory_heads
from echo.core.llm_client import llm
from echo.core.types import MemoryEntry, MemoryType
from echo.memory.chunker import chunk_ids, chunk_text, memory_id_from_chunk_id

logger = logging.getLogger(__name__)

_COLLECTION_NAME = "autobiographical_memory"


class AutobioRow(Base):
    __tablename__ = "autobiographical_memories"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    content = Column(Text, nullable=False)
    narrative_chapter = Column(String, default="general")
    salience = Column(Float, default=0.8)
    created_at = Column(String, default=lambda: datetime.now(timezone.utc).isoformat())
    embedding_id = Column(String, nullable=True)
    source_agent = Column(String, default="system")


class AutobiographicalMemoryStore:
    """Store key life-narrative events for the system's self-model."""

    @property
    def _collection(self) -> Collection:
        return get_collection(_COLLECTION_NAME)

    async def store(
        self,
        content: str,
        chapter: str = "general",
        salience: float = 0.8,
    ) -> MemoryEntry:
        entry_id = str(uuid.uuid4())

        # Chunk long texts so each segment gets its own embedding vector.
        chunks = chunk_text(content)
        vectors = await llm.embed(chunks)  # batch: one call regardless of chunk count

        ids_c = chunk_ids(entry_id, len(chunks))
        # Only record embedding_id once the vectors are actually in ChromaDB, as
        # semantic.store() does: claiming an id that was never written makes the row
        # look embedded, so nothing ever re-embeds it and that chapter of the
        # self-narrative stays permanently unreachable by retrieve_similar.
        embedding_id: str | None = None
        if vectors and len(vectors) == len(chunks):
            try:
                self._collection.upsert(
                    ids=ids_c,
                    embeddings=vectors,
                    documents=chunks,
                    metadatas=[
                        {"memory_id": entry_id, "chunk_index": i, "chapter": chapter, "salience": salience}
                        for i in range(len(chunks))
                    ],
                )
                embedding_id = ids_c[0]
            except Exception as exc:  # noqa: BLE001
                logger.warning("ChromaDB upsert skipped for autobiographical %s: %s", entry_id[:8], exc)

        factory = get_session_factory()
        async with factory() as session:
            row = AutobioRow(
                id=entry_id,
                content=content,
                narrative_chapter=chapter,
                salience=salience,
                embedding_id=embedding_id,
            )
            session.add(row)
            await session.commit()

        return MemoryEntry(
            id=entry_id,
            content=content,
            memory_type=MemoryType.AUTOBIOGRAPHICAL,
            salience=salience,
            self_relevance=1.0,
            embedding_id=embedding_id,
        )

    async def re_embed_missing(self) -> int:
        """Repair entries missing from ChromaDB. Returns how many succeeded."""
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.scalars(select(AutobioRow))).all()
        indexed = await asyncio.to_thread(indexed_memory_heads, self._collection)
        done = 0
        for row in rows:
            if row.id in indexed:
                continue
            try:
                chunks = chunk_text(row.content)
                vectors = await llm.embed(chunks)
                if not vectors:
                    break
                if len(vectors) != len(chunks):
                    logger.warning("Re-embed returned an incomplete batch for %s", row.id[:8])
                    continue
                ids_c = chunk_ids(row.id, len(chunks))
                self._collection.upsert(
                    ids=ids_c,
                    embeddings=vectors,
                    documents=chunks,
                    metadatas=[
                        {"memory_id": row.id, "chunk_index": i,
                         "chapter": row.narrative_chapter, "salience": row.salience}
                        for i in range(len(chunks))
                    ],
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Autobiographical vector repair failed for %s: %s", row.id[:8], exc)
                continue
            async with factory() as session:
                current = await session.get(AutobioRow, row.id)
                if current is not None:
                    current.embedding_id = ids_c[0]
                    await session.commit()
                    done += 1
        return done

    async def get_narrative(self, chapter: str | None = None) -> list[MemoryEntry]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(AutobioRow)
            if chapter:
                stmt = stmt.where(AutobioRow.narrative_chapter == chapter)
            rows = (await session.execute(stmt)).scalars().all()

        return [
            MemoryEntry(
                id=r.id,
                content=r.content,
                memory_type=MemoryType.AUTOBIOGRAPHICAL,
                salience=r.salience,
                self_relevance=1.0,
                created_at=datetime.fromisoformat(r.created_at),
                embedding_id=r.embedding_id,
            )
            for r in rows
        ]

    async def retrieve_similar(self, query: str, n_results: int = 3) -> list[MemoryEntry]:
        col_count = self._collection.count()
        if col_count == 0:
            return []
        vector = await llm.embed_one(query)
        if not vector:
            return []
        results = self._collection.query(
            query_embeddings=[vector],
            # Request n*3 raw chunk results so dedup still yields n unique memories
            n_results=min(n_results * 3, col_count),
            include=["documents", "metadatas", "distances"],
        )
        ids_r = results.get("ids", [[]])[0]
        docs = results.get("documents", [[]])[0]
        metas = results.get("metadatas", [[]])[0]
        dists = results.get("distances", [[]])[0]

        # Deduplicate chunk results → keep the best-matching chunk per memory.
        best_chunk: dict[str, tuple[str, dict, float]] = {}  # mem_id → (doc, meta, dist)
        for cid, doc, meta, dist in zip(ids_r, docs, metas, dists):
            mem_id = meta.get("memory_id") or memory_id_from_chunk_id(cid)
            if mem_id not in best_chunk or dist < best_chunk[mem_id][2]:
                best_chunk[mem_id] = (doc, meta, dist)

        return [
            MemoryEntry(
                content=doc,
                memory_type=MemoryType.AUTOBIOGRAPHICAL,
                salience=meta.get("salience", 0.8),
                self_relevance=1.0,
            )
            for doc, meta, _dist in best_chunk.values()
        ][:n_results]
