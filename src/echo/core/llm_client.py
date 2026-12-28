"""LLM client: retries, rate limiting, accounting and the tool loop.

The wire formats live in :mod:`echo.core.llm_providers`, embeddings in
:mod:`echo.core.embeddings`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

import httpx
from openai import APIConnectionError, APITimeoutError, InternalServerError, RateLimitError
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from echo.core import activity
from echo.core.config import settings
from echo.core.embeddings import embeddings
from echo.core.llm_providers import (
    ChatRequest,
    Thinking,
    ToolRequest,
    Usage,
    current_provider,
    http_client,
    provider_model,
)
from echo.core.turn_metrics import record_llm_call
from echo.core.turn_steps import Step, agent_thinking, clip

logger = logging.getLogger(__name__)


def _select_request_tools(mcp_manager: Any, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pick the tool schemas to attach to a chat request.

    Ranks the connected MCP tools against the last user message and caps the
    result at ``settings.llm_max_tools``. Without this cap a rich MCP setup
    ships 100+ JSON schemas (~20k tokens) on *every* turn, which dwarfs the
    conversation itself and dominates latency on local backends.
    """
    query = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            content = msg.get("content")
            if isinstance(content, str):
                query = content
            break

    tools: list[dict[str, Any]] = mcp_manager.select_tools_openai(query, max_tools=settings.llm_max_tools)
    if tools:
        logger.debug("Tool payload: %d schema(s) selected for this request", len(tools))
    return tools



def _chars(messages: list[dict[str, Any]]) -> int:
    """Rough size of a conversation, tool calls included."""
    return sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or "")) for m in messages)

class _RateLimiter:
    """Simple async token-bucket rate limiter.

    Used to stay under provider RPM limits (e.g. Cerebras free: 60 RPM = 1/sec).
    Configured via settings.llm_rate_limit_min_interval_s (0 = disabled).

    Local providers have no RPM quota, so the limiter is bypassed for them:
    holding the lock while sleeping would serialise every call and defeat
    ``max_concurrent_agent_calls``.
    """

    _LOCAL_PROVIDERS: frozenset[str] = frozenset({"lm_studio", "ollama", "unsloth"})

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._last_call: float = 0.0

    async def acquire(self) -> None:
        if settings.llm_provider in self._LOCAL_PROVIDERS:
            return
        min_interval = settings.llm_rate_limit_min_interval_s
        if min_interval <= 0:
            return
        async with self._lock:
            wait = min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()


_rate_limiter = _RateLimiter()


def _estimate_tokens(messages: list[dict[str, Any]]) -> int:
    """~4 chars per token; not every provider returns a usage block."""
    return sum(len(m["content"]) for m in messages if isinstance(m.get("content"), str)) // 4


