"""Async database layer — SQLAlchemy (SQLite) + ChromaDB."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from pathlib import Path

import chromadb
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import ChromaError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from echo.core.config import settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# SQLAlchemy ORM base
# ---------------------------------------------------------------------------

class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# Engine + session factory (created lazily)
# ---------------------------------------------------------------------------

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        db_path: Path = settings.sqlite_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite+aiosqlite:///{db_path}"
        _engine = create_async_engine(url, echo=False, future=True)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=_get_engine(),
            expire_on_commit=False,
            class_=AsyncSession,
        )
    return _session_factory


# Schema changes to existing tables, oldest first. ``create_all`` only creates missing
# tables, so a new column on an old table needs an entry here. Never edit or reorder
# entries that were released: PRAGMA user_version counts how many a database has seen.
_MIGRATIONS: list[tuple[str, str, str]] = [
    # (table, column, definition)
    ("episodic_memories", "is_dormant", "INTEGER NOT NULL DEFAULT 0"),
    ("episodic_memories", "has_vector", "INTEGER NOT NULL DEFAULT 0"),
    ("goals", "metric", "TEXT NOT NULL DEFAULT '{}'"),
    ("goals", "outcome", "TEXT NOT NULL DEFAULT ''"),
    ("initiative_log", "ref", "TEXT NOT NULL DEFAULT ''"),
    ("turn_metrics", "question", "TEXT NOT NULL DEFAULT ''"),
    ("turn_metrics", "answer", "TEXT NOT NULL DEFAULT ''"),
    ("autonomy_beats", "kind", "VARCHAR NOT NULL DEFAULT ''"),
    ("autonomy_beats", "checklist", "VARCHAR NOT NULL DEFAULT '{}'"),
]


async def migrate(engine: AsyncEngine) -> int:
    """Bring an existing database up to date. Returns the number of columns added.

    All or nothing: a failure rolls back and stops the startup, instead of leaving ECHO
    running on a schema its code does not expect.
    """
    added = 0
    async with engine.begin() as conn:
        version = (await conn.execute(text("PRAGMA user_version"))).scalar_one()
        for table, column, definition in _MIGRATIONS[version:]:
            info = (await conn.execute(text(f"PRAGMA table_info({table})"))).all()
            if column not in {row[1] for row in info}:  # new databases already have it
                await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
                added += 1
        await conn.execute(text(f"PRAGMA user_version = {max(version, len(_MIGRATIONS))}"))
    if added:
        logger.info("Database migrated: %d column(s) added", added)
    return added


async def init_db() -> None:
    """Create all tables. Safe to call multiple times (CREATE IF NOT EXISTS)."""
    # Import all ORM Row classes so Base.metadata is fully populated before create_all.
    # New models must be added here to ensure their tables are created.
    import echo.memory.episodic  # noqa: F401
    import echo.memory.semantic  # noqa: F401
    import echo.memory.autobiographical  # noqa: F401
    import echo.memory.dream_store  # noqa: F401
    import echo.self_model.identity_graph  # noqa: F401
    import echo.self_model.meta_state  # noqa: F401
    import echo.memory.goals  # noqa: F401
    import echo.cron.models  # noqa: F401
    import echo.core.turn_metrics  # noqa: F401
    import echo.core.runtime_state  # noqa: F401
    import echo.self_model.metacognition  # noqa: F401
    import echo.evolution.store  # noqa: F401
    import echo.calibration.store  # noqa: F401
    import echo.pytools.store  # noqa: F401
    import echo.autonomy.store  # noqa: F401
    import echo.initiative.engine  # noqa: F401  — creates initiative_log table

    engine = _get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    # Enable WAL mode for better concurrency
    async with engine.connect() as conn:
        await conn.execute(text("PRAGMA journal_mode=WAL"))
        await conn.execute(text("PRAGMA synchronous=NORMAL"))
    await migrate(engine)
    logger.info("SQLite initialized at %s", settings.sqlite_path)


# ---------------------------------------------------------------------------
# ChromaDB client (persistent, embedded)
# ---------------------------------------------------------------------------

_chroma_client: chromadb.ClientAPI | None = None


def get_chroma_client() -> chromadb.ClientAPI:
    global _chroma_client
    if _chroma_client is None:
        chroma_path: Path = settings.chroma_path
        chroma_path.mkdir(parents=True, exist_ok=True)
        _chroma_client = chromadb.PersistentClient(
            path=str(chroma_path),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        logger.info("ChromaDB initialized at %s", chroma_path)
    return _chroma_client


_collections: dict[str, chromadb.Collection] = {}


def get_collection(name: str) -> chromadb.Collection:
    """Return (or create) a named ChromaDB collection.

    Stores must call this on each use rather than keep the handle: re-indexing replaces
    the collection, and a handle to the old one fails.
    """
    if name not in _collections:
        _collections[name] = get_chroma_client().get_or_create_collection(
            name=name, metadata={"hnsw:space": "cosine"}
        )
    return _collections[name]


def indexed_memory_heads(collection: chromadb.Collection) -> dict[str, str]:
    """Get the first indexed chunk per memory, including legacy bare IDs."""
    from echo.memory.chunker import memory_id_from_chunk_id

    heads: dict[str, str] = {}
    for cid in collection.get(include=[])["ids"]:
        mid = memory_id_from_chunk_id(cid)
        heads[mid] = min(cid, heads.get(mid, cid))
    return heads


async def existing_chunk_ids(name: str, candidates: Iterable[str | None]) -> set[str]:
    ids = list({cid for cid in candidates if cid})
    if not ids:
        return set()
    try:
        result = await asyncio.to_thread(get_collection(name).get, ids=ids, include=[])
    except (ChromaError, ValueError) as exc:
        logger.warning("Cannot check indexed chunks for %s; using word search: %s", name, exc)
        return set()
    return set(result["ids"])


def drop_collections(*names: str) -> None:
    """Delete collections. Emptying one is not enough: it keeps its vector dimension."""
    client = get_chroma_client()
    existing = {getattr(c, "name", c) for c in client.list_collections()}
    for name in names:
        _collections.pop(name, None)
        if name in existing:
            client.delete_collection(name)


# ---------------------------------------------------------------------------
# Top-level init called at startup
# ---------------------------------------------------------------------------

async def startup() -> None:
    await init_db()
    get_chroma_client()
    logger.info("Database layer ready")
