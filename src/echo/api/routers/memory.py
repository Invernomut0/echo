"""Memory router — /api/memory."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from echo.api.schemas import (
    ChunksResponse,
    MemoriesResponse,
    MemoryListItem,
    MemoryWithChunks,
    ResolveConflictRequest,
    ResolveConflictResponse,
    SemanticMemoriesResponse,
    VectorStoreStatus,
)
from echo.core.pipeline import pipeline
from echo.core.types import MemoryEntry
from echo.memory.reindex import reindex_vectors, repair_missing_vectors, vector_coverage
from echo.memory.semantic import SemanticMemoryStore

router = APIRouter(prefix="/api/memory", tags=["memory"])


def _to_item(m: MemoryEntry, *, truncate: bool = True) -> MemoryListItem:
    return MemoryListItem(
        id=m.id,
        content=m.content[:300] if truncate else m.content,
        memory_type=m.memory_type.value,
        salience=m.salience,
        current_strength=m.current_strength,
        created_at=m.created_at,
        tags=m.tags,
        is_dormant=m.is_dormant,
        has_vector=m.has_vector,
    )


# ── Static sub-paths FIRST (before /{memory_id} wildcard) ──────────────────

@router.get("/vectors", response_model=VectorStoreStatus)
async def vector_store_status() -> VectorStoreStatus:
    """ChromaDB vs SQLite coverage for episodic and semantic memories."""
    (ep_sqlite, ep_vector), (sem_sqlite, sem_vector) = await vector_coverage()

    def pct(vec: int, sql: int) -> float:
        return round(vec / sql * 100, 1) if sql else 0.0

    return VectorStoreStatus(
        episodic_sqlite_count=ep_sqlite,
        episodic_vector_count=ep_vector,
        semantic_sqlite_count=sem_sqlite,
        semantic_vector_count=sem_vector,
        episodic_coverage_pct=pct(ep_vector, ep_sqlite),
        semantic_coverage_pct=pct(sem_vector, sem_sqlite),
    )


@router.post("/reindex")
async def reindex() -> dict[str, object]:
    """Embed every memory again with the best embedding backend available now.

    Needed after switching to another backend on purpose: ECHO never mixes the vectors
    of two models, so it keeps waiting for the one the store was built with.
    """
    return await reindex_vectors()


@router.post("/repair")
async def repair() -> dict[str, dict[str, int]]:
    """Fill gaps without replacing existing vectors or changing embedding model."""
    return {"embedded": await repair_missing_vectors(episodic_limit=None)}


@router.get("/semantic", response_model=SemanticMemoriesResponse)
async def list_semantic_memories(
    limit: int = Query(default=50, ge=1, le=500),
) -> SemanticMemoriesResponse:
    sem = SemanticMemoryStore()
    memories = await sem.get_all(limit=limit)
    items = [_to_item(m) for m in memories]
    return SemanticMemoriesResponse(total=await sem.acount(), items=items)


@router.get("/chunks", response_model=ChunksResponse)
async def list_memory_chunks(
    limit: int = Query(default=200, ge=1, le=500),
) -> ChunksResponse:
    """Return all semantic memories with their ChromaDB chunk texts + embedding previews."""
    sem = SemanticMemoryStore()
    data = await sem.get_all_chunks(limit=limit)
    total_chunks = sum(m["chunk_count"] for m in data)
    return ChunksResponse(
        total_memories=len(data),
        total_chunks=total_chunks,
        memories=[MemoryWithChunks(**m) for m in data],
    )


@router.get("/search/{query}", response_model=MemoriesResponse)
async def search_memories(
    query: str, n: int = Query(default=5, ge=1, le=100),
) -> MemoriesResponse:
    memories = await pipeline.episodic.retrieve_similar(query, n_results=n)
    items = [_to_item(m) for m in memories]
    return MemoriesResponse(total=len(items), items=items)


@router.post("/resolve", response_model=ResolveConflictResponse)
async def resolve_conflict(body: ResolveConflictRequest) -> ResolveConflictResponse:
    """Resolve a memory conflict surfaced during consolidation.

    Called when the user decides which of two contradicting semantic memories
    is correct.  Deletes the ``delete_id`` memory from both ChromaDB and
    SQLite and keeps the ``keep_id`` memory untouched.

    The conflict candidates are provided by the ``memory_conflicts`` field in
    ``CONSOLIDATION_COMPLETE`` events (see the consolidation scheduler).
    """
    sem = SemanticMemoryStore()
    deleted = await sem.delete(body.delete_id)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"Memory {body.delete_id!r} not found or already deleted.",
        )
    return ResolveConflictResponse(
        deleted=True,
        delete_id=body.delete_id,
        keep_id=body.keep_id,
    )


# ── Generic paths (wildcard must come after static) ─────────────────────────

@router.get("", response_model=MemoriesResponse)
async def list_memories(
    limit: int = Query(default=50, ge=1, le=500),
) -> MemoriesResponse:
    memories = await pipeline.episodic.get_all(limit=limit)
    items = [_to_item(m) for m in memories]
    return MemoriesResponse(total=await pipeline.episodic.acount(), items=items)


@router.get("/{memory_id}", response_model=MemoryListItem)
async def get_memory(memory_id: str) -> MemoryListItem:
    mem = await pipeline.episodic.get_by_id(memory_id)
    if not mem:
        raise HTTPException(status_code=404, detail="Memory not found")
    return _to_item(mem, truncate=False)
