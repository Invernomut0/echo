"""Embedding backends, and the rule that a vector store only ever holds one model.

Vectors from different models are not comparable, even when their dimension matches. The
first backend that answers is therefore *pinned* next to the Chroma files, and only that
one is used from then on. If it goes away, memories are stored without a vector and
re-embedded later; they are never embedded with another model.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
from openai import AsyncOpenAI

from echo.core.config import settings

logger = logging.getLogger(__name__)

EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]

_HF_URL = "https://router.huggingface.co/hf-inference/models/{model}/pipeline/feature-extraction"

# paraphrase-multilingual-mpnet-base-v2 has a 512-token context: ~4 chars/token.
_MAX_CHARS = 1800

# How long an unreachable backend is left alone. Without it every message pays for the
# connection attempts of every backend that is not installed.
_RETRY_AFTER_S = 60.0


class EmbedCache:
    """LRU cache for embedding vectors with TTL expiry (event-loop only, not thread-safe)."""

    def __init__(self, max_size: int = 256, ttl_seconds: float = 300.0) -> None:
        self._cache: OrderedDict[str, tuple[list[float], float]] = OrderedDict()
        self.max_size = max_size
        self.ttl = ttl_seconds
        self._hits = 0
        self._misses = 0

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()

    def get(self, text: str) -> list[float] | None:
        key = self._key(text)
        entry = self._cache.get(key)
        if entry is None or time.monotonic() - entry[1] > self.ttl:
            self._cache.pop(key, None)
            self._misses += 1
            return None
        self._cache.move_to_end(key)
        self._hits += 1
        return entry[0]

    def put(self, text: str, vector: list[float]) -> None:
        if not vector:
            return
        key = self._key(text)
        self._cache[key] = (vector, time.monotonic())
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_size:
            self._cache.popitem(last=False)

    def clear(self) -> None:
        self._cache.clear()

    @property
    def stats(self) -> dict[str, float]:
        total = self._hits + self._misses
        return {
            "hits": self._hits,
            "misses": self._misses,
            "ratio": round(self._hits / total, 3) if total else 0,
            "size": len(self._cache),
        }


class EmbeddingService:
    """Embeds text with the pinned backend, choosing one the first time it is needed."""

    def __init__(self) -> None:
        self._cache = EmbedCache()
        self._down_until: dict[str, float] = {}
        self._pin: tuple[Path, str | None] | None = None

    # ── Backends ──────────────────────────────────────────────────────────────

    def backends(self) -> dict[str, EmbedFn]:
        """Configured backends by signature, in order of preference."""
        found: dict[str, EmbedFn] = {
            f"ollama:{settings.ollama_embedding_model}": self._ollama,
            f"lm_studio:{settings.lm_studio_embedding_model}": self._lm_studio,
        }
        if settings.hf_token:
            found[f"huggingface:{settings.hf_embedding_model}"] = self._huggingface
        return found

    async def _ollama(self, texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f"{settings.ollama_base_url}/api/embed",
                json={
                    "model": settings.ollama_embedding_model,
                    "input": [t[:_MAX_CHARS] for t in texts],
                },
            )
            resp.raise_for_status()
            vectors: list[list[float]] = resp.json().get("embeddings", [])
        return vectors

    async def _lm_studio(self, texts: list[str]) -> list[list[float]]:
        # No SDK retries: for a backend that is simply not running they only add delay.
        async with AsyncOpenAI(
            base_url=settings.lm_studio_base_url,
            api_key=settings.lm_studio_api_key,
            max_retries=0,
            timeout=60.0,
        ) as client:
            response = await client.embeddings.create(
                model=settings.lm_studio_embedding_model, input=texts
            )
        return [item.embedding for item in response.data]

    async def _huggingface(self, texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                _HF_URL.format(model=settings.hf_embedding_model),
                json={"inputs": texts},
                headers={"Authorization": f"Bearer {settings.hf_token}"},
            )
            resp.raise_for_status()
            vectors: list[list[float]] = resp.json()
        return vectors

    # ── Pin ───────────────────────────────────────────────────────────────────

    @staticmethod
    def _pin_path() -> Path:
        return Path(settings.chroma_path) / "embedding_backend.json"

    @property
    def pinned(self) -> str | None:
        """Signature of the backend whose vectors are in the store, if any."""
        path = self._pin_path()
        if self._pin is None or self._pin[0] != path:
            signature = None
            if path.exists():
                try:
                    signature = json.loads(path.read_text(encoding="utf-8"))["signature"]
                except (OSError, ValueError, KeyError) as exc:
                    logger.warning("Unreadable embedding pin %s: %s", path, exc)
            self._pin = (path, signature)
        return self._pin[1]

    def _set_pin(self, signature: str, dimension: int) -> None:
        path = self._pin_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"signature": signature, "dimension": dimension}), encoding="utf-8"
        )
        self._pin = (path, signature)
        logger.info("Embeddings: using %s (%d dimensions)", signature, dimension)

    def clear_pin(self) -> None:
        """Forget the pinned backend. Only valid together with emptying the store."""
        self._pin_path().unlink(missing_ok=True)
        self.reset()

    @property
    def pin_is_stale(self) -> bool:
        """True when the store was built with a model that is no longer configured."""
        return self.pinned is not None and self.pinned not in self.backends()

    def reset(self) -> None:
        """Drop everything remembered in process (after a settings change)."""
        self._cache.clear()
        self._down_until.clear()
        self._pin = None

    # ── Public API ────────────────────────────────────────────────────────────

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per text, or ``[]`` when the backend is unavailable."""
        if not texts:
            return []
        backends = self.backends()
        if self.pinned is not None:
            backends = {s: f for s, f in backends.items() if s == self.pinned}

        now = time.monotonic()
        for signature, call in backends.items():
            if self._down_until.get(signature, 0.0) > now:
                continue
            try:
                vectors = await call(texts)
                if len(vectors) != len(texts) or not vectors[0]:
                    raise ValueError(f"unexpected response ({len(vectors)} vectors)")
            except Exception as exc:  # noqa: BLE001 — any failure means "try the next one"
                self._down_until[signature] = time.monotonic() + _RETRY_AFTER_S
                log = logger.warning if signature == self.pinned else logger.info
                log("Embeddings: %s unavailable (%s: %s)", signature, type(exc).__name__, exc)
                continue
            if self.pinned is None:
                self._set_pin(signature, len(vectors[0]))
            return vectors
        return []

    async def embed_one(self, text: str) -> list[float]:
        """Embed one text, using the in-process cache."""
        cached = self._cache.get(text)
        if cached is not None:
            return cached
        vectors = await self.embed([text])
        result = vectors[0] if vectors else []
        self._cache.put(text, result)
        return result

    def status(self) -> dict[str, object]:
        """Whether semantic memory search currently works, for the UI."""
        now = time.monotonic()
        return {
            "backend": self.pinned,
            "available": self.pinned is not None
            and not self.pin_is_stale
            and self._down_until.get(self.pinned, 0.0) <= now,
            "configured": list(self.backends()),
        }


embeddings = EmbeddingService()
