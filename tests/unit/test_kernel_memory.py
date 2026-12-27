"""MemKernel as the conversation memory: real store, fake chat model, word-matching search."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("memkernel")

from echo.core.config import settings  # noqa: E402
from echo.core.pipeline import CognitivePipeline, Turn  # noqa: E402
from echo.core.types import MemoryEntry  # noqa: E402
from echo.memory import kernel  # noqa: E402
from echo.memory.kernel import KernelMemory  # noqa: E402


def _reply(fact: str, src: str = "U", owner: str = "user") -> str:
    return json.dumps({"ops": [{
        "op": "ADD", "target_ids": [], "src": src, "owner": owner, "tier": "durable",
        "entities": ["Lorenzo"], "fact": fact, "turn_indices": [0],
    }]})


@pytest.fixture
def chat(monkeypatch):
    """The chat model. ``answer`` can be a string or an exception."""

    class Chat:
        answer: str | Exception = _reply("Lorenzo lavora a Milano e usa la porta 7443 per staging")
        calls: list[dict] = []

        async def __call__(self, messages, **options):
            self.calls.append({"messages": messages, **options})
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    fake = Chat()
    fake.calls = []
    monkeypatch.setattr(kernel.llm, "chat", fake)
    return fake


@pytest.fixture
async def memory(db, chat, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "memkernel_retrieval", "cpu_hash")
    monkeypatch.setattr(settings, "memkernel_path", tmp_path / "mk")
    monkeypatch.setattr(kernel, "_COMMIT_DELAY_S", 0.05)
    memory = KernelMemory()
    yield memory
    await memory.stop()


async def _started(memory: KernelMemory) -> None:
    memory.start()
    await memory._task
    assert memory.status == "ready", memory.error


async def _settled(memory: KernelMemory) -> None:
    for _ in range(200):
        if not memory._project.queue and not memory._project.dirty:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(memory._project.state())


NOW = datetime(2026, 12, 27, 10, tzinfo=UTC)


async def test_a_fact_is_extracted_and_recalled(memory, chat):
    await _started(memory)
    assert await memory.recall("dove lavora Lorenzo?", []) is None  # empty: ECHO's memory answers
    await memory.remember("Lavoro a Milano, staging è sulla porta 7443", "Ok!", NOW, [])
    await _settled(memory)

    found = await memory.recall("porta di staging", [])
    assert any("7443" in m.content for m in found)
    assert found[0].source_agent == "memkernel"
    assert "(2026-12-27) Lavoro a Milano" in chat.calls[0]["messages"][-1]["content"]
    assert chat.calls[0]["extra"]["response_format"]["type"] == "json_schema"
    assert any("7443" in item["text"] for item in (await memory.state())["items"])


async def test_facts_survive_a_restart_and_are_not_read_twice(memory, chat):
    await _started(memory)
    await memory.remember("Lavoro a Milano, porta 7443", "Ok!", NOW, [])
    await _settled(memory)
    await memory.stop()
    calls = len(chat.calls)
    await _started(memory)
    assert not memory._project.queue
    assert await memory.recall("porta 7443", [])
    assert len(chat.calls) == calls


async def test_exchanges_not_extracted_are_replayed_from_the_episodic_memory(memory, chat):
    from echo.memory.episodic import EpisodicMemoryStore

    store = EpisodicMemoryStore()
    for i in range(2):
        await store.store(MemoryEntry(
            content=f"User: messaggio {i}\nECHO: risposta {i}", source_agent="pipeline",
            created_at=NOW + timedelta(minutes=i),
        ))
    chat.answer = RuntimeError("LM Studio is off")
    await _started(memory)
    assert [job[1] for job in memory._project.queue] == [
        "(2026-12-27) messaggio 0", "(2026-12-27) messaggio 1"]
    await memory.stop()  # nothing was stored, so nothing may be marked as read

    chat.answer = _reply("Lorenzo ha mandato due messaggi di prova")
    await _started(memory)
    assert len(memory._sent) == 2
    await _settled(memory)
    await memory.remember("altro", "ok", NOW + timedelta(hours=1), [])
    assert memory._load_mark() == (NOW + timedelta(minutes=1)).isoformat()


async def test_what_was_just_said_elsewhere_is_known_before_extraction(memory, monkeypatch):
    monkeypatch.setattr(kernel, "_COMMIT_DELAY_S", 60)
    await _started(memory)
    await memory.remember("Domani parto per Roma", "Buon viaggio", NOW, [])
    found = await memory.recall("che faccio domani?", [])
    assert "Roma" in found[0].content
    # In the same conversation it is already in the history.
    assert await memory.recall("che faccio domani?", [
        {"role": "user", "content": "Domani parto per Roma"}]) is None
    for i in range(1, 5):
        await memory.remember(f"messaggio {i}", "ok", NOW + timedelta(minutes=i), [])
    assert await memory.recall("che faccio domani?", []) is None  # too far behind


async def test_stopping_does_not_wait_for_the_model(memory, monkeypatch):
    started = asyncio.Event()

    async def slow(*_a, **_k):
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(kernel.llm, "chat", slow)
    await _started(memory)
    await memory.remember("ciao", "ciao", NOW, [])
    await asyncio.wait_for(started.wait(), 5)
    await asyncio.wait_for(memory.stop(), 5)


async def test_a_model_without_json_schema_is_asked_again(memory, monkeypatch, chat):
    class Refused(Exception):
        status_code = 400

    async def picky(messages, **options):
        if "extra" in options:
            raise Refused("response_format unsupported")
        return chat.answer

    monkeypatch.setattr(kernel.llm, "chat", picky)
    await _started(memory)
    await memory.remember("Lavoro a Milano, porta 7443", "Ok!", NOW, [])
    await _settled(memory)
    assert await memory.recall("porta 7443", [])


async def test_without_the_models_echo_keeps_its_own_memory(memory, monkeypatch):
    monkeypatch.setattr(kernel, "missing_models", lambda: ["model.gguf"])
    memory.start()
    await memory._task
    assert memory.status == "missing_models"
    assert await memory.recall("ciao", []) is None
    await memory.remember("a", "b", NOW, [])
    assert (await memory.state())["items"] == []


async def test_the_pipeline_uses_the_facts(db, monkeypatch):
    fact = MemoryEntry(content="Lorenzo vive a Milano", source_agent="memkernel")

    async def recall(*_a):
        return [fact]

    async def no_vector(*_a):
        return []

    monkeypatch.setattr("echo.core.pipeline.kernel_memory.recall", recall)
    monkeypatch.setattr(kernel.llm, "embed_one", no_vector)
    turn = Turn("dove vivo?", [])
    await CognitivePipeline()._recall(turn)
    assert turn.memories == [fact]
    assert turn.memory_sources["memkernel"] == 1


def test_only_external_tools_are_remembered():
    turn = Turn("cerca", [])
    for name, state in [("fetch__fetch", "running"), ("fetch__fetch", "done"),
                        ("echo__list_beliefs", "done"), ("fetch__fetch", "failed")]:
        turn.note_tool({"kind": "tool", "name": name, "state": state, "result": "pagina"})
    turn.note_tool(None)
    assert turn.tool_results == [("fetch__fetch", "pagina")]


async def test_a_download_is_resumed_and_verified(monkeypatch, tmp_path):
    import hashlib

    import httpx

    body = b"abcdefgh" * 1000
    good = {"x-linked-etag": f'"{hashlib.sha256(body).hexdigest()}"'}
    ranges = []

    def serve(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(302, headers={**good, "location": "https://cdn.test/f"})
        ranges.append(request.headers.get("range"))
        start = int(ranges[-1][6:-1]) if ranges[-1] else 0
        return httpx.Response(206 if start else 200, content=body[start:])

    client = httpx.AsyncClient
    monkeypatch.setattr(kernel.httpx, "AsyncClient",
                        lambda **k: client(transport=httpx.MockTransport(serve), **k))
    monkeypatch.setattr(kernel, "MODELS_DIR", tmp_path)
    (tmp_path / "m.gguf.part").write_bytes(body[:100])
    await KernelMemory()._download("m.gguf", "https://hf.test/m.gguf")
    assert (tmp_path / "m.gguf").read_bytes() == body
    assert ranges == ["bytes=100-"]

    (tmp_path / "n.gguf.part").write_bytes(b"X" * 100)
    with pytest.raises(RuntimeError, match="corrupted"):
        await KernelMemory()._download("n.gguf", "https://hf.test/n.gguf")
    assert not (tmp_path / "n.gguf.part").exists()
