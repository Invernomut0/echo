"""One adapter per wire format. Everything above this module is provider-agnostic.

Messages use the OpenAI chat format throughout ECHO. Every provider except Anthropic
speaks it natively, Copilot included; :class:`AnthropicProvider` translates.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from openai import AsyncOpenAI, AuthenticationError

from echo.core.config import settings

logger = logging.getLogger(__name__)

# Shared by all providers. The read timeout must cover *prompt processing*, which happens
# before the first byte: a local backend chewing through a 10k-token prompt stays silent
# for over a minute. Connect stays short so an unreachable backend still fails fast.
http_client = httpx.AsyncClient(
    timeout=httpx.Timeout(connect=10.0, read=settings.llm_read_timeout_s, write=60.0, pool=10.0)
)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str

    def parsed(self) -> dict[str, Any]:
        try:
            value = json.loads(self.arguments or "{}")
        except json.JSONDecodeError:
            logger.warning("Tool %s called with invalid JSON arguments", self.name)
            return {}
        return value if isinstance(value, dict) else {}


@dataclass
class ToolRequest:
    """End of a round in which the model asked for tools."""

    calls: list[ToolCall]
    message: dict[str, Any]  # assistant turn to append before the tool results


@dataclass
class Usage:
    """Token counts as reported by the provider."""

    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class ChatRequest:
    messages: list[dict[str, Any]]
    temperature: float = 0.7
    max_tokens: int = 4096
    model: str | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    # Seconds the model may stay silent, when this call needs longer than llm_read_timeout_s
    timeout_s: float | None = None

    def http_timeout(self) -> httpx.Timeout | None:
        if self.timeout_s is None:
            return None
        return httpx.Timeout(connect=10.0, read=self.timeout_s, write=60.0, pool=10.0)


@dataclass
class Thinking:
    """Reasoning the model shares before (or between) pieces of its answer."""

    text: str


StreamItem = str | Thinking | ToolRequest | Usage

_OPEN, _CLOSE = "<think>", "</think>"


class ThinkSplitter:
    """Separates a leading ``<think>…</think>`` block from the answer.

    Most backends send the reasoning in its own field; some, depending on their settings,
    leave it inline. Only a block at the very start counts, so an answer that merely
    mentions the tag is left alone.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._state = "start"  # start → thinking → gap → text

    def feed(self, piece: str) -> list[str | Thinking]:
        out: list[str | Thinking] = []
        self._buffer += piece
        if self._state == "start":
            head = self._buffer.lstrip()
            if head.startswith(_OPEN):
                self._state, self._buffer = "thinking", head[len(_OPEN):]
            elif not _OPEN.startswith(head):
                self._state = "text"
        if self._state == "thinking":
            thought, closed, rest = self._buffer.partition(_CLOSE)
            if closed:
                self._state, self._buffer = "gap", rest
            else:
                # The end may be the beginning of the closing tag: hold it back.
                keep = next(
                    (n for n in range(len(_CLOSE) - 1, 0, -1) if thought.endswith(_CLOSE[:n])), 0
                )
                cut = len(thought) - keep
                thought, self._buffer = thought[:cut], thought[cut:]
            if thought:
                out.append(Thinking(thought))
        if self._state == "gap":
            self._buffer = self._buffer.lstrip()
            if self._buffer:
                self._state = "text"
        if self._state == "text" and self._buffer:
            out.append(self._buffer)
            self._buffer = ""
        return out

    def flush(self) -> list[str | Thinking]:
        """What was held back, once the stream is over."""
        rest, self._buffer = self._buffer, ""
        if not rest:
            return []
        return [Thinking(rest) if self._state == "thinking" else rest]


class Provider(Protocol):
    def stream(self, request: ChatRequest) -> AsyncIterator[StreamItem]:
        """Yield thinking and text deltas, then a :class:`ToolRequest` if tools are needed."""
        ...

    async def check(self) -> None:
        """Raise unless the provider answers with the configured credentials."""
        ...


# ---------------------------------------------------------------------------
# OpenAI-compatible
# ---------------------------------------------------------------------------

_COPILOT_HEADERS = {
    "Editor-Version": "vscode/1.99.3",
    "Editor-Plugin-Version": "copilot-chat/0.22.4",
    "User-Agent": "GitHubCopilotChat/0.22.4",
    "Copilot-Integration-Id": "vscode-chat",
}


