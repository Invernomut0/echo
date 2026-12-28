"""Provider adapters and the shared tool loop, with no network."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from echo.core import llm_client, llm_providers
from echo.core.background_budget import background_budget
from echo.core.config import settings
from echo.core.llm_client import LLMClient
from echo.core.llm_providers import (
    ChatRequest,
    Thinking,
    ThinkSplitter,
    ToolCall,
    ToolRequest,
    to_anthropic,
)
from echo.mcp import mcp_manager

_TOOL = {"type": "function", "function": {"name": "web__search", "parameters": {"type": "object"}}}


class ScriptedProvider:
    """Plays back one list of stream items per request."""

    def __init__(self, *rounds: list[Any]) -> None:
        self.rounds = list(rounds)
        self.requests: list[tuple[list[dict[str, Any]], bool]] = []

    async def stream(self, request: ChatRequest):
        self.requests.append((list(request.messages), bool(request.tools)))
        for item in self.rounds.pop(0):
            if isinstance(item, Exception):
                raise item
            yield item


def _ask(name: str = "web__search", arguments: str = '{"q": "x"}') -> ToolRequest:
    return ToolRequest([ToolCall("c1", name, arguments)], {"role": "assistant", "content": None})


@pytest.fixture
def script(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "ollama")  # no rate limit
    calls: list[tuple[str, dict]] = []

    async def call_tool(name, arguments):
        calls.append((name, arguments))
        return "result"

    monkeypatch.setattr(mcp_manager, "call_tool", call_tool)
    monkeypatch.setattr(llm_client, "_select_request_tools", lambda *_: [_TOOL])

    def use(*rounds):
        provider = ScriptedProvider(*rounds)
        provider.tool_calls = calls
        monkeypatch.setattr(llm_client, "current_provider", lambda: provider)
        return provider

    return use


_USER = [{"role": "user", "content": "hi"}]


async def test_tool_results_reach_the_next_round(script):
    provider = script(["Cerco.", _ask()], ["Ecco."])
    client = LLMClient()
    out = [d async for d in client.stream_chat_with_tools(_USER)]

    assert [d for d in out if isinstance(d, str)] == ["Cerco.", "\n\n", "Ecco."]
    assert provider.tool_calls == [("web__search", {"q": "x"})]
    assert provider.requests[1][0][-1] == {
        "role": "tool", "tool_call_id": "c1", "content": "result",
    }
    assert client._last_tools_used == ["web__search"]
    assert _USER == [{"role": "user", "content": "hi"}]  # the caller's list is untouched


async def test_non_streaming_returns_only_the_final_answer(script):
    script(["Cerco.", _ask()], ["Ecco."])
    assert await LLMClient().chat_with_tools(_USER) == "Ecco."


async def test_tool_loop_ends_with_an_answer(script):
    provider = script([_ask()], [_ask()], ["Basta."])
    assert await LLMClient().chat_with_tools(_USER, max_tool_rounds=2) == "Basta."
    assert [tools for _, tools in provider.requests] == [True, True, False]


async def test_long_tool_results_are_cut_and_a_full_context_ends_the_tools(script, monkeypatch):
    async def big(name, arguments):
        return "x" * 5000

    provider = script([_ask()], [_ask()], ["Fatto."])
    monkeypatch.setattr(mcp_manager, "call_tool", big)
    answer = await LLMClient().chat_with_tools(
        _USER, max_tool_rounds=8, max_tool_result_chars=1000, max_prompt_chars=1500,
    )
    assert answer == "Fatto."
    first_result = provider.requests[1][0][-1]["content"]
    assert first_result.startswith("x" * 1000) and "4000 characters cut" in first_result
    # Two results of ~1000 chars pass the limit: the third round has no tools and is told why.
    assert [tools for _, tools in provider.requests] == [True, True, False]
    assert "context limit" in provider.requests[2][0][-1]["content"]


async def test_background_work_waits_before_every_round(script):
    script([_ask()], ["Fatto."])
    waited = []

    async def before():
        waited.append(1)

    await LLMClient().chat_with_tools(_USER, before_round=before)
    assert len(waited) == 2


async def test_invalid_tool_arguments_do_not_crash(script):
    provider = script([_ask(arguments="{oops")], ["ok"])
    await LLMClient().chat_with_tools(_USER)
    assert provider.tool_calls == [("web__search", {})]


async def test_every_round_is_charged_to_the_background_budget(script):
    script([llm_providers.Usage(100, 5), _ask()], [llm_providers.Usage(200, 7), "x"])
    background_budget.reset()
    await LLMClient().chat_with_tools(_USER)
    assert background_budget.spent() == 312
    background_budget.reset()


async def test_only_transient_errors_are_retried(script, monkeypatch):
    monkeypatch.setattr(LLMClient.chat.retry, "wait", lambda _state: 0)
    provider = script([httpx.ConnectError("down")], ["ok"])
    assert await LLMClient().chat(_USER) == "ok"

    provider = script([RuntimeError("model not loaded")], ["never"])
    with pytest.raises(RuntimeError):
        await LLMClient().chat(_USER)
    assert len(provider.requests) == 1


async def test_thinking_and_tools_are_visible_steps(script):
    script([Thinking("Devo "), Thinking("cercare."), _ask()], [Thinking("Ora so."), "Ecco."])
    out = [d async for d in LLMClient().stream_chat_with_tools(_USER)]
    steps = [d["_step"] for d in out if isinstance(d, dict) and "_step" in d]
    assert [(s["kind"], s["state"]) for s in steps] == [
        ("thinking", "running"), ("thinking", "done"),
        ("tool", "running"), ("tool", "done"),
        ("thinking", "running"), ("thinking", "done"),
    ]
    assert steps[2]["id"] == steps[3]["id"] and steps[3]["result"] == "result"
    assert "x" in steps[2]["request"]
    thoughts = [d["_thinking"] for d in out if isinstance(d, dict) and "_thinking" in d]
    assert [t["text"] for t in thoughts] == ["Devo ", "cercare.", "Ora so."]
    assert thoughts[0]["id"] == steps[0]["id"] != thoughts[2]["id"]
    assert "".join(d for d in out if isinstance(d, str)) == "Ecco."


async def test_failed_tool_is_marked(script, monkeypatch):
    async def broken(*_):
        return "[MCP ERROR] server down"

    script([_ask()], ["ok"])
    monkeypatch.setattr(mcp_manager, "call_tool", broken)
    out = [d async for d in LLMClient().stream_chat_with_tools(_USER)]
    assert [d["_step"]["state"] for d in out if "_step" in d] == ["running", "failed"]


async def test_thinking_never_reaches_plain_answers(script):
    script([Thinking("hmm"), "ok"])
    assert await LLMClient().chat(_USER) == "ok"
    script(["Ec", Thinking("hmm"), "co"])  # reasoning in the middle loses no text
    assert await LLMClient().chat_with_tools(_USER) == "Ecco"


@pytest.mark.parametrize("size", [1, 3, 1000])
@pytest.mark.parametrize(("raw", "thought", "answer"), [
    ("<think>a < b\n</think>\n\nSì.", "a < b\n", "Sì."),
    ("\n<think></think>Sì.", "", "Sì."),
    ("Il tag <think> apre il blocco </think>.", "", "Il tag <think> apre il blocco </think>."),
    ("<thin", "", "<thin"),
    ("<think>mai chiuso </th", "mai chiuso </th", ""),
])
def test_inline_thinking_is_separated(raw, thought, answer, size):
    splitter = ThinkSplitter()
    out = [p for i in range(0, len(raw), size) for p in splitter.feed(raw[i:i + size])]
    out += splitter.flush()
    assert "".join(p.text for p in out if isinstance(p, Thinking)) == thought
    assert "".join(p for p in out if isinstance(p, str)) == answer


@pytest.mark.parametrize("field", ["reasoning_content", "reasoning"])
async def test_reasoning_fields_become_thinking(transport, monkeypatch, field):
    monkeypatch.setattr(settings, "llm_provider", "lm_studio")

    def chunk(**delta):
        return {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m",
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}

    transport((200, _sse(chunk(**{field: "Penso"}), chunk(content="Ciao")) + "data: [DONE]\n\n"))
    out = [i async for i in llm_providers.OpenAIProvider().stream(ChatRequest(_USER))]
    assert out == [Thinking("Penso"), "Ciao"]


# ── Wire formats ──────────────────────────────────────────────────────────────


def _sse(*events: dict[str, Any]) -> str:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events)


@pytest.fixture
def transport(monkeypatch):
    """Answer every provider request from a list of bodies; returns the requests."""
    seen: list[dict[str, Any]] = []

    def use(*replies: tuple[int, str]):
        queue = list(replies)

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append({"url": str(request.url), "headers": request.headers,
                         "body": json.loads(request.content)})
            status, body = queue.pop(0)
            return httpx.Response(status, text=body, headers={"content-type": "text/event-stream"})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        monkeypatch.setattr(llm_providers, "http_client", client)
        return seen

    return use


async def test_openai_stream_assembles_split_tool_calls(transport, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "opencode")

    def chunk(**delta):
        return {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m",
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}

    def part(index, **kw):
        return {"index": index, "type": "function", **kw}

    transport((200, _sse(
        chunk(content="Ok"),
        chunk(tool_calls=[part(0, id="a", function={"name": "web__", "arguments": '{"q"'})]),
        chunk(tool_calls=[part(0, function={"name": "search", "arguments": ': 1}'})]),
        {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": []},
    ) + "data: [DONE]\n\n"))
    items = [i async for i in llm_providers.current_provider().stream(
        ChatRequest(_USER, tools=[_TOOL]))]

    assert items[0] == "Ok"
    assert items[1].calls == [ToolCall("a", "web__search", '{"q": 1}')]
    assert items[1].message["tool_calls"][0]["id"] == "a"


async def test_openai_retries_without_tools_when_unsupported(transport, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openrouter")
    seen = transport((404, '{"error": {"message": "No endpoints support tool use"}}'),
                     (200, "data: [DONE]\n\n"))
    async for _ in llm_providers.current_provider().stream(ChatRequest(_USER, tools=[_TOOL])):
        pass
    assert "tools" in seen[0]["body"] and "tools" not in seen[1]["body"]


async def test_copilot_uses_its_token_and_headers(transport, monkeypatch):
    from echo.api.routers import setup

    async def token():
        return {"endpoint": "https://copilot.example", "token": "tok"}

    monkeypatch.setattr(setup, "_get_copilot_token_cached", token)
    monkeypatch.setattr(settings, "llm_provider", "copilot")
    seen = transport((200, "data: [DONE]\n\n"))
    async for _ in llm_providers.current_provider().stream(ChatRequest(_USER)):
        pass
    assert seen[0]["url"] == "https://copilot.example/chat/completions"
    assert seen[0]["headers"]["authorization"] == "Bearer tok"
    assert seen[0]["headers"]["copilot-integration-id"] == "vscode-chat"


async def test_anthropic_stream_with_tools(transport, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    seen = transport((200, _sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 9}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
        {"type": "content_block_start", "index": 1,
         "content_block": {"type": "tool_use", "id": "t1", "name": "web__search", "input": {}}},
        {"type": "content_block_delta", "index": 1,
         "delta": {"type": "input_json_delta", "partial_json": '{"q": "x"}'}},
        {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 4}},
    )))
    items = [i async for i in llm_providers.current_provider().stream(ChatRequest(
        [{"role": "system", "content": "S"}, *_USER], tools=[_TOOL]))]

    body = seen[0]["body"]
    assert body["system"] == "S"
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]
    assert body["tools"][0]["input_schema"] == {"type": "object"}
    assert items[0] == "Hi"
    assert items[1] == llm_providers.Usage(9, 4)
    assert items[2].message["_blocks"][1]["input"] == {"q": "x"}

    _, turns = to_anthropic([
        *_USER, items[2].message,
        {"role": "tool", "tool_call_id": "t1", "content": "r"},
        {"role": "user", "content": "more"},
    ])
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]
    assert turns[2]["content"][0]["type"] == "tool_result"


async def test_anthropic_error_body_is_reported(transport, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "anthropic")
    transport((400, "credit balance too low"))
    with pytest.raises(httpx.HTTPStatusError, match="credit balance"):
        async for _ in llm_providers.current_provider().stream(ChatRequest(_USER)):
            pass
