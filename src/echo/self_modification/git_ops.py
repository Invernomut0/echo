"""The copy of the repository a change is written in, and the checks it must pass there.

Nothing here touches the running code or the current branch: that is the guard's job
(``scripts/echo_guard.py``), after the checks and the evaluation.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import re
import shutil
import signal
import socket
import sys
import tempfile
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import httpx

from echo.core.config import settings
from echo.core.revision import ROOT as REPO_ROOT
from echo.core.subprocess_env import child_env
from echo.self_modification.sandbox import sandboxed

logger = logging.getLogger(__name__)

_IDENTITY = ("-c", "user.name=ECHO", "-c", "user.email=echo@localhost")
TRAILER = "ECHO-Trial"  # marks the commits ECHO made by itself; the guard looks for it


async def _run(
    args: list[str],
    cwd: Path,
    extra_env: dict[str, str] | None = None,
    timeout_s: float = 300.0,
) -> tuple[int, str, str]:
    """Run a command and return (returncode, stdout, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        *args, cwd=str(cwd), env=child_env(extra_env),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        start_new_session=True,  # so that what it started can be stopped with it
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except BaseException as exc:
        await stop_group(proc)
        if isinstance(exc, TimeoutError):
            return 124, "", f"did not finish within {timeout_s:.0f}s"
        raise
    return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")


async def stop_group(proc: asyncio.subprocess.Process, polite_s: float = 0.0) -> None:
    """Stop *proc* and everything it started, frozen or not."""
    def send(number: signal.Signals) -> None:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, number)

    if proc.returncode is None and polite_s:
        send(signal.SIGTERM)
        with suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), polite_s)
    send(signal.SIGKILL)  # also when the leader is gone: its children may not be
    await proc.wait()


async def git(args: Sequence[str], cwd: Path | None = None) -> str:
    """Run git and return stdout; raise RuntimeError with stderr on failure."""
    rc, out, err = await _run(["git", *args], cwd or REPO_ROOT)
    if rc != 0:
        raise RuntimeError(f"git {args[0]} failed: {(err or out).strip()[:500]}")
    return out.strip()


@asynccontextmanager
async def isolated_worktree(branch: str) -> AsyncIterator[Path]:
    """Check out *branch*, created from HEAD, in a temporary directory.

    The branch is deleted on exit if nothing was committed to it.
    """
    repo = REPO_ROOT
    parent = Path(tempfile.mkdtemp(prefix=f"echo_selfmod_{os.getpid()}_")).resolve()
    path = parent / "repo"
    base = await git(["rev-parse", "HEAD"], repo)
    try:
        await git(["worktree", "add", "-b", branch, str(path), "HEAD"], repo)
        yield path
    finally:
        await _run(["git", "worktree", "remove", "--force", str(path)], repo)
        shutil.rmtree(parent, ignore_errors=True)
        await _run(["git", "worktree", "prune"], repo)
        rc, tip, _ = await _run(["git", "rev-parse", "--verify", f"refs/heads/{branch}"], repo)
        if rc == 0 and tip.strip() == base:
            await delete_branch(branch)


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


async def clean_leftovers() -> None:
    """Remove what trials cut short by a crash left behind: copies, branches, processes."""
    listed = await git(["worktree", "list", "--porcelain"])
    for block in listed.split("\n\n"):
        path = Path(block.split("\n", 1)[0].removeprefix("worktree "))
        owner = re.match(r"echo_selfmod_(\d+)_", path.parent.name)
        if owner and not _is_running(int(owner[1])):  # another ECHO may be at work on this repo
            await _run(["git", "worktree", "remove", "--force", str(path)], REPO_ROOT)
            shutil.rmtree(path.parent, ignore_errors=True)
    try:
        _, table, _ = await _run(["ps", "-axo", "pid=,ppid=,command="], REPO_ROOT)
    except OSError:
        return  # not available: no harm, a leftover only wastes some computing
    for line in table.splitlines():
        pid, parent, command = line.split(None, 2)
        # Its parent was ECHO; without one it would use the model, or stay frozen, for ever.
        if parent == "1" and "echo.evaluation --child" in command and "/echo_trial_" in command:
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(int(pid), signal.SIGKILL)


# Files the build touches, which are not part of the change.
_BYPRODUCTS = frozenset({"frontend/node_modules", "frontend/tsconfig.tsbuildinfo"})


