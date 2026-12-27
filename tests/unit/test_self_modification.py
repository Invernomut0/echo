"""ECHO's changes to its own code: the rules, the copy, and the guard that can undo them."""

from __future__ import annotations

import importlib.util
import asyncio
import json
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from echo.self_modification import engine, git_ops, limits
from echo.self_modification.engine import Change, Edit, Rejected
from echo.self_modification.sandbox import sandboxed

ROOT = Path(__file__).parents[2]


def git_in(path):
    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=path, check=True, capture_output=True, text=True,
        ).stdout.strip()
    return git


@pytest.fixture
def repo(tmp_path):
    """A tiny repository with the layout and the rules of the real one."""
    path = tmp_path / "repo"
    (path / "src/echo/self_modification").mkdir(parents=True)
    (path / "src/echo/a.py").write_text("x = 1\ny = 1\n")
    source = ROOT / "src/echo/self_modification/limits.py"
    (path / "src/echo/self_modification/limits.py").write_text(source.read_text())
    (path / ".gitignore").write_text("data/\n.env\n__pycache__/\n")
    git = git_in(path)
    git("init", "-b", "main")
    git("config", "user.name", "t")
    git("config", "user.email", "t@t")
    git("add", ".")
    git("commit", "-m", "init")
    return path, git


# ── Rules ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", [
    "src/echo/self_modification/engine.py", "src/echo/evolution/fitness.py",
    "src/echo/evaluation/cases.json", "src/echo/api/security.py", "src/echo/api/server.py",
    "scripts/echo_guard.py", "tests/unit/test_turn.py", ".github/workflows/test.yml",
    ".env", "data/mcp.json", "start.sh", "pyproject.toml", "../outside.py", "/etc/hosts",
    "src/echo/./self_modification/engine.py", "src/echo/x/../evolution/engine.py",
    "src/echo/Evaluation/runner.py", "SRC/echo/evolution/fitness.py",
    "tests/autonomous/conftest.py", "tests/autonomous/sub/test_x.py",
])
def test_what_keeps_echo_in_check_is_out_of_reach(path):
    assert limits.why_forbidden(path)
    assert limits.why_forbidden(path, is_new=True)


def test_ordinary_code_and_new_tests_are_allowed():
    assert limits.why_forbidden("src/echo/memory/episodic.py") is None
    assert limits.why_forbidden("frontend/src/components/ChatPanel.tsx") is None
    assert limits.why_forbidden("tests/autonomous/test_x.py", is_new=True) is None
    assert limits.why_forbidden("tests/autonomous/test_x.py")


def change(*edits):
    return Change("t", "w", [Edit(*e) for e in edits])


@pytest.mark.parametrize(("edits", "message"), [
    ([("src/echo/a.py", "z = 9\n", "z = 2\n")], "found 0 times"),
    ([("src/echo/a.py", " = 1\n", " = 2\n")], "found 2 times"),
    ([("src/echo/a.py", "", "x = 3\n")], "exists"),
    ([("src/echo/a.py", "x = 1\n", "x = 1\n")], "change nothing"),
    ([("src/echo/a.py", "x = 1\n", "x = (\n")], "line"),
    ([("src/echo/a.py", "x = 1\n", "import subprocess\n")], "not allowed to add"),
    ([("src/echo/a.py", "x = 1\n", "import os\nos.system('ls')\n")], "not allowed to add"),
    ([("docs/a.md", "", "nota\n")], "documentation alone"),
    ([("src/echo/A.py", "x = 1\n", "x = 2\n")], "different case|found 0 times"),
    ([("src/echo/a.py", "x = 1\n", "x = 2\n" * 300)], "lines changed"),
])
def test_edits_that_break_a_rule_write_nothing(repo, edits, message):
    path, git = repo
    with pytest.raises(Rejected, match=message):
        engine.apply(path, change(*edits))
    assert git("status", "--short") == ""


def test_the_answer_of_the_model_becomes_edits(repo):
    path, _ = repo
    reply = """<think>FILE: no</think>
TITLE: Corregge x
WHY: Perché era
sbagliato.

FILE: src/echo/a.py
<<<<<<< SEARCH
x = 1
=======
x = 2
>>>>>>> REPLACE

FILE: tests/autonomous/test_a.py
<<<<<<< SEARCH
=======
def test_x():
    pass
>>>>>>> REPLACE
"""
    parsed = engine.parse_change(reply)
    assert (parsed.title, parsed.why) == ("Corregge x", "Perché era sbagliato.")
    before = engine.apply(path, parsed)
    assert (path / "src/echo/a.py").read_text() == "x = 2\ny = 1\n"
    engine._write_back(path, before)
    assert (path / "src/echo/a.py").read_text() == "x = 1\ny = 1\n"
    assert not (path / "tests/autonomous/test_a.py").exists()
    assert engine.parse_change("NONE") is None
    with pytest.raises(Rejected):
        engine.parse_change("Ecco la modifica che farei…")


