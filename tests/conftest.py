"""Shared pytest fixtures."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# Point DB to tmp dirs during tests
_tmp_dir = tempfile.mkdtemp(prefix="echo_test_")


def pytest_configure(config):
    # Assigned, never setdefault: the ECHO server exports its whole .env to child
    # processes, so a pytest run started from there inherits the real SQLITE_PATH.
    # Keeping it would point the ``db`` fixture's drop_all at ECHO's memories.
    os.environ["SQLITE_PATH"] = str(Path(_tmp_dir) / "test.db")
    os.environ["CHROMA_PATH"] = str(Path(_tmp_dir) / "chroma")
    os.environ["CONSOLIDATION_INTERVAL_SECONDS"] = "9999"
    os.environ["MEMORY_DECAY_INTERVAL_SECONDS"] = "9999"


def assert_isolated(path: str | Path) -> None:
    """Raise unless *path* lives inside this session's temporary directory."""
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(Path(_tmp_dir).resolve()):
        raise RuntimeError(f"Refusing to run tests against a non-temporary store: {resolved}")


@pytest.fixture
async def db():
    """Initialise the DB for each test."""
    from echo.core.config import settings
    from echo.core.db import Base, _get_engine, init_db

    # Check the engine too: it is created once and may predate a settings change.
    engine = _get_engine()
    assert_isolated(engine.url.database)
    assert_isolated(settings.sqlite_path)
    assert_isolated(settings.chroma_path)

    await init_db()
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
def meta_state():
    from echo.core.types import MetaState

    return MetaState()


@pytest.fixture
def sample_memory():
    from echo.core.types import MemoryEntry

    entry = MemoryEntry(
        content="The capital of France is Paris.",
        importance=0.8,
        novelty=0.6,
        self_relevance=0.4,
        emotional_weight=0.1,
    )
    entry.compute_salience()
    return entry


def lm_studio_required(func):
    """Decorator to skip test if LM Studio is not available."""
    import functools

    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        from echo.core.llm_client import llm

        if not await llm.is_available():
            pytest.skip("LM Studio not available at localhost:1234")
        return await func(*args, **kwargs)

    return wrapper