class LLMClient:
    """Provider-agnostic chat, streaming and tool use."""

    def __init__(self) -> None:
        self._last_tools_used: list[str] = []
        self._model_confirmed_loaded: bool = False  # LM Studio only
        self._last_known_provider: str = settings.llm_provider
        self._probe_lock = asyncio.Lock()
        # ((provider, model), monotonic timestamp, result)
        self._probe_result: tuple[tuple[str, str], float, dict[str, Any]] | None = None

    def on_settings_reload(self) -> None:
        """Forget cached provider state after a settings hot-reload."""
        if settings.llm_provider != self._last_known_provider:
            logger.info(
                "LLM provider changed %s → %s", self._last_known_provider, settings.llm_provider
            )
            self._last_known_provider = settings.llm_provider
        self._probe_result = None  # a new key or URL deserves a fresh probe
        self._model_confirmed_loaded = False
        embeddings.reset()

    # ── Model availability check (LM Studio only) ─────────────────────────────

    async def _loaded_models(self) -> list[str]:
        """Model IDs currently loaded in LM Studio, or [] if it does not answer."""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.get(
                    f"{settings.lm_studio_base_url}/models",
                    headers={"Authorization": f"Bearer {settings.lm_studio_api_key}"},
                )
                r.raise_for_status()
                return [m["id"] for m in r.json().get("data", [])]
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            logger.info("LM Studio model list unavailable: %s", exc)
            return []

    async def check_model_loaded(self) -> bool:
        """True if the configured chat model is loaded in LM Studio (or not needed)."""
        if settings.llm_provider != "lm_studio":
            return True
        target = settings.lm_studio_model
        # Partial match: the config may say "gemma-4" while the loaded ID is longer.
        found = any(target in model for model in await self._loaded_models())
        self._model_confirmed_loaded = found
        return found

    async def assert_model_ready(self) -> None:
        """Raise a clear error instead of triggering LM Studio's JIT model loading."""
        if self._model_confirmed_loaded or await self.check_model_loaded():
            return
        loaded = await self._loaded_models()
        hint = f" Loaded: {loaded}" if loaded else " No models loaded."
        raise RuntimeError(
            f"Model '{settings.lm_studio_model}' is not loaded in LM Studio."
            f"{hint} Load it in LM Studio first, then retry."
        )

    # ── One round ─────────────────────────────────────────────────────────────

    async def _round(self, request: ChatRequest) -> AsyncGenerator[str | Thinking | ToolRequest, None]:
        """One provider request: rate limited, checked and accounted for.

        Every call to a model goes through here, so neither the RPM limit nor the
        background budget can be bypassed by one of the public methods.
        """
        await _rate_limiter.acquire()
        if settings.llm_provider == "lm_studio":
            await self.assert_model_ready()

        chars = 0
        usage: Usage | None = None
        try:
            async for item in current_provider().stream(request):
                if isinstance(item, Usage):
                    usage = item
                    continue
                if isinstance(item, str):
                    chars += len(item)
                elif isinstance(item, Thinking):
                    chars += len(item.text)
                    if (thoughts := agent_thinking.get()) is not None:
                        thoughts.append(item.text)
                yield item
        finally:
            prompt = (usage and usage.prompt_tokens) or _estimate_tokens(request.messages)
            completion = (usage and usage.completion_tokens) or chars // 4
            record_llm_call(prompt, completion)
            self._record_background_usage(prompt + completion)

    @staticmethod
    def _record_background_usage(tokens: int) -> None:
        """Charge a call to the background budget unless a user is waiting for it.

        The prompt counts too: background calls send thousands of tokens and get back
        a few dozen, so counting only the completion left every gate open.
        """
        from echo.core.background_budget import background_budget  # noqa: PLC0415
        from echo.core.user_activity import is_generating  # noqa: PLC0415

        if not is_generating():
            background_budget.record(tokens)

    # ── Plain chat ────────────────────────────────────────────────────────────

    # Only transient failures are retried. A RuntimeError("model not loaded") or a
    # 400 "context length exceeded" cannot change within the backoff.
    @retry(
        retry=retry_if_exception_type((
            APIConnectionError,
            APITimeoutError,
            InternalServerError,
            RateLimitError,
            httpx.TransportError,
        )),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True,
    )
    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        model: str | None = None,
        extra: dict[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> str:
        """Return the complete reply to *messages*; *timeout_s* overrides the read timeout."""
        request = ChatRequest(messages, temperature, max_tokens, model, extra=extra or {}, timeout_s=timeout_s)
        return "".join([d async for d in self._round(request) if isinstance(d, str)])

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        model: str | None = None,
    ) -> AsyncGenerator[str, None]:
        """Stream the reply to *messages*."""
        async for item in self._round(ChatRequest(messages, temperature, max_tokens, model)):
            if isinstance(item, str):
                yield item

    # ── Chat with tools ───────────────────────────────────────────────────────

    async def stream_chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float = 0.7,
        max_tokens: int = 8192,
        max_tool_rounds: int = 8,
        model: str | None = None,
        max_tool_result_chars: int | None = None,
        max_prompt_chars: int | None = None,
        before_round: Callable[[], Awaitable[Any]] | None = None,
    ) -> AsyncGenerator[str | dict[str, Any], None]:
        """Stream the reply, running the MCP tools the model asks for along the way.

        Yields text deltas and dicts: ``_status`` (one line for the user) and the
        ``_step`` / ``_thinking`` events of :mod:`echo.core.turn_steps`. After ``max_tool_rounds`` one
        last round without tools guarantees an answer.

        ``max_tool_result_chars`` cuts each tool result the model reads; once the conversation
        passes ``max_prompt_chars`` the next round has no tools, so a long run of tools ends
        with an answer instead of overflowing the context window. ``before_round`` is awaited
        before every round: background work uses it to let a person's answer go first.
        """
        from echo.mcp import mcp_manager  # noqa: PLC0415 — circular import

        self._last_tools_used = []
        request = ChatRequest(
            list(messages), temperature, max_tokens, model,
            tools=_select_request_tools(mcp_manager, messages),
        )
        spoke = False
        for remaining in range(max_tool_rounds, -1, -1):
            if before_round is not None:
                await before_round()
            if remaining == 0:
                logger.warning("[MCP] %d tool rounds used, asking for an answer", max_tool_rounds)
                request.tools = []
            elif max_prompt_chars and request.tools and _chars(request.messages) > max_prompt_chars:
                logger.warning("[MCP] conversation past %d chars, asking for an answer", max_prompt_chars)
                request.tools = []
                request.messages.append({"role": "user", "content": (
                    "You have used enough tools for now: the conversation is near the model's context "
                    "limit. Answer now with what you have."
                )})
                remaining = 0
            asked: ToolRequest | None = None
            text = False
            thinking: Step | None = None
            async for item in self._round(request):
                if isinstance(item, Thinking):
                    if thinking is None:
                        thinking = Step("thinking", "echo")
                        yield thinking.start()
                    yield {"_thinking": {"id": thinking.id, "text": item.text}}
                    continue
                if thinking is not None:
                    yield thinking.end()
                    thinking = None
                if isinstance(item, ToolRequest):
                    asked = item
                    continue
                if not text and spoke:
                    yield "\n\n"  # new paragraph after what was said before the tools
                text = True
                yield item
            if thinking is not None:
                yield thinking.end()
            spoke = spoke or text
            if asked is None or remaining == 0:
                return

            request.messages.append(asked.message)
            for call in asked.calls:
                if call.name not in self._last_tools_used:
                    self._last_tools_used.append(call.name)
                arguments = call.parsed()
                logger.info("[MCP] calling tool %s %s", call.name, arguments)
                yield {"_status": f"Uso {call.name.split('__')[-1].replace('_', ' ')}…"}
                step = Step("tool", call.name, request=clip(
                    json.dumps(arguments, ensure_ascii=False, indent=2) if arguments else ""
                ))
                yield step.start()
                with activity.doing("tool", call.name):
                    result = await mcp_manager.call_tool(call.name, arguments)
                yield step.end(
                    failed=result.startswith(("[MCP ERROR]", "[Internal tool error]")),
                    result=clip(result),
                )
                if max_prompt_chars and _chars(request.messages) > max_prompt_chars:
                    # Many calls in one round: keep the context for the answer.
                    result = "[result withheld: the conversation is near the context limit]"
                elif max_tool_result_chars and len(result) > max_tool_result_chars:
                    result = (f"{result[:max_tool_result_chars]}\n… [{len(result) - max_tool_result_chars} "
                              "characters cut: ask for a smaller part if you need more]")
                request.messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": result}
                )

    async def chat_with_tools(self, messages: list[dict[str, Any]], **kwargs: Any) -> str:
        """Like :meth:`stream_chat_with_tools`, returning only the final answer."""
        parts: list[str] = []
        async for item in self.stream_chat_with_tools(messages, **kwargs):
            if isinstance(item, str):
                parts.append(item)
            elif "_status" in item:
                parts.clear()  # text before a tool call is not the answer
        return "".join(parts).strip()

    # ── Embeddings ────────────────────────────────────────────────────────────

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """One vector per text, or [] when no embedding backend is available."""
        return await embeddings.embed(texts)

    async def embed_one(self, text: str) -> list[float]:
        """Vector for *text*, cached for a few minutes."""
        return await embeddings.embed_one(text)

    # ── Health ────────────────────────────────────────────────────────────────

    async def is_available(self) -> bool:
        """True if the provider answers. Says nothing about the model, see probe()."""
        try:
            await current_provider().check()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Provider check failed: %s", exc)
            return False
        return True

    async def probe(self, timeout_s: float = 30.0) -> dict[str, Any]:
        """Run one tiny generation and report the outcome, including the error.

        ``is_available()`` only lists models, which some gateways allow without a
        valid key, so it can say "yes" while every chat call is rejected. The result
        is cached for 30 s because each probe costs tokens.
        """
        key = (settings.llm_provider, provider_model())
        async with self._probe_lock:
            if self._probe_result is not None:
                cached_key, cached_at, cached = self._probe_result
                if cached_key == key and time.monotonic() - cached_at < 30.0:
                    return cached

            started = time.monotonic()
            error: str | None = None

            async def ping() -> None:
                # Not chat(): its retries would hide a 429 behind several backoffs.
                async for _ in self._round(
                    ChatRequest([{"role": "user", "content": "ping"}], 0.0, 16)
                ):
                    pass

            try:
                await asyncio.wait_for(ping(), timeout=timeout_s)
            except TimeoutError:
                error = f"Timeout: no reply within {timeout_s:.0f}s"
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {str(exc)[:300]}"

            if error:
                logger.error("LLM probe failed (%s/%s): %s", key[0], key[1], error)
            result: dict[str, Any] = {
                "available": error is None,
                "provider": key[0],
                "model": key[1],
                "latency_ms": round((time.monotonic() - started) * 1000),
                "error": error,
            }
            self._probe_result = (key, time.monotonic(), result)
            return result

    async def aclose(self) -> None:
        await http_client.aclose()


# Module-level singleton
llm: LLMClient = LLMClient()