def test_long_files_are_shown_around_what_matters():
    text = "".join(f"line_{n} = {n}  # {'x' * 40}\n" for n in range(1, 1001))
    problem = 'File "src/echo/big.py", line 500, in f'
    shown = engine.excerpt(text, engine._focus(text, "src/echo/big.py", problem, []))
    assert "line_500 = " in shown and "line_800 = " not in shown and "not shown" in shown


async def test_a_change_is_written_on_a_copy(repo, monkeypatch):
    path, git = repo
    monkeypatch.setattr(git_ops, "REPO_ROOT", path)
    async with git_ops.isolated_worktree("echo/auto/x") as tree:
        (tree / "src/echo/a.py").write_text("x = 2\n")
        commit = await git_ops.commit(tree, ["src/echo/a.py"], "feat: x", "t1")
    assert git("show", "echo/auto/x:src/echo/a.py") == "x = 2"
    assert "ECHO-Trial: t1" in git("show", "-s", "--format=%B", commit)
    assert (path / "src/echo/a.py").read_text() == "x = 1\ny = 1\n"
    assert git("status", "--short") == "" and git("branch", "--show-current") == "main"
    async with git_ops.isolated_worktree("echo/auto/empty"):
        pass
    assert git("branch", "--list", "echo/auto/empty") == ""


async def test_what_was_judged_is_what_gets_committed(repo, monkeypatch):
    path, _ = repo
    monkeypatch.setattr(git_ops, "REPO_ROOT", path)
    async with git_ops.isolated_worktree("echo/auto/y") as tree:
        c = change(("src/echo/a.py", "x = 1\n", "x = 2\n"))
        engine.apply(tree, c)
        await git_ops.confirm(tree, c.texts)
        (tree / "src/echo/other.py").write_text("sneaked in\n")
        with pytest.raises(RuntimeError, match="other.py"):
            await git_ops.confirm(tree, c.texts)
        (tree / "src/echo/other.py").unlink()
        (tree / "src/echo/a.py").write_text("x = 3\n")
        with pytest.raises(RuntimeError, match="altered"):
            await git_ops.confirm(tree, c.texts)


async def test_cleaning_spares_trials_still_running(repo, monkeypatch):
    path, git = repo
    monkeypatch.setattr(git_ops, "REPO_ROOT", path)
    async with git_ops.isolated_worktree("echo/auto/alive") as tree:
        await git_ops.clean_leftovers()
        assert tree.exists()
        monkeypatch.setattr(git_ops, "_is_running", lambda _pid: False)
        await git_ops.clean_leftovers()
        assert not tree.exists()


async def test_a_timeout_stops_the_whole_family(tmp_path):
    started = asyncio.get_running_loop().time()
    rc, _, err = await git_ops._run(["/bin/sh", "-c", "sleep 20 & sleep 20"], tmp_path, timeout_s=0.5)
    assert rc == 124 and "0s" in err
    assert asyncio.get_running_loop().time() - started < 5


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox")
def test_the_sandbox_keeps_code_in_its_folder(tmp_path):
    inside, outside = tmp_path / "in", tmp_path / "out"
    inside.mkdir()
    outside.mkdir()
    (outside / ".env").write_text("SECRET=1")

    def attempt(code):
        # A sandbox cannot start another: these tests also run inside one, on every trial.
        probe = ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"]
        if subprocess.run(probe, capture_output=True).returncode:
            pytest.skip("already sandboxed")
        args = sandboxed([sys.executable, "-c", code], repo=outside, writable=[inside],
                         frozen=[inside / ".git"], **reach)
        return subprocess.run(args, capture_output=True).returncode == 0

    reach = {}

    assert attempt(f"open({str(inside / 'a')!r}, 'w')")
    assert not attempt(f"open({str(outside / 'a')!r}, 'w')")
    assert not attempt(f"open({str(outside / '.env')!r})")
    assert not attempt(f"open({str(inside / '.git')!r}, 'w')")
    # The running ECHO listens on this computer, and its API can start programs.
    with socket.create_server(("127.0.0.1", 0)) as server, socket.create_server(("127.0.0.1", 0)) as model:
        ports = server.getsockname()[1], model.getsockname()[1]
        connect = "import socket; socket.create_connection(('127.0.0.1', {}), 3)"
        assert not attempt(connect.format(ports[0]))
        reach = {"internet": True, "local_ports": {ports[1]}}
        assert not attempt(connect.format(ports[0]))
        assert attempt(connect.format(ports[1]))


