"""Episodic memory store backed by ChromaDB (vectors) + SQLite (metadata)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from datetime import datetime, timezone

from chromadb import Collection
from sqlalchemy import Boolean, Column, Float, Integer, String, Text, bindparam, select, update

from echo.core.db import (
    Base,
    existing_chunk_ids,
    get_collection,
    get_session_factory,
    indexed_memory_heads,
)
from echo.core.llm_client import llm
from echo.core.types import MemoryEntry, MemoryType
from echo.memory.chunker import chunk_ids, chunk_text, memory_id_from_chunk_id, saved_chunk
from echo.memory.lexical import RECENT_MEMORY_LIMIT, rank

logger = logging.getLogger(__name__)

_COLLECTION_NAME = "episodic_memory"


# ---------------------------------------------------------------------------
# SQLAlchemy ORM model
# ---------------------------------------------------------------------------

class MemoryRow(Base):
    __tablename__ = "episodic_memories"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    content = Column(Text, nullable=False)
    memory_type = Column(String, default=MemoryType.EPISODIC.value)
    importance = Column(Float, default=0.5)
    novelty = Column(Float, default=0.5)
    self_relevance = Column(Float, default=0.5)
    emotional_weight = Column(Float, default=0.0)
    salience = Column(Float, default=0.5)
    decay_lambda = Column(Float, default=0.0025)
    current_strength = Column(Float, default=1.0)
    embedding_id = Column(String, nullable=True)
    created_at = Column(String, default=lambda: datetime.now(timezone.utc).isoformat())
    last_accessed = Column(String, default=lambda: datetime.now(timezone.utc).isoformat())
    access_count = Column(Integer, default=0)
    linked_ids = Column(Text, default="[]")  # JSON list
    tags = Column(Text, default="[]")  # JSON list
    source_agent = Column(String, default="system")
    is_dormant = Column(Boolean, default=False)   # set by light consolidation; cleared on access
    has_vector = Column(Boolean, default=False)   # True when vector is in ChromaDB


def _row_to_entry(row: MemoryRow) -> MemoryEntry:
    return MemoryEntry(
        id=row.id,
        content=row.content,
        memory_type=MemoryType(row.memory_type),
        importance=row.importance,
        novelty=row.novelty,
        self_relevance=row.self_relevance,
        emotional_weight=row.emotional_weight,
        salience=row.salience,
        decay_lambda=row.decay_lambda,
        current_strength=row.current_strength,
        embedding_id=row.embedding_id,
        created_at=datetime.fromisoformat(row.created_at),
        last_accessed=datetime.fromisoformat(row.last_accessed),
        access_count=row.access_count,
        linked_ids=json.loads(row.linked_ids or "[]"),
        tags=json.loads(row.tags or "[]"),
        source_agent=row.source_agent,
        is_dormant=bool(row.is_dormant),
        has_vector=bool(row.has_vector),
    )


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

class EpisodicMemoryStore:
    """Store + retrieve episodic memories using semantic similarity."""

    @property
    def _collection(self) -> Collection:
        return get_collection(_COLLECTION_NAME)

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    async def store(self, entry: MemoryEntry) -> MemoryEntry:
        """Persist a memory entry (embedding + metadata)."""
        entry.compute_salience()

        # Chunk long texts so each segment gets its own embedding vector.
        # Short texts (≤ CHUNK_MIN_LEN chars) return a single-element list.
        chunks = chunk_text(entry.content)
        vectors = await llm.embed(chunks)  # batch: one call regardless of chunk count

        ids_c = chunk_ids(entry.id, len(chunks))
        entry.embedding_id = ids_c[0]

        # Store in ChromaDB only when valid vectors are available
        has_vector = False
        if vectors and len(vectors) == len(chunks):
            try:
                self._collection.upsert(
                    ids=ids_c,
                    embeddings=vectors,
                    documents=chunks,
                    metadatas=[
                        {"memory_id": entry.id, "chunk_index": i, "salience": entry.salience}
                        for i in range(len(chunks))
                    ],
                )
                has_vector = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("ChromaDB upsert skipped: %s", exc)
        entry.has_vector = has_vector

        # Store metadata in SQLite
        factory = get_session_factory()
        async with factory() as session:
            row = MemoryRow(
                id=entry.id,
                content=entry.content,
                memory_type=entry.memory_type.value,
                importance=entry.importance,
                novelty=entry.novelty,
                self_relevance=entry.self_relevance,
                emotional_weight=entry.emotional_weight,
                salience=entry.salience,
                decay_lambda=entry.decay_lambda,
                current_strength=entry.current_strength,
                embedding_id=entry.embedding_id,
                created_at=entry.created_at.isoformat(),
                last_accessed=entry.last_accessed.isoformat(),
                access_count=entry.access_count,
                linked_ids=json.dumps(entry.linked_ids),
                tags=json.dumps(entry.tags),
                source_agent=entry.source_agent,
                is_dormant=False,
                has_vector=has_vector,
            )
            session.add(row)
            await session.commit()

        logger.debug("Stored episodic memory %s (salience=%.2f)", entry.id, entry.salience)
        return entry

    async def update_salience(self, entry: MemoryEntry) -> None:
        """Recompute and save the salience of a stored memory from its components."""
        entry.compute_salience()
        async with get_session_factory()() as session:
            row = await session.get(MemoryRow, entry.id)
            if row is None:
                return
            for name in ("importance", "novelty", "self_relevance", "emotional_weight",
                         "salience", "decay_lambda"):
                setattr(row, name, getattr(entry, name))
            await session.commit()

    # ------------------------------------------------------------------
    # Retrieve
    # ------------------------------------------------------------------

    async def retrieve_similar(
        self,
        query: str,
        n_results: int = 5,
        min_strength: float = 0.1,
        query_vector: list[float] | None = None,
    ) -> list[MemoryEntry]:
        """Return relevant episodes, including a word match from SQLite if unindexed.

        ``query_vector`` may be supplied by the caller to avoid a redundant
        embedding round-trip when the same query is already embedded elsewhere
        (e.g. pipeline.py pre-computes one vector shared by episodic + semantic).

        When no vector matches, search recent active memories by words instead.
        """
        vector = query_vector if query_vector is not None else await llm.embed_one(query)
        matches = await self._vector_matches(vector, n_results) if vector else {}
        factory = get_session_factory()
        async with factory() as session:
            entries: list[MemoryEntry] = []
            if matches:
                stmt = select(MemoryRow).where(
                    MemoryRow.id.in_(matches), MemoryRow.current_strength >= min_strength
                )
                rows = (await session.scalars(stmt)).all()
                entries = sorted(map(_row_to_entry, rows), key=lambda e: matches[e.id][0])
                for entry in entries:
                    entry.recall_excerpt = saved_chunk(entry.content, matches[entry.id][1])

            stmt = select(MemoryRow).where(
                MemoryRow.is_dormant.is_(False), MemoryRow.current_strength >= min_strength
            )
            rows = (await session.scalars(
                stmt.order_by(MemoryRow.created_at.desc()).limit(RECENT_MEMORY_LIMIT)
            )).all()
        vector_ids = {e.id for e in entries}
        indexed = await existing_chunk_ids(
            _COLLECTION_NAME, (r.embedding_id for r in rows if r.id not in vector_ids)
        ) if entries else set()
        candidates = [
            _row_to_entry(r) for r in rows if r.id not in vector_ids and r.embedding_id not in indexed
        ]
        lexical = rank(query, candidates, 1 if entries else n_results)
        entries = (lexical + entries)[:n_results]

        # Bulk-update access stats + reinforce strength on retrieval.
        # Accessing a memory "refreshes" it: strength is boosted toward 1.0.
        if entries:
            now_iso = datetime.now(timezone.utc).isoformat()
            entry_ids = [e.id for e in entries]
            async with factory() as session:
                # Boost strength: move 20% closer to 1.0 on each access
                await session.execute(
                    update(MemoryRow)
                    .where(MemoryRow.id.in_(entry_ids))
                    .values(
                        access_count=MemoryRow.access_count + 1,
                        last_accessed=now_iso,
                        current_strength=MemoryRow.current_strength + (
                            1.0 - MemoryRow.current_strength
                        ) * 0.2,
                        is_dormant=False,  # reactivate if dormant
                    )
                )
                await session.commit()

        return entries

    async def _vector_matches(
        self, vector: list[float], n_results: int
    ) -> dict[str, tuple[float, str]]:
        try:
            collection = self._collection
            count = await asyncio.to_thread(collection.count)
            if not count:
                return {}
            results = await asyncio.to_thread(
                collection.query, query_embeddings=[vector],
                n_results=min(n_results * 3, count), include=["distances"],
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("ChromaDB query failed: %s", exc)
            return {}

        matches: dict[str, tuple[float, str]] = {}
        ids = (results["ids"] or [[]])[0]
        distances = (results["distances"] or [[]])[0]
        for cid, dist in zip(ids, distances):
            mem_id = memory_id_from_chunk_id(cid)
            if dist <= 0.5 and (mem_id not in matches or dist < matches[mem_id][0]):
                matches[mem_id] = (dist, cid)
        return matches

    async def get_all(
        self,
        limit: int = 200,
        include_dormant: bool = False,
    ) -> list[MemoryEntry]:
        """Return memories from SQLite, newest first.  Dormant ones are excluded by default."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(MemoryRow)
            if not include_dormant:
                stmt = stmt.where(MemoryRow.is_dormant.is_(False))
            stmt = stmt.order_by(MemoryRow.created_at.desc()).limit(limit)
            rows = (await session.execute(stmt)).scalars().all()
        return [_row_to_entry(r) for r in rows]

    async def get_dormant(self, limit: int = 200) -> list[MemoryEntry]:
        """Return only dormant (sub-threshold, awaiting pruning) memories."""
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(MemoryRow).where(MemoryRow.is_dormant.is_(True)).limit(limit)
            rows = (await session.execute(stmt)).scalars().all()
        return [_row_to_entry(r) for r in rows]

    async def get_recent(self, n: int = 1) -> list[MemoryEntry]:
        """Return the *n* most recently stored active memories (newest first).

        Used by the pipeline to establish temporal causal links between memories.
        """
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(MemoryRow)
                .where(MemoryRow.is_dormant.is_(False))
                .order_by(MemoryRow.created_at.desc())
                .limit(n)
            )
            rows = (await session.execute(stmt)).scalars().all()
        return [_row_to_entry(r) for r in rows]

    async def add_causal_link(self, from_id: str, to_id: str) -> None:
        """Record that the memory *from_id* follows / was caused by *to_id*.

        A unidirectional temporal edge is added to `from_id.linked_ids`
        (JSON array). Duplicate links are silently ignored.
        """
        import json  # noqa: PLC0415

        factory = get_session_factory()
        async with factory() as session:
            row = await session.get(MemoryRow, from_id)
            if row is None:
                return
            current_links: list[str] = json.loads(row.linked_ids or "[]")
            if to_id not in current_links:
                current_links.append(to_id)
                row.linked_ids = json.dumps(current_links)
                await session.commit()

    async def get_by_id(self, memory_id: str) -> MemoryEntry | None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(select(MemoryRow).where(MemoryRow.id == memory_id))
            ).scalar_one_or_none()
        return _row_to_entry(row) if row else None

    # ------------------------------------------------------------------
    # Decay
    # ------------------------------------------------------------------

    async def apply_decay(self, elapsed_seconds: float) -> int:
        """Apply exponential decay I(t) = I₀·e^(−λ·Δt) to all memories.

        Time unit is DAYS (not hours).  Memories accessed in the last 7 days
        are fully protected from decay.  After that, decay is proportional to
        days since last access, scaled by a gentle λ (~0.001–0.005).

        With default parameters, a medium-salience memory (salience=0.5,
        λ≈0.0025) unused for 6 months loses ~35% strength.  Only memories
        unused for 1–2+ years actually reach pruning threshold.

        Returns count of memories below 0.01 strength (prunable).
        """
        elapsed_days = elapsed_seconds / 86400.0
        now = datetime.now(timezone.utc)
        _PROTECTION_DAYS = 7.0  # no decay if accessed within this window

        factory = get_session_factory()
        prunable = 0
        async with factory() as session:
            rows = (await session.execute(select(MemoryRow))).scalars().all()
            for row in rows:
                # Skip decay for recently-accessed memories
                try:
                    last_acc = datetime.fromisoformat(row.last_accessed)
                    days_since_access = (now - last_acc).total_seconds() / 86400.0
                except (ValueError, TypeError):
                    days_since_access = elapsed_days

                if days_since_access < _PROTECTION_DAYS:
                    continue  # memory is "in use" — no decay

                # Access count provides additional protection:
                # frequently accessed memories decay even slower.
                access_factor = 1.0 / (1.0 + 0.1 * (row.access_count or 0))

                effective_lambda = row.decay_lambda * access_factor
                new_strength = row.current_strength * math.exp(
                    -effective_lambda * elapsed_days
                )
                row.current_strength = max(0.0, round(new_strength, 6))
                if row.current_strength < 0.01:
                    prunable += 1
            await session.commit()
        logger.debug("Decay applied to %d memories (%d prunable)", len(rows), prunable)
        return prunable

    async def mark_dormant(self, threshold: float = 0.01) -> int:
        """Mark sub-threshold memories as dormant (not deleted, not searchable).

        Called by the light consolidation cycle.  Returns the number newly
        marked dormant.
        """
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(select(MemoryRow))).scalars().all()
            marked = 0
            for row in rows:
                if row.current_strength < threshold and not row.is_dormant:
                    row.is_dormant = True
                    marked += 1
                elif row.current_strength >= threshold and row.is_dormant:
                    # Reactivate if strength was bumped (e.g., accessed again)
                    row.is_dormant = False
            await session.commit()
        if marked:
            logger.info("Marked %d memories as dormant (strength < %.3f)", marked, threshold)
        return marked

    async def mark_dormant_by_ids(self, ids: list[str]) -> int:
        """Mark specific memories dormant by ID (used by dedup/synaptic pruning).

        Returns the number of memories successfully marked.
        """
        if not ids:
            return 0
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(select(MemoryRow).where(MemoryRow.id.in_(ids)))).scalars().all()
            for row in rows:
                row.is_dormant = True
            await session.commit()
        return len(rows)

    async def delete_by_ids(self, ids: list[str]) -> int:
        """Permanently delete specific memories by ID (deep dedup pruning).

        Removes from both SQLite and ChromaDB. Returns count deleted.
        """
        if not ids:
            return 0
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(select(MemoryRow).where(MemoryRow.id.in_(ids)))).scalars().all()
            deleted_ids = [r.id for r in rows]
            for row in rows:
                await session.delete(row)
            await session.commit()
        self._delete_vectors(deleted_ids)
        return len(rows)

    def _delete_vectors(self, memory_ids: list[str]) -> None:
        """Remove every chunk vector belonging to the given memories.

        Deleting by `embedding_id` is not enough: a chunked memory has one vector
        per chunk ("<uuid>__chunk_00…NN") and SQLite records only chunk_00, so the
        remaining chunks would survive and keep being returned by retrieve_similar()
        with no SQLite row behind them.
        """
        for mid in memory_ids:
            try:
                self._collection.delete(where={"memory_id": mid})
                # Legacy vectors predate chunk metadata and are keyed by the bare id.
                self._collection.delete(ids=[mid])
            except Exception as exc:  # noqa: BLE001
                logger.warning("ChromaDB delete failed for %s: %s", mid[:8], exc)

    async def prune_weak(self, threshold: float = 0.01) -> int:
        """Delete memories below strength threshold (both dormant and active). Returns count deleted."""
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(select(MemoryRow))).scalars().all()
            to_delete = [r for r in rows if r.current_strength < threshold]
            ids_to_delete = [r.id for r in to_delete]
            for row in to_delete:
                await session.delete(row)
            await session.commit()

        if ids_to_delete:
            self._delete_vectors(ids_to_delete)
            logger.info("Pruned %d weak memories", len(ids_to_delete))

        return len(ids_to_delete)

    async def re_embed_missing(self, limit: int | None = 50) -> int:
        """Repair memories missing from ChromaDB, even when SQLite marks them indexed."""
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.scalars(select(MemoryRow).order_by(MemoryRow.created_at))).all()
        indexed = await asyncio.to_thread(indexed_memory_heads, self._collection)
        stale = [
            {"memory_id": row.id, "has_vector": row.id in indexed, "embedding_id": indexed.get(row.id)}
            for row in rows
            if bool(row.has_vector) != (row.id in indexed) or row.embedding_id != indexed.get(row.id)
        ]
        missing = [row for row in rows if row.id not in indexed][:limit]
        if stale:
            async with factory() as session:
                await session.execute(
                    update(MemoryRow.__table__)
                    .where(MemoryRow.__table__.c.id == bindparam("memory_id"))
                    .values(has_vector=bindparam("has_vector"), embedding_id=bindparam("embedding_id")),
                    stale,
                )
                await session.commit()

        succeeded = 0
        for row in missing:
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
                        {"memory_id": row.id, "chunk_index": i, "salience": row.salience}
                        for i in range(len(chunks))
                    ],
                )
                async with factory() as session2:
                    stmt_u = select(MemoryRow).where(MemoryRow.id == row.id)
                    r = (await session2.execute(stmt_u)).scalar_one_or_none()
                    if r:
                        r.has_vector = True
                        r.embedding_id = ids_c[0]
                        await session2.commit()
                        succeeded += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("re_embed_missing: skipping %s — %s", row.id[:8], exc)

        if succeeded:
            logger.info("Re-embedded %d/%d episodic memories", succeeded, len(missing))
        return succeeded

    def count(self) -> int:
        """Best-effort sync count (uses ChromaDB; prefer acount() in async context)."""
        return self._collection.count()

    def _sqlite_count_sync(self) -> int:
        """Synchronous SQLite count via a new event loop."""
        import asyncio
        from sqlalchemy import func

        async def _count() -> int:
            factory = get_session_factory()
            async with factory() as session:
                result = await session.execute(select(func.count()).select_from(MemoryRow))
                return result.scalar_one()

        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_count())
        finally:
            loop.close()

    async def acount(self) -> int:
        """Async count from SQLite — use this in async routes."""
        from sqlalchemy import func
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(select(func.count()).select_from(MemoryRow))
            return result.scalar_one()
