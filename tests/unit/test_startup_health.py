"""Regression tests for the 0.5.16 startup fixes."""

from __future__ import annotations

import asyncio

import pytest

from tests import conftest


def test_inherited_database_path_is_overridden(monkeypatch):
    for name in ("SQLITE_PATH", "CHROMA_PATH"):
        monkeypatch.setenv(name, "data/real")
    for name in ("CONSOLIDATION_INTERVAL_SECONDS", "MEMORY_DECAY_INTERVAL_SECONDS"):
        monkeypatch.setenv(name, "1")

    conftest.pytest_configure(None)

    import os

    conftest.assert_isolated(os.environ["SQLITE_PATH"])
    conftest.assert_isolated(os.environ["CHROMA_PATH"])


def test_real_database_is_refused():
    with pytest.raises(RuntimeError, match="Refusing"):
        conftest.assert_isolated("data/sqlite/echo.db")


async def test_probe_reports_provider_error(monkeypatch):
    from echo.core.llm_client import LLMClient

    client = LLMClient()

    async def reject(_request):
        raise RuntimeError("invalid key")
        yield

    monkeypatch.setattr(client, "_round", reject)
    result = await client.probe()

    assert result["available"] is False
    assert result["error"] == "RuntimeError: invalid key"


async def test_probe_times_out_and_is_cached(monkeypatch):
    from echo.core.llm_client import LLMClient

    client = LLMClient()
    calls = 0

    async def hang(_request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(60)
        yield

    monkeypatch.setattr(client, "_round", hang)
    first = await client.probe(timeout_s=0.01)
    second = await client.probe(timeout_s=0.01)

    assert "Timeout" in first["error"]
    assert second == first
    assert calls == 1


async def test_health_does_not_contact_the_provider(monkeypatch):
    from echo.api import server

    async def fail(*_args, **_kwargs):
        raise AssertionError("/health must not call the provider")

    monkeypatch.setattr(server.llm, "is_available", fail)
    monkeypatch.setattr(server.llm, "probe", fail)
    route = next(r for r in server.app.routes if getattr(r, "path", None) == "/health")
    response = await route.endpoint()

    assert response.status == "ok"