def _endpoints() -> dict[str, tuple[str, str, str]]:
    """provider → (base URL, API key, model)."""
    s = settings
    return {
        "lm_studio": (s.lm_studio_base_url, s.lm_studio_api_key, s.lm_studio_model),
        "ollama": (f"{s.ollama_base_url}/v1", "ollama", s.ollama_chat_model),
        "unsloth": (s.unsloth_base_url, s.unsloth_api_key, s.unsloth_model),
        "cerebras": (s.cerebras_base_url, s.cerebras_api_key, s.cerebras_model),
        "openrouter": (s.openrouter_base_url, s.openrouter_api_key, s.openrouter_model),
        "opencode": (s.opencode_base_url, s.opencode_api_key, s.opencode_model),
        "openai": (s.openai_base_url, s.openai_api_key, s.openai_model),
        "groq": ("https://api.groq.com/openai/v1", s.groq_api_key, s.groq_model),
    }


def provider_model() -> str:
    """Model name configured for the selected provider."""
    if settings.llm_provider == "copilot":
        return settings.copilot_model
    if settings.llm_provider == "anthropic":
        return settings.anthropic_model
    return _endpoints()[settings.llm_provider][2]


class OpenAIProvider:
    """LM Studio, Ollama, OpenAI, Groq, OpenRouter, OpenCode, Cerebras, Unsloth."""

    async def _client(self) -> AsyncOpenAI:
        name = settings.llm_provider
        base_url, api_key, _ = _endpoints()[name]
        headers = (
            {"HTTP-Referer": "https://github.com/echo-ai", "X-Title": "ECHO"}
            if name == "openrouter"
            else None
        )
        return AsyncOpenAI(
            base_url=base_url,
            api_key=api_key or "sk-none",
            http_client=http_client,
            default_headers=headers,
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamItem]:
        client = await self._client()
        kwargs: dict[str, Any] = {
            "model": request.model or provider_model(),
            "messages": request.messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": True,
            **request.extra,
        }
        if request.timeout_s is not None:
            kwargs["timeout"] = request.http_timeout()
        if request.tools:
            kwargs |= {"tools": request.tools, "tool_choice": "auto"}
        try:
            stream = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            # Some models (e.g. on OpenRouter) answer 404 when tools are passed.
            reason = str(exc).lower()
            if not request.tools or not any(w in reason for w in ("404", "tool", "endpoint")):
                raise
            logger.warning("Model does not accept tools (%s), retrying without", exc)
            del kwargs["tools"], kwargs["tool_choice"]
            stream = await client.chat.completions.create(**kwargs)

        text: list[str] = []
        calls: dict[int, ToolCall] = {}
        splitter = ThinkSplitter()
        try:
            async for chunk in stream:
                usage = getattr(chunk, "usage", None)
                if usage:
                    yield Usage(usage.prompt_tokens or 0, usage.completion_tokens or 0)
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                # Not in the OpenAI schema: LM Studio, DeepSeek and others call it
                # reasoning_content; Ollama, OpenRouter, Groq and Cerebras, reasoning.
                thought = getattr(delta, "reasoning_content", None) or getattr(
                    delta, "reasoning", None
                )
                if isinstance(thought, str) and thought:
                    yield Thinking(thought)
                for piece in splitter.feed(delta.content or ""):
                    if isinstance(piece, str):
                        text.append(piece)
                    yield piece
                for part in delta.tool_calls or []:
                    call = calls.setdefault(part.index, ToolCall(part.id or "", "", ""))
                    if part.function:
                        call.name += part.function.name or ""
                        call.arguments += part.function.arguments or ""
        finally:
            await stream.close()
        for piece in splitter.flush():
            if isinstance(piece, str):
                text.append(piece)
            yield piece

        if calls:
            ordered = [calls[i] for i in sorted(calls)]
            yield ToolRequest(
                ordered,
                {
                    "role": "assistant",
                    "content": "".join(text) or None,
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {"name": c.name, "arguments": c.arguments},
                        }
                        for c in ordered
                    ],
                },
            )

    async def check(self) -> None:
        await (await self._client()).models.list()


class CopilotProvider(OpenAIProvider):
    """GitHub Copilot: the same API behind a short-lived token."""

    async def _client(self) -> AsyncOpenAI:
        # Late import keeps core modules free of router dependencies at load time.
        from echo.api.routers.setup import _get_copilot_token_cached  # noqa: PLC0415

        token = await _get_copilot_token_cached()
        return AsyncOpenAI(
            base_url=token["endpoint"],
            api_key=token["token"],
            http_client=http_client,
            default_headers=_COPILOT_HEADERS,
        )

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamItem]:
        try:
            async for item in super().stream(request):
                yield item
        except AuthenticationError:
            from echo.api.routers import setup  # noqa: PLC0415

            setup._copilot_token_cache.clear()  # the next call fetches a fresh one
            raise

    async def check(self) -> None:
        await self._client()


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------