async def confirm(tree: Path, texts: dict[str, str]) -> None:
    """Raise unless *tree* holds exactly the change that was checked.

    The checks run code written by a model, which could have rewritten the sources, or
    changed other files, after they had been judged.
    """
    for path, text in texts.items():
        if (tree / path).read_text(encoding="utf-8") != text:
            raise RuntimeError(f"{path} was altered during the checks")
    status = await git(["-c", "core.quotepath=off", "status", "--porcelain",
                        "--untracked-files=all"], tree)
    changed = {line[2:].strip() for line in status.splitlines()}
    if extra := changed - texts.keys() - _BYPRODUCTS:
        raise RuntimeError(f"unexpected changes: {', '.join(sorted(extra))[:300]}")


async def commit(tree: Path, paths: list[str], message: str, trial_id: str) -> str:
    """Commit *paths* and nothing else, signed as ECHO. Returns the commit."""
    await git(["add", "--", *paths], tree)
    await git([*_IDENTITY, "commit", "-m", f"{message}\n\n{TRAILER}: {trial_id}"], tree)
    return await git(["rev-parse", "HEAD"], tree)


async def delete_branch(branch: str) -> None:
    await _run(["git", "branch", "-D", branch], REPO_ROOT)


# ── Checks ────────────────────────────────────────────────────────────────────

async def _check(
    tree: Path, name: str, args: list[str], timeout_s: float, cwd: Path | None = None
) -> str | None:
    """Run one check in the sandbox. Returns what went wrong, None if it passed."""
    with tempfile.TemporaryDirectory(prefix="echo_check_", ignore_cleanup_errors=True) as tmp:
        rc, out, err = await _run(
            # Not .git: git runs programs named in its configuration, outside the sandbox.
            sandboxed(args, repo=REPO_ROOT, writable=[tree, Path(tmp)], frozen=[tree / ".git"]),
            cwd or tree,
            # Precedes the editable install, which points at the live source tree.
            {"PYTHONPATH": str(tree / "src"), "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": tmp},
            timeout_s,
        )
    return None if rc == 0 else f"{name} failed:\n{(out + err).strip()[-2500:]}"


async def run_pytest(tree: Path, *paths: str) -> str | None:
    return await _check(tree, "tests", [
        sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
        "-m", "not integration and not e2e", *paths,
    ], settings.evolution_timeout_s)


async def run_gates(tree: Path, paths: list[str]) -> str | None:
    """The same checks as the CI. Returns the first failure, None if all pass."""
    python = [p for p in paths if p.endswith(".py")]
    if python:
        ruff = [sys.executable, "-m", "ruff", "check", "--no-cache", "--select", "E9,F,B",
                "--ignore", "B008,B905", *python]
        problem = (
            await _check(tree, "ruff", ruff, 60.0)
            or await _check(tree, "mypy", [sys.executable, "-m", "mypy"], settings.evolution_timeout_s)
            # Apart, so that a new test cannot interfere with the existing ones.
            or await run_pytest(tree, "tests", "--ignore=tests/autonomous")
            or await _run_own_tests(tree)
            or await starts(tree)
        )
        if problem:
            return problem
    if any(p.startswith("frontend/") for p in paths):
        modules = tree / "frontend" / "node_modules"
        if not modules.exists():
            modules.symlink_to(REPO_ROOT / "frontend" / "node_modules")
        npm = shutil.which("npm")
        if npm is None:
            return "frontend build failed: npm not found"
        return await _check(
            tree, "frontend build", [npm, "run", "build"], settings.evolution_timeout_s,
            tree / "frontend",
        )
    return None


async def _run_own_tests(tree: Path) -> str | None:
    if not any((tree / "tests" / "autonomous").glob("test_*.py")):
        return None  # pytest calls an empty folder a failure
    return await run_pytest(tree, "tests/autonomous")


# Every table must have the columns the new code expects: on a database that already exists
# a new column appears only with a migration, and nobody would notice until it is used.
_SCHEMA_CHECK = """
import asyncio, sys
from sqlalchemy import inspect
from echo.core.db import Base, _get_engine, init_db
async def main():
    await init_db()
    def missing(conn):
        found = inspect(conn)
        return [f"{t.name}.{c.name}" for t in Base.metadata.sorted_tables
                for c in t.columns if c.name not in {x["name"] for x in found.get_columns(t.name)}]
    async with _get_engine().connect() as conn:
        gone = await conn.run_sync(missing)
    if gone:
        sys.exit("columns without a migration: " + ", ".join(gone))
asyncio.run(main())
"""


