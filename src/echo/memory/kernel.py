"""Conversation memory backed by MemKernel (https://github.com/flufy3d/MemKernel, MIT).

MemKernel turns each exchange into short facts, corrects the ones that change and keeps
everything inside a file of fixed size. It runs inside this process: ECHO lends it the
configured chat model for the extraction, two small local models do the search.

ECHO's own stores keep being written, because reflection, dreams and the dashboards read
them. They also answer whenever MemKernel cannot: models not downloaded, package missing,
extraction failing or far behind.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from sqlalchemy import select

from echo.core.config import settings
from echo.core.db import get_session_factory
from echo.core.llm_client import llm
from echo.core.llm_providers import provider_model
from echo.core.types import MemoryEntry, MemoryType
from echo.core.user_activity import wait_if_generating

logger = logging.getLogger(__name__)

Status = Literal["off", "unsupported", "missing_models", "downloading", "starting", "ready", "error"]

SOURCE = "memkernel"
_PROJECT = "echo"
_CAPACITY_KB = 128
_COMMIT_DELAY_S = 20.0  # quick exchanges share one extraction call
_RECALL_TIMEOUT_S = 10.0
_MAX_HITS = 10
_MAX_PROFILE = 4
# Exchanges replayed at start: those MemKernel has not seen yet. Its queue holds 200 jobs.
_MAX_REPLAY = 100
# More waiting exchanges than this and ECHO's own memory knows more than MemKernel does.
_MAX_BEHIND = 3
_MAX_REPORT = 4000
# Reasoning models think inside max_tokens; without room for it the JSON never arrives.
_THINKING_ROOM = 4096
_LLM_TIMEOUT_S = 900.0

_HF = "https://huggingface.co"
MODELS: dict[str, str] = {
    "qwen3-embedding-0.6b-q8_0.gguf":
        f"{_HF}/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf",
    "qwen3-reranker-0.6b-q8_0.gguf":
        f"{_HF}/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF/resolve/main/qwen3-reranker-0.6b-q8_0.gguf",
}
MODELS_DIR = Path.home() / ".cache" / "memkernel" / "models"  # where MemKernel looks for them

_PROVENANCE = {"A": " (l'ha detto ECHO)", "T": " (da uno strumento)"}


class _EchoLLM:
    """The client MemKernel calls from its writer thread; the work happens on ECHO's loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._closing = threading.Event()
        self._running: set[Any] = set()
        self._plain: set[tuple[str, str]] = set()  # models that refuse response_format

    @property
    def model(self) -> str:
        return provider_model()

    def close(self) -> None:
        """Refuse new calls and abandon the running one, so that shutdown does not wait."""
        self._closing.set()
        for future in list(self._running):
            future.cancel()

    def chat(self, messages: list[dict[str, Any]], **options: Any) -> Any:
        from memkernel.llm import LLMResponse  # noqa: PLC0415 — optional package

        if self._closing.is_set():
            raise RuntimeError("ECHO is shutting down")
        future = asyncio.run_coroutine_threadsafe(self._ask(messages, options), self._loop)
        self._running.add(future)
        try:
            text = future.result(timeout=_LLM_TIMEOUT_S)
        except BaseException as exc:
            future.cancel()
            # CancelledError is not an Exception: MemKernel would lose its writer thread.
            raise RuntimeError(f"{type(exc).__name__}: {exc}") from None
        finally:
            self._running.discard(future)
        return LLMResponse(content=text, model=self.model)

    async def _ask(self, messages: list[dict[str, Any]], options: dict[str, Any]) -> str:
        await wait_if_generating()
        key = (settings.llm_provider, provider_model())
        shape = options.get("response_format")
        if settings.llm_provider == "anthropic" or key in self._plain:
            shape = None
        limits: dict[str, Any] = {
            "temperature": options.get("temperature") or 0.0,
            "max_tokens": (options.get("max_tokens") or 1024) + _THINKING_ROOM,
        }
        if shape is None:
            return await llm.chat(messages, **limits)
        try:
            return await llm.chat(messages, extra={"response_format": shape}, **limits)
        except Exception as exc:
            if getattr(exc, "status_code", None) not in (400, 422):
                raise
            logger.info("%s refuses response_format, asking for plain JSON", key[1])
            answer = await llm.chat(messages, **limits)
            self._plain.add(key)
            return answer


