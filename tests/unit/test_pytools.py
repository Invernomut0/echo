"""Python tools: checked before they are kept, run apart from the server, offered only when enabled."""

from __future__ import annotations

import json

import pytest

from echo.core.config import settings
from echo.pytools import store, tools
from echo.pytools.runner import execute

ADD = "def run(a, b=1):\n    print('adding')\n    return {'sum': a + b}\n"


@pytest.fixture(autouse=True)
def _workdir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "pytools_workdir", tmp_path / "tools")


@pytest.mark.parametrize(("code", "why"), [
    ("def run(:\n", "syntax error"),
    ("def main():\n    return 1\n", r"run\(\*\*kwargs\)"),
    ("   ", "empty"),
])
def test_code_without_a_runnable_run_is_refused(code, why):
    with pytest.raises(store.InvalidTool, match=why):
        store.validate_code(code)


@pytest.mark.parametrize("name", ["X", "1abc", "has-dash", "a" * 49])
def test_bad_names_are_refused(name):
    with pytest.raises(store.InvalidTool):
        store.validate_name(name)


@pytest.mark.parametrize("schema", [
    {"type": "array"},
    {"properties": {"x": "string"}},
    {"properties": {"x": {"type": "string"}}, "required": "x"},
    {"properties": {"x": {"type": "string"}}, "required": ["y"]},
    {"properties": {"x": {"type": "nonsense"}}},
])
def test_schemas_a_provider_would_reject_are_refused(schema):
    with pytest.raises(store.InvalidTool):
        store.validate_parameters(schema)


async def test_a_tool_returns_its_value_and_what_it_printed():
    out = await execute("add", ADD, {"a": 2, "b": 3})
    assert out["ok"] and out["result"] == {"sum": 5}
    assert out["stdout"] == "adding\n"


async def test_async_run_is_awaited():
    out = await execute("a", "import asyncio\nasync def run():\n    await asyncio.sleep(0)\n    return 7\n", {})
    assert out == {**out, "ok": True, "result": 7}


async def test_an_exception_is_reported_with_its_traceback():
    out = await execute("boom", "def run():\n    raise ValueError('nope')\n", {})
    assert not out["ok"] and out["error"] == "ValueError: nope"
    assert "<tool boom>" in out["traceback"]


async def test_a_tool_that_runs_too_long_is_killed():
    out = await execute("slow", "import time\ndef run():\n    time.sleep(30)\n", {}, timeout=1)
    assert not out["ok"] and "timed out" in out["error"]
    assert out["duration_ms"] < 10_000


async def test_a_process_left_behind_does_not_hold_the_call():
    code = (
        "import subprocess, sys\n"
        "def run():\n"
        "    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)'], start_new_session=True)\n"
        "    return 'done'\n"
    )
    out = await execute("leaver", code, {}, timeout=10)
    assert out["ok"] and out["result"] == "done"
    assert out["duration_ms"] < 4_000


async def test_a_flood_of_output_is_stopped_not_kept():
    code = "import os\ndef run():\n    while True:\n        os.write(2, b'x' * 65536)\n"
    out = await execute("flood", code, {}, timeout=20)
    assert not out["ok"] and "MB of output" in out["error"]
    assert len(out["stderr"]) < 10_000


async def test_output_after_the_result_does_not_lose_it():
    code = (
        "import atexit\n"
        "atexit.register(lambda: print('bye'))\n"
        "def run():\n    return 1\n"
    )
    out = await execute("late", code, {})
    assert out["ok"] and out["result"] == 1 and "bye" in out["stdout"]


async def test_the_tool_does_not_see_the_server_secrets(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secret-value")
    out = await execute("env", "import os\ndef run():\n    return os.environ.get('GITHUB_TOKEN')\n", {})
    assert out["ok"] and out["result"] is None


class _Manager:
    def __init__(self):
        self.tools: dict = {}

    def register_internal_tool(self, name, schema, handler):
        self.tools[name] = (schema, handler)

    def unregister_internal_tool(self, name):
        self.tools.pop(name, None)

    def internal_tool_names(self):
        return list(self.tools)


async def test_only_enabled_tools_are_offered_and_disabled_ones_refuse_to_run(db, monkeypatch):
    manager = _Manager()
    monkeypatch.setattr(tools, "_manager", lambda: manager)
    await tools.register_pytools(manager)

    created = json.loads(await manager.tools["echo__pytool_create"][1]({
        "name": "add", "description": "Adds two numbers", "code": ADD,
        "parameters": {"type": "object", "properties": {"a": {"type": "number"}}},
        "test_arguments": {"a": 1},
    }))
    assert created["ok"] and created["test"]["result"] == {"sum": 2}
    assert json.loads(await manager.tools["pytool__add"][1]({"a": 4}))["result"] == {"sum": 5}

    await store.update("add", enabled=False)
    await tools.sync(manager)
    assert "pytool__add" not in manager.tools
    refused = json.loads(await manager.tools["echo__pytool_run"][1]({"name": "add", "arguments": {"a": 1}}))
    assert not refused["ok"] and "disabled" in refused["error"]

    row = await store.get("add")
    assert row.run_count == 2 and row.last_ok


async def test_a_broken_tool_is_explained_to_the_model(db, monkeypatch):
    manager = _Manager()
    monkeypatch.setattr(tools, "_manager", lambda: manager)
    out = json.loads(await tools._create({"name": "bad", "description": "x", "code": "print(1)"}))
    assert not out["ok"] and "run(**kwargs)" in out["error"]
    assert await store.get("bad") is None


async def test_without_auto_enable_a_new_tool_waits_for_the_person(db, monkeypatch):
    manager = _Manager()
    monkeypatch.setattr(tools, "_manager", lambda: manager)
    monkeypatch.setattr(settings, "pytools_auto_enable", False)
    out = json.loads(await tools._create({
        "name": "add", "description": "Adds", "code": ADD, "test_arguments": {"a": 1},
    }))
    assert out["ok"] and not out["enabled"] and "test" not in out
    assert "pytool__add" not in manager.tools


async def test_a_network_error_says_the_network_is_open(db):
    code = "import httpx\ndef run():\n    httpx.get('http://127.0.0.1:9', timeout=5)\n"
    await store.add(name="net", description="d", code=code)
    out = await tools.run_tool("net", {})
    assert not out["ok"] and "not from a block" in out["hint"]
