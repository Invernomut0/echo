"""Who may reach the API, and what child processes and tools may see."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

from echo.api.security import check_access
from echo.core.config import settings
from echo.core.subprocess_env import child_env
from echo.self_modification import git_ops
from echo.self_modification.engine import SelfModificationEngine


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
def workspace(monkeypatch):
    path = Path(__file__).parents[2] / "scripts" / "mcp_echo_workspace.py"
    spec = importlib.util.spec_from_file_location("ws_server", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_SELF_MODIFICATION", False)
    return module


def test_workspace_only_writes_notes_by_default(workspace, monkeypatch):
    assert workspace._check_write_allowed("notes/self_growth.md") is None
    assert "disabled" in workspace._check_write_allowed("src/echo/main.py")
    monkeypatch.setattr(workspace, "_SELF_MODIFICATION", True)
    assert workspace._check_write_allowed("src/echo/main.py") is None
    for path in (".env", "./.env", "notes/../.env", ".git/hooks/pre-commit", "../x"):
        assert workspace._check_write_allowed(path)


def test_workspace_never_reads_secrets_or_writes_git(workspace):
    assert workspace._check_read_allowed(workspace._safe_path("notes/../.env"))
    assert workspace._check_read_allowed(workspace._safe_path("README.md")) is None
    assert workspace._check_git_allowed(["status"]) is None
    for args in (["push"], ["commit"], ["-c", "x=y", "status"], ["diff", "--output=a"], []):
        assert workspace._check_git_allowed(args)


async def test_self_modification_is_off_by_default():
    engine = SelfModificationEngine()
    engine.reset_cooldown()
    assert settings.self_modification_enabled is False
    assert await engine.evaluate_and_modify(object()) is None


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        ).stdout.strip()

    git("init", "-b", "main")
    git("config", "user.name", "t")
    git("config", "user.email", "t@t")
    (tmp_path / "a.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-m", "init")
    monkeypatch.setattr(git_ops, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(git_ops._run, "__defaults__", (tmp_path, None))
    monkeypatch.setattr(settings, "github_token", "")
    return tmp_path, git


@pytest.mark.parametrize("passed", [True, False])
async def test_a_change_lands_on_its_own_branch_only_if_tests_pass(repo, monkeypatch, passed):
    path, git = repo

    async def tests(_tree):
        return passed, "boom"

    monkeypatch.setattr(git_ops, "run_tests", tests)
    change = SelfModificationEngine()._propose("echo/auto/x", "a.py", "x = 1", "x = 2", "d", "r")
    if passed:
        assert await change is None
        assert git("show", "echo/auto/x:a.py") == "x = 2"
    else:
        with pytest.raises(RuntimeError, match="tests failed"):
            await change
        assert git("branch", "--list", "echo/*") == ""
    assert (path / "a.py").read_text() == "x = 1\n"
    assert git("branch", "--show-current") == "main"
    assert git("status", "--short") == ""


def test_github_remote_parsing():
    for url in ("https://github.com/a/b-c.git", "git@github.com:a/b-c.git", "https://github.com/a/b-c"):
        assert git_ops.parse_github_repo(url) == "a/b-c"
    assert git_ops.parse_github_repo("https://example.com/a/b") is None