class KernelMemory:
    """Lifecycle, reads and writes of the MemKernel store."""

    def __init__(self) -> None:
        self.status: Status = "off"
        self.error: str | None = None
        self.download: dict[str, Any] | None = None  # {"file", "done", "total"}
        self._service: Any = None
        self._project: Any = None
        self._llm: _EchoLLM | None = None
        self._task: asyncio.Task[None] | None = None
        # Exchanges handed over and not known to be stored: (job, created_at)
        self._sent: deque[tuple[tuple[str, str, str], str]] = deque()
        self._last_sent = ""

    @property
    def data_dir(self) -> Path:
        return settings.memkernel_path

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Open the memory in the background: loading the models takes seconds."""
        if self._busy() or self.status == "ready":
            return
        self._task = asyncio.create_task(self._start(), name="memkernel-start")

    def _busy(self) -> bool:
        return self._task is not None and not self._task.done()

    async def _start(self) -> None:
        self.error = None
        if settings.memory_backend != "memkernel":
            self.status = "off"
            return
        try:
            import memkernel  # noqa: F401, PLC0415
        except Exception as exc:  # noqa: BLE001 — also a native library that does not load
            self.status, self.error = "unsupported", str(exc)
            logger.warning("MemKernel is not installed (%s): using ECHO's own memory", exc)
            return
        if missing_models():
            self.status = "missing_models"
            logger.info("MemKernel needs its search models: download them from the Memoria page")
            return
        self.status = "starting"
        opening = asyncio.ensure_future(asyncio.to_thread(self._open, asyncio.get_running_loop()))
        try:
            # Shielded: a thread cannot be cancelled, and stop() must close what it opened.
            await asyncio.shield(opening)
            await self._replay()
        except asyncio.CancelledError:
            await asyncio.gather(opening, return_exceptions=True)
            raise
        except Exception as exc:  # noqa: BLE001
            self.status, self.error = "error", f"{type(exc).__name__}: {exc}"[:300]
            logger.exception("MemKernel did not start: using ECHO's own memory")
            return
        self.status = "ready"
        logger.info("MemKernel ready, %d exchange(s) to read", len(self._sent))

    def _open(self, loop: asyncio.AbstractEventLoop) -> None:
        from memkernel.config import MemKernelConfig  # noqa: PLC0415
        from memkernel.serve import MemoryService  # noqa: PLC0415

        # "mock" only builds a client that is never called: _EchoLLM takes its place.
        config = MemKernelConfig.from_preset(_CAPACITY_KB, provider="mock")
        config.retrieval.backend = settings.memkernel_retrieval
        config.ops.tool_fallback_raw = False  # a failed extraction must not store raw pages
        service = MemoryService(config, self.data_dir, commit_delay=_COMMIT_DELAY_S)
        self._service = service
        service.llm = self._llm = _EchoLLM(loop)
        self._project = service.project(_PROJECT)

    async def stop(self) -> None:
        """Save and close. Exchanges not extracted yet are replayed at the next start."""
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self.status = "off"
        service, project = self._service, self._project
        self._service = self._project = None
        if service is None:
            return
        if self._llm is not None:
            self._llm.close()

        def close() -> None:
            if project is not None:
                with project.cond:
                    project.closing = True
                    project.cond.notify_all()
                project.thread.join()
                self._save_mark(project)
                project.queue = []  # or close() would try to extract them all
            service.close()

        await asyncio.to_thread(close)
        self._sent.clear()

    # ── Reading ───────────────────────────────────────────────────────────────

    async def recall(self, query: str, history: list[dict[str, str]]) -> list[MemoryEntry] | None:
        """What MemKernel knows about *query*, or None when ECHO's own memory should answer."""
        project = self._project
        if self.status != "ready" or project is None:
            return None
        waiting = [job for job in list(project.queue) if job[0] == "turn"]
        if len(waiting) > _MAX_BEHIND:
            return None
        try:
            hits, profile = await asyncio.wait_for(
                asyncio.to_thread(lambda: (project.recall(query, _MAX_HITS), project.profile())),
                timeout=_RECALL_TIMEOUT_S,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("MemKernel recall failed: %s: %s", type(exc).__name__, exc)
            return None

        found: dict[str, MemoryEntry] = {}
        for text in profile[:_MAX_PROFILE]:
            found[text] = _entry(text, importance=0.8)
        for hit in hits:
            note = " (superato)" if hit["superseded"] else _PROVENANCE.get(hit["src"], "")
            found.setdefault(hit["text"], _entry(hit["text"] + note, importance=0.6))
        # Said a moment ago, perhaps in another conversation, and not extracted yet.
        said = {m.get("content") for m in history}
        for _, user, assistant in waiting:
            if not said & {_undated(user), assistant}:
                found.setdefault(user, _entry(f"User: {user}\nECHO: {assistant}", importance=0.6))
        return list(found.values()) or None

    # ── Writing ───────────────────────────────────────────────────────────────

    async def remember(
        self, user: str, assistant: str, created_at: datetime, reports: list[tuple[str, str]]
    ) -> None:
        """Hand over one exchange, and what the tools answered during it."""
        when = created_at.isoformat()
        if self.status != "ready" or self._project is None or when <= self._last_sent:
            return  # not running: the next start replays it from the episodic memory
        self._send(user, assistant, when)
        if reports:
            text = "\n\n".join(f"[{tool}]\n{result}" for tool, result in reports)
            self._project.enqueue(("report", _clean(user)[:500], _clean(text)[:_MAX_REPORT]))
        self._save_mark(self._project)

    def _send(self, user: str, assistant: str, when: str) -> None:
        # MemKernel counts days, not dates: without one, "domani" would mean nothing later.
        job = ("turn", f"({when[:10]}) {_clean(user)}", _clean(assistant))
        self._project.enqueue(job)
        self._sent.append((job, when))
        self._last_sent = when

    async def _replay(self) -> None:
        """Send the exchanges held in the episodic memory that MemKernel never stored."""
        from echo.memory.episodic import MemoryRow  # noqa: PLC0415

        self._last_sent = self._load_mark()
        async with get_session_factory()() as session:
            rows = (await session.execute(
                select(MemoryRow.content, MemoryRow.created_at)
                .where(
                    MemoryRow.source_agent == "pipeline",
                    MemoryRow.content.like("User: %"),
                    MemoryRow.created_at > self._last_sent,
                )
                .order_by(MemoryRow.created_at.desc())
                .limit(_MAX_REPLAY)
            )).all()
        for content, when in reversed(rows):
            user, _, assistant = str(content).removeprefix("User: ").partition("\nECHO: ")
            if user.strip():
                self._send(user, assistant, str(when))

    @property
    def _mark_file(self) -> Path:
        return self.data_dir / "last_exchange.json"

    def _load_mark(self) -> str:
        try:
            return str(json.loads(self._mark_file.read_text(encoding="utf-8"))["created_at"])
        except (OSError, ValueError, KeyError):
            return ""

    def _save_mark(self, project: Any) -> None:
        """Note the last exchange that is safely in the store; later ones are replayed."""
        if not project.io_lock.acquire(blocking=False):
            return  # a commit is running, and it can take minutes: next time
        try:
            if project.dirty:
                return
            queued = {id(job) for job in list(project.queue)}
            mark = ""
            while self._sent and id(self._sent[0][0]) not in queued:
                mark = self._sent.popleft()[1]
        finally:
            project.io_lock.release()
        if mark:
            self._mark_file.write_text(json.dumps({"created_at": mark}), encoding="utf-8")

    # ── For the interface ─────────────────────────────────────────────────────

    async def state(self) -> dict[str, Any]:
        """Status, usage and stored facts."""
        out: dict[str, Any] = {
            "status": self.status,
            "error": self.error,
            "download": self.download,
            "models_dir": str(MODELS_DIR),
            "items": [],
        }
        project = self._project
        if self.status != "ready" or project is None:
            return out
        state = await asyncio.to_thread(project.state, True)
        usage = state["usage"]
        return out | {
            "pending": state["pending"],
            "failing": state["failing"],
            "dropped": state["dropped"],
            "last_error": state["last_error"] if state["failing"] else None,
            "capacity_kb": usage["capacity_kb"],
            "pressure": usage["pressure"],
            "items": state["items"],
        }

    # ── Model download ────────────────────────────────────────────────────────

    def install(self) -> bool:
        """Download the search models, then start. False if something is already running."""
        if self._busy() or self.status != "missing_models":
            return False
        self.status = "downloading"
        self._task = asyncio.create_task(self._install(), name="memkernel-download")
        return True

    async def _install(self) -> None:
        try:
            for name in missing_models():
                await self._download(name, MODELS[name])
        except asyncio.CancelledError:
            self.status = "missing_models"
            raise
        except Exception as exc:  # noqa: BLE001
            self.status = "missing_models"
            self.error = f"Download non riuscito. {type(exc).__name__}: {exc}"[:300]
            logger.warning("MemKernel model download failed: %s", exc)
            return
        finally:
            self.download = None
        await self._start()

    async def _download(self, name: str, url: str) -> None:
        """Fetch one file, resuming a partial one, and check it against the published hash."""
        await asyncio.to_thread(MODELS_DIR.mkdir, parents=True, exist_ok=True)
        part = MODELS_DIR / f"{name}.part"
        timeout = httpx.Timeout(30.0, read=60.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            head = await client.head(url, follow_redirects=False)
            if head.status_code >= 400:
                head.raise_for_status()
            sha256 = head.headers.get("x-linked-etag", "").strip('"')
            if len(sha256) != 64:
                raise RuntimeError("the site did not publish the checksum of the file")
            have = part.stat().st_size if part.exists() else 0
            headers = {"Range": f"bytes={have}-"} if have else {}
            async with client.stream("GET", url, headers=headers) as reply:
                if reply.status_code != 416:  # 416: the partial file is already complete
                    reply.raise_for_status()
                    if reply.status_code != 206:
                        have = 0
                    total = have + int(reply.headers.get("content-length", 0))
                    self.download = {"file": name, "done": have, "total": total}
                    with part.open("ab" if have else "wb") as out:
                        async for block in reply.aiter_bytes(1 << 20):
                            await asyncio.to_thread(out.write, block)
                            self.download["done"] += len(block)
        if await asyncio.to_thread(_sha256, part) != sha256:
            part.unlink()
            raise RuntimeError(f"{name} is corrupted, download it again")
        part.rename(MODELS_DIR / name)


def missing_models() -> list[str]:
    """The search models that MemKernel would not find."""
    if settings.memkernel_retrieval != "llama_cpp":
        return []
    from memkernel.embed import available_gguf, resolve_gguf_path  # noqa: PLC0415

    missing = []
    for name in MODELS:
        try:
            resolve_gguf_path(available_gguf(name))
        except FileNotFoundError:
            missing.append(name)
    return missing


def _entry(text: str, importance: float) -> MemoryEntry:
    entry = MemoryEntry(
        content=text, memory_type=MemoryType.SEMANTIC, importance=importance, source_agent=SOURCE
    )
    entry.compute_salience()
    return entry


def _clean(text: str) -> str:
    # Lone surrogates cannot cross into MemKernel's native code.
    return text.encode("utf-8", "replace").decode("utf-8")


def _undated(text: str) -> str:
    return text.partition(") ")[2]


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


kernel_memory = KernelMemory()