async def _schema_problem(tree: Path, env: dict[str, str], tmp: str) -> str | None:
    """Open with the new code a database created by the current one."""
    for source in (REPO_ROOT, tree):
        command = [sys.executable, "-c", _SCHEMA_CHECK]
        if source is tree:
            command = sandboxed(command, repo=REPO_ROOT, writable=[Path(tmp)])
        rc, _, err = await _run(command, Path(tmp), {**env, "PYTHONPATH": str(source / "src")})
        if rc != 0:
            return f"existing database not usable:\n{err.strip()[-1500:]}"
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


async def starts(tree: Path, timeout_s: float = 300.0) -> str | None:
    """Start a server from *tree* on a database of the current version.

    Returns the error if the server does not answer.
    """
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="echo_smoke_") as tmp:
        extra = {
            "PYTHONPATH": str(tree / "src"), "TMPDIR": tmp, "SQLITE_PATH": f"{tmp}/echo.db",
            "CHROMA_PATH": f"{tmp}/chroma", "MEMKERNEL_PATH": f"{tmp}/memkernel",
            "MEMORY_BACKEND": "echo", "CALIBRATION_AUTO": "false", "EVOLUTION_ENABLED": "false",
            "CURIOSITY_ENABLED": "false", "WIKI_SYNC_ENABLED": "false", "TELEGRAM_ENABLED": "false",
            "LLM_PROVIDER": "lm_studio", "LM_STUDIO_BASE_URL": "http://127.0.0.1:9/v1",
        }
        if problem := await _schema_problem(tree, extra, tmp):
            return problem
        proc = await asyncio.create_subprocess_exec(
            *sandboxed(
                [sys.executable, "-m", "uvicorn", "echo.api.server:app", "--port", str(port)],
                repo=REPO_ROOT, writable=[Path(tmp)],
            ),
            cwd=tmp, env=child_env(extra), start_new_session=True,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        assert proc.stderr is not None
        log: list[str] = []

        async def read() -> None:
            async for raw in proc.stderr:  # type: ignore[union-attr]
                log.append(raw.decode(errors="replace"))
                del log[:-60]

        reader = asyncio.create_task(read())
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                loop = asyncio.get_running_loop()
                deadline = loop.time() + timeout_s
                while loop.time() < deadline and proc.returncode is None:
                    try:
                        reply = await client.get(f"http://127.0.0.1:{port}/health")
                        if reply.status_code == 200:
                            return None
                    except httpx.HTTPError:
                        pass  # not listening yet
                    await asyncio.sleep(0.5)
            return "the server does not start:\n" + "".join(log)[-2500:]
        finally:
            await stop_group(proc, polite_s=15.0)
            await reader


async def validate_python(path: str) -> tuple[bool, str]:
    """Validate a Python file parses correctly. Returns (ok, error_message).

    The path is passed through ``argv`` rather than interpolated into the source string:
    ECHO derives these paths from LLM output, so a filename containing a quote would
    otherwise break out and execute arbitrary code.
    """
    rc, out, err = await _run([
        sys.executable, "-c",
        "import ast, sys; ast.parse(open(sys.argv[1]).read()); print('OK')", path,
    ], REPO_ROOT)
    if rc == 0 and "OK" in out:
        return True, ""
    return False, (err or out).strip()


async def validate_structured(path: str) -> tuple[bool, str]:
    """Validate a JSON or YAML config file parses. Returns (ok, error_message).

    A malformed ``data/mcp.json`` makes every MCP server fail to load, and ECHO then
    genuinely loses file access and web search while still believing it has them.
    """
    suffix = Path(path).suffix.lower()
    try:
        text = Path(path).read_text(encoding="utf-8")
        if suffix == ".json":
            json.loads(text)
        elif suffix in {".yaml", ".yml"}:
            import yaml  # type: ignore[import-untyped]

            yaml.safe_load(text)
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def repo_root() -> Path:
    return REPO_ROOT


def unavailable() -> str | None:
    """Why changes to the code cannot be tried here, None if they can."""
    if not (REPO_ROOT / ".git").exists():
        return "ECHO non gira da un repository git"
    for module in ("pytest", "ruff", "mypy"):
        if importlib.util.find_spec(module) is None:
            return f"manca {module}: esegui `uv sync --extra dev`"
    if not os.access(REPO_ROOT, os.W_OK):
        return "il repository non è scrivibile"
    return None