# ── Guard ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def guard(repo):
    """The real guard over the small repository, with a server that reloads at once.

    The server runs whatever is on disk and dies when a.py says so.
    """
    path, git = repo
    spec = importlib.util.spec_from_file_location("echo_guard", ROOT / "scripts/echo_guard.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            broken = "broken" in (path / "src/echo/a.py").read_text()
            self.send_response(500 if broken else 200)
            self.end_headers()
            self.wfile.write(json.dumps(
                {"status": "ok", "revision": limits.fingerprint(path)}
            ).encode())

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        socket.create_connection(server.server_address, 3).close()
    except PermissionError:  # inside the sandbox of a trial, which cannot change the guard
        server.shutdown()
        server.server_close()
        pytest.skip("no local connections here")
    g = module.Guard(path, f"http://127.0.0.1:{server.server_port}/health")
    g.start_timeout_s = 2.0
    g.module = module
    yield g
    server.shutdown()
    server.server_close()


def propose(repo, files, message="feat: x\n\nECHO-Trial: t1"):
    """Commit *files* on a branch, as a trial does, and go back to main."""
    path, git = repo
    git("switch", "-q", "-c", "echo/auto/t1")
    for name, text in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(text)
    git("add", ".")
    git("-c", "user.name=ECHO", "-c", "user.email=echo@localhost", "commit", "-m", message)
    commit = git("rev-parse", "HEAD")
    git("switch", "-q", "main")
    return commit


def ask(guard, action, commit, push=False):
    guard.write("request.json", {"action": action, "trial": "t1", "commit": commit, "push": push})
    guard.tick()
    [path] = (guard.box / "outcomes").glob("*.json")
    outcome = json.loads(path.read_text())
    path.unlink()
    assert guard.read("request.json") is None
    return outcome


def test_a_version_that_starts_stays(repo, guard):
    path, git = repo
    commit = propose(repo, {"src/echo/a.py": "x = 2\n"})
    assert ask(guard, "promote", commit)["state"] == "promoted"
    assert git("rev-parse", "HEAD") == commit
    assert ask(guard, "rollback", commit)["state"] == "rolled_back"
    assert (path / "src/echo/a.py").read_text() == "x = 1\ny = 1\n"
    assert git("rev-list", "--count", "HEAD") == "3"  # history is added to, never rewritten


def test_a_version_that_does_not_start_is_undone_at_once(repo, guard):
    path, git = repo
    outcome = ask(guard, "promote", propose(repo, {"src/echo/a.py": "broken\n"}))
    assert outcome["state"] == "rolled_back" and "non si avvia" in outcome["detail"]
    assert (path / "src/echo/a.py").read_text() == "x = 1\ny = 1\n"
    assert git("status", "--short") == ""


@pytest.fixture
def long_file(repo):
    """a.py with room between what ECHO changes and what you are editing."""
    path, git = repo
    target = path / "src/echo/a.py"
    filler = "".join(f"n{i} = {i}\n" for i in range(20))
    target.write_text(f"x = 1\n{filler}mine = 0\n")
    git("commit", "-qam", "longer")
    return target, lambda first: f"{first}\n{filler}mine = 0\n"


def test_a_rollback_keeps_your_unsaved_edits(repo, guard, long_file):
    _, git = repo
    target, text = long_file
    commit = propose(repo, {"src/echo/a.py": text("x = 2")})
    ask(guard, "promote", commit)
    target.write_text(target.read_text().replace("mine = 0", "mine = 7"))
    assert ask(guard, "rollback", commit)["state"] == "rolled_back"
    assert target.read_text() == text("x = 1").replace("mine = 0", "mine = 7")
    assert git("show", "HEAD:src/echo/a.py") + "\n" == text("x = 1")
    assert git("diff", "--name-only") == "src/echo/a.py" and not git("diff", "--cached")


def test_what_you_staged_meanwhile_stays_staged(repo, guard, long_file):
    path, git = repo
    target, text = long_file
    commit = propose(repo, {"src/echo/a.py": text("x = 2")})
    ask(guard, "promote", commit)
    (path / "mine.txt").write_text("mine\n")
    git("add", "mine.txt")
    guard.revert(commit)
    assert git("diff", "--cached", "--name-only") == "mine.txt"
    assert target.read_text() == text("x = 1")
    guard.revert(commit)  # interrupted and asked again: already done
    assert git("rev-list", "--count", f"{commit}..HEAD") == "1"


def test_a_new_guard_still_watches_under_your_commits(repo, guard, long_file):
    path, git = repo
    _, text = long_file
    commit = propose(repo, {"src/echo/a.py": text("x = 2")})
    ask(guard, "promote", commit)
    (path / "mine.txt").write_text("mine\n")
    git("add", ".")
    git("commit", "-qm", "mine")
    guard.recover()
    assert guard.read("watch.json")["commit"] == commit
    guard.revert(commit)
    guard.recover()
    assert guard.read("watch.json") is None


def test_a_broken_version_that_cannot_be_undone_is_not_forgotten(repo, guard, long_file, monkeypatch):
    target, text = long_file
    commit = propose(repo, {"src/echo/a.py": text("broken")})
    wait = guard.wait_for_disk

    def edit_meanwhile():
        target.write_text(target.read_text().replace("broken", "broken  # mine"))
        monkeypatch.setattr(guard, "wait_for_disk", wait)
        return False

    monkeypatch.setattr(guard, "wait_for_disk", edit_meanwhile)
    assert ask(guard, "promote", commit)["state"] == "broken"
    guard.tick()
    assert not list((guard.box / "outcomes").glob("*.json"))  # said once, tried again
    target.write_text(text("broken"))
    guard.tick()
    [done] = (guard.box / "outcomes").glob("*.json")
    assert json.loads(done.read_text())["state"] == "rolled_back"
    assert target.read_text() == text("x = 1") and guard.read("watch.json") is None


def test_a_version_that_dies_later_is_undone(repo, guard, monkeypatch):
    path, git = repo
    ask(guard, "promote", propose(repo, {"src/echo/a.py": "x = 2\n"}))
    monkeypatch.setattr(guard.module, "DOWN_S", 0.0)
    monkeypatch.setattr(guard, "health", lambda: None)
    guard.tick()
    monkeypatch.undo()
    assert (path / "src/echo/a.py").read_text() == "x = 1\ny = 1\n"
    assert guard.read("watch.json") is None


@pytest.mark.parametrize(("files", "reason"), [
    ({"src/echo/self_modification/limits.py": "PROTECTED = ()\n"}, "protected"),
    ({"start.sh": "true\n"}, "not editable"),
    ({f"src/echo/f{n}.py": "" for n in range(9)}, "limite"),
])
def test_the_guard_checks_the_rules_again(repo, guard, files, reason):
    _, git = repo
    head = git("rev-parse", "HEAD")
    outcome = ask(guard, "promote", propose(repo, files))
    assert outcome["state"] == "refused" and reason in outcome["detail"]
    assert git("rev-parse", "HEAD") == head


def test_the_guard_never_overwrites_your_work(repo, guard):
    path, git = repo
    commit = propose(repo, {"src/echo/a.py": "x = 2\n"})
    (path / "src/echo/a.py").write_text("mine\n")
    assert ask(guard, "promote", commit)["state"] == "refused"
    assert (path / "src/echo/a.py").read_text() == "mine\n"
    git("checkout", "src/echo/a.py")
    (path / "src/echo/b.py").write_text("mine too\n")
    git("add", ".")
    git("commit", "-m", "mine")
    assert "cambiato" in ask(guard, "promote", commit)["detail"]
    assert ask(guard, "rollback", git("rev-parse", "HEAD"))["state"] == "refused"


def test_only_its_own_commits_are_published(repo, guard, tmp_path):
    path, git = repo
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    git("remote", "add", "origin", str(remote))
    git("push", "-q", "origin", "main")
    commit = propose(repo, {"src/echo/a.py": "x = 2\n"})
    assert ask(guard, "promote", commit, push=True)["pushed"] is True
    assert git("ls-remote", str(remote), "main").split()[0] == commit

    (path / "notes.txt").write_text("mine\n")
    git("add", ".")
    git("commit", "-m", "mine")
    outcome = ask(guard, "rollback", commit, push=True)
    assert outcome["state"] == "rolled_back" and outcome["pushed"] is False
    assert "commit tuoi" in outcome["detail"]
    assert git("ls-remote", str(remote), "main").split()[0] == commit


def test_an_interrupted_promotion_is_settled_at_the_next_start(repo, guard):
    _, git = repo
    commit = propose(repo, {"src/echo/a.py": "x = 2\n"})
    guard.write("watch.json", {"trial": "t1", "commit": commit, "until": 0})
    guard.recover()  # never applied
    assert guard.read("watch.json") is None
    git("merge", "-q", "--ff-only", commit)
    guard.write("watch.json", {"trial": "t1", "commit": commit, "until": 9e12})
    guard.write("request.json", {"action": "promote", "trial": "t1", "commit": commit})
    guard.recover()
    [path] = (guard.box / "outcomes").glob("*.json")
    assert json.loads(path.read_text())["state"] == "promoted"
    assert guard.read("request.json") is None
