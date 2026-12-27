"""Who may reach the API, and what child processes and tools may see."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

from echo.api.security import check_access
from echo.core.config import settings
from echo.core.subprocess_env import child_env


def scope(path="/api/state", client="127.0.0.1", host="localhost:8000", kind="http", **extra):
    headers = [(b"host", host.encode())]
    headers += [(k.encode(), v.encode()) for k, v in extra.pop("headers", {}).items()]
    return {"type": kind, "path": path, "client": (client, 1), "headers": headers, **extra}


@pytest.fixture(autouse=True)
def no_token(monkeypatch):
    monkeypatch.setattr(settings, "api_token", "")


def test_local_requests_need_no_token():
    assert check_access(scope()) is None
    assert check_access(scope(headers={"origin": "http://127.0.0.1:5173"})) is None


@pytest.mark.parametrize("request_scope", [
    scope(client="192.168.1.20"),
    scope(host="evil.example"),
    scope(headers={"origin": "https://evil.example"}),
    scope(path="/ws/events", kind="websocket", headers={"origin": "https://evil.example"}),
    scope(headers={"origin": "null"}),
])
def test_everything_else_is_refused_without_a_token(request_scope):
    assert check_access(request_scope)[0] == 403


def test_token_is_required_everywhere_once_set(monkeypatch):
    monkeypatch.setattr(settings, "api_token", "s3cret")
    assert check_access(scope())[0] == 401
    assert check_access(scope(headers={"authorization": "Bearer nope"}))[0] == 401
    good = {"authorization": "Bearer s3cret"}
    assert check_access(scope(client="192.168.1.20", headers=good)) is None
    ws = scope(path="/ws/events", kind="websocket", query_string=b"token=s3cret")
    assert check_access(ws) is None
    # Only a WebSocket may carry it in the URL, where it can end up in logs.
    assert check_access(scope(query_string=b"token=s3cret"))[0] == 401


def test_static_files_and_liveness_stay_public():
    assert check_access(scope(path="/", client="192.168.1.20")) is None
    assert check_access(scope(path="/health", client="192.168.1.20")) is None
    assert check_access(scope(path="/health/llm", client="192.168.1.20"))[0] == 403


def test_child_processes_get_only_named_secrets(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "gh")
    monkeypatch.setenv("SQLITE_PATH", "data/real.db")
    monkeypatch.setenv("BRAVE_API_KEY", "brave")
    env = child_env({"BRAVE_API_KEY": "", "MISSING": "", "X": "1"})
    assert env["BRAVE_API_KEY"] == "brave" and env["X"] == "1" and "PATH" in env
    assert not {"GITHUB_TOKEN", "SQLITE_PATH", "MISSING"} & env.keys()


@pytest.fixture
def workspace():
    path = Path(__file__).parents[2] / "scripts" / "mcp_echo_workspace.py"
    spec = importlib.util.spec_from_file_location("ws_server", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_chat_only_writes_notes(workspace):
    assert workspace._check_write_allowed("notes/self_growth.md") is None
    for path in ("src/echo/main.py", "scripts/echo_guard.py", "data/evolution/request.json",
                 "notes/../src/echo/main.py", ".env", "./.env", "notes/../.env", "../x"):
        assert workspace._check_write_allowed(path)


def test_the_evaluation_cases_do_not_leak_through_git(workspace):
    root = Path(__file__).parents[2]
    if not (root / ".git").exists():
        pytest.skip("not a git checkout")
    cases = (root / "src" / "echo" / "evaluation" / "cases.json").read_text(encoding="utf-8")
    said = [line.strip() for line in cases.splitlines() if '"say":' in line]
    assert said
    for args in (["show", ":/evaluation"], ["log", "-p", "-3", "--", ":/src/echo"],
                 ["log", "--oneline", "-2", "README.md"], ["show", "HEAD:README.md"]):
        done = subprocess.run(["git", *workspace._without_private(args)], cwd=root,
                              capture_output=True, text=True)
        assert "bad revision" not in done.stderr
        assert not [line for line in said if line in done.stdout]


def test_workspace_never_reads_secrets_or_writes_git(workspace):
    assert workspace._check_read_allowed(workspace._safe_path("notes/../.env"))
    assert workspace._check_read_allowed(workspace._safe_path("README.md")) is None
    assert workspace._check_git_allowed(["status"]) is None
    for args in (["push"], ["commit"], ["-c", "x=y", "status"], ["diff", "--output=a"], [],
                 ["show", "HEAD:src/echo/evaluation/cases.json"]):
        assert workspace._check_git_allowed(args)