_ANTHROPIC_URL = "https://api.anthropic.com/v1"


def to_anthropic(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Convert OpenAI-format messages to (system prompt, Anthropic messages).

    System text is a separate field, tool results are user turns, and consecutive turns
    of the same role are merged.
    """
    system: list[str] = []
    turns: list[dict[str, Any]] = []
    for message in messages:
        role, content = message["role"], message.get("content") or ""
        if role == "system":
            system.append(content)
            continue
        if role == "tool":
            role = "user"
            blocks = [{
                "type": "tool_result",
                "tool_use_id": message["tool_call_id"],
                "content": content,
            }]
        elif "_blocks" in message:
            blocks = message["_blocks"]
        else:
            blocks = [{"type": "text", "text": content}] if content.strip() else []
        if not blocks:
            continue
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": list(blocks)})
    return "\n\n".join(system), turns


class AnthropicProvider:
    """Claude models over the Messages API, tools included."""

    @staticmethod
    def _headers() -> dict[str, str]:
        return {
            "x-api-key": settings.anthropic_api_key,
            "anthropic-version": "2023-06-01",
        }

    async def stream(self, request: ChatRequest) -> AsyncIterator[StreamItem]:
        system, turns = to_anthropic(request.messages)
        # No temperature: recent models reject sampling parameters.
        body: dict[str, Any] = {
            "model": request.model or provider_model(),
            "max_tokens": request.max_tokens,
            "messages": turns,
            "stream": True,
        }
        if system:
            body["system"] = system
        if request.tools:
            body["tools"] = [
                {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    "input_schema": t["function"].get("parameters") or {"type": "object"},
                }
                for t in request.tools
            ]

        blocks: dict[int, dict[str, Any]] = {}
        arguments: dict[int, str] = {}
        usage = Usage()
        async with http_client.stream(
            "POST", f"{_ANTHROPIC_URL}/messages", headers=self._headers(), json=body,
            timeout=request.http_timeout() or httpx.USE_CLIENT_DEFAULT,
        ) as response:
            if response.status_code >= 400:
                await response.aread()
                raise httpx.HTTPStatusError(
                    f"Anthropic {response.status_code}: {response.text[:300]}",
                    request=response.request,
                    response=response,
                )
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                kind = event.get("type")
                if kind == "error":
                    raise RuntimeError(f"Anthropic: {event['error'].get('message')}")
                if kind == "message_start":
                    usage.prompt_tokens = event["message"]["usage"].get("input_tokens", 0)
                elif kind == "message_delta":
                    usage.completion_tokens = event.get("usage", {}).get("output_tokens", 0)
                elif kind == "content_block_start":
                    blocks[event["index"]] = dict(event["content_block"])
                elif kind == "content_block_delta":
                    index, delta = event["index"], event["delta"]
                    if delta["type"] == "text_delta":
                        blocks[index]["text"] += delta["text"]
                        yield delta["text"]
                    elif delta["type"] == "input_json_delta":
                        arguments[index] = arguments.get(index, "") + delta["partial_json"]
                    elif delta["type"] == "thinking_delta":
                        blocks[index]["thinking"] += delta["thinking"]
                        yield Thinking(delta["thinking"])
                    elif delta["type"] == "signature_delta":
                        blocks[index]["signature"] = delta["signature"]
        yield usage

        calls = []
        for index in sorted(blocks):
            block = blocks[index]
            if block["type"] == "tool_use":
                call = ToolCall(block["id"], block["name"], arguments.get(index, ""))
                block["input"] = call.parsed()
                calls.append(call)
        if calls:
            # The turn goes back verbatim: thinking blocks must accompany their tool use.
            content = [
                blocks[i] for i in sorted(blocks)
                if blocks[i]["type"] != "text" or blocks[i]["text"].strip()
            ]
            yield ToolRequest(calls, {"role": "assistant", "content": "", "_blocks": content})

    async def check(self) -> None:
        r = await http_client.get(f"{_ANTHROPIC_URL}/models", headers=self._headers())
        r.raise_for_status()


def current_provider() -> Provider:
    """Adapter for the provider selected in the settings."""
    if settings.llm_provider == "anthropic":
        return AnthropicProvider()
    if settings.llm_provider == "copilot":
        return CopilotProvider()
    return OpenAIProvider()
