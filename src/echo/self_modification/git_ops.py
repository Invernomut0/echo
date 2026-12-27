"""Git operations for ECHO self-modification.

Used only by SelfModificationEngine. Changes are made in a temporary worktree on their own
branch and proposed as a pull request: nothing here writes to the current branch.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from echo.core.subprocess_env import child_env

logger = logging.getLogger(__name__)

# ECHO repo root — git_ops.py is at REPO/src/echo/self_modification/git_ops.py
# so 4 .parent calls reach REPO root
REPO_ROOT = Path(__file__).parent.parent.parent.parent.resolve()


async def _run(
    args: list[str],
    cwd: Path = REPO_ROOT,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Run a command and return (returncode, stdout, stderr)."""
    env = child_env(extra_env)
    proc = await asyncio.create_subprocess_exec(
        *args,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")


async def _git(args: list[str], cwd: Path) -> str:
    """Run git and return stdout; raise RuntimeError with stderr on failure."""
    rc, out, err = await _run(["git", *args], cwd=cwd)
    if rc != 0:
        raise RuntimeError(f"git {args[0]} failed: {(err or out).strip()[:500]}")
    return out.strip()


@asynccontextmanager
async def isolated_worktree(branch: str) -> AsyncIterator[Path]:
    """Check out *branch*, created from HEAD, in a temporary directory.

    The running code and the user's uncommitted work are never touched. The branch is
    deleted on exit if nothing was committed to it.
    """
    parent = Path(tempfile.mkdtemp(prefix="echo_selfmod_"))
    path = parent / "repo"
    base = await _git(["rev-parse", "HEAD"], REPO_ROOT)
    try:
        await _git(["worktree", "add", "-b", branch, str(path), "HEAD"], REPO_ROOT)
        yield path
    finally:
        await _run(["git", "worktree", "remove", "--force", str(path)])
        shutil.rmtree(parent, ignore_errors=True)
        await _run(["git", "worktree", "prune"])
        rc, tip, _ = await _run(["git", "rev-parse", "--verify", f"refs/heads/{branch}"])
        if rc == 0 and tip.strip() == base:
            await _run(["git", "branch", "-D", branch])


async def run_tests(worktree: Path, timeout_s: float = 300.0) -> tuple[bool, str]:
    """Run the unit suite against *worktree*. Returns (passed, tail of the output)."""
    env = child_env()
    # Precedes the editable install, which points at the live source tree.
    env["PYTHONPATH"] = str(worktree / "src")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pytest", "tests/unit", "-q", "-x", "-p", "no:cacheprovider",
        cwd=str(worktree),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return False, f"tests did not finish within {timeout_s:.0f}s"
    return proc.returncode == 0, out.decode(errors="replace")[-1500:]


async def commit(worktree: Path, paths: list[str], message: str) -> None:
    await _git(["add", "--", *paths], worktree)
    await _git(["commit", "-m", message], worktree)


async def push_branch(branch: str) -> None:
    """Push *branch* and nothing else.

    The token is injected via a short-lived GIT_ASKPASS script so it never appears in
    process arguments or logs.
    """
    from echo.core.config import settings  # lazy import to avoid circular deps

    extra_env = {"GIT_TERMINAL_PROMPT": "0"}  # never hang waiting for input
    askpass: Path | None = None
    token = settings.github_token.strip()
    if token:
        fd, name = tempfile.mkstemp(prefix="echo_askpass_", suffix=".sh")
        askpass = Path(name)
        with os.fdopen(fd, "w") as f:
            f.write(
                "#!/bin/sh\ncase \"$1\" in\n"
                "Username*) echo x-access-token ;;\n"
                f"*) echo {shlex.quote(token)} ;;\nesac\n"
            )
        askpass.chmod(stat.S_IRWXU)
        extra_env["GIT_ASKPASS"] = str(askpass)
    try:
        ref = f"refs/heads/{branch}"
        rc, out, err = await _run(["git", "push", "origin", f"{ref}:{ref}"], extra_env=extra_env)
    finally:
        if askpass:
            askpass.unlink(missing_ok=True)
    if rc != 0:
        raise RuntimeError(f"git push failed: {(err or out).strip()[:500]}")


def parse_github_repo(remote: str) -> str | None:
    """Return ``owner/name`` for a GitHub remote URL."""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", remote.strip())
    return f"{m[1]}/{m[2]}" if m else None


async def open_pull_request(branch: str, title: str, body: str) -> str:
    """Open a draft pull request for *branch* and return its URL."""
    from echo.core.config import settings

    repo = parse_github_repo(await _git(["remote", "get-url", "origin"], REPO_ROOT))
    if not repo:
        raise RuntimeError("origin is not a GitHub repository")
    headers = {
        "Authorization": f"Bearer {settings.github_token.strip()}",
        "Accept": "application/vnd.github+json",
    }
    async with httpx.AsyncClient(
        base_url="https://api.github.com", headers=headers, timeout=30.0
    ) as client:
        info = await client.get(f"/repos/{repo}")
        info.raise_for_status()
        r = await client.post(f"/repos/{repo}/pulls", json={
            "title": title, "body": body, "head": branch,
            "base": info.json()["default_branch"], "draft": True,
        })
        r.raise_for_status()
        return str(r.json()["html_url"])


async def validate_python(path: str) -> tuple[bool, str]:
    """Validate a Python file parses correctly. Returns (ok, error_message).

    The path is passed through ``argv`` rather than interpolated into the
    source string: ECHO derives these paths from LLM output, so a filename
    containing a quote would otherwise break out and execute arbitrary code.
    """
    rc, out, err = await _run(
        [
            sys.executable,
            "-c",
            "import ast, sys; ast.parse(open(sys.argv[1]).read()); print('OK')",
            path,
        ]
    )
    if rc == 0 and "OK" in out:
        return True, ""
    return False, (err or out).strip()


async def validate_structured(path: str) -> tuple[bool, str]:
    """Validate a JSON or YAML config file parses. Returns (ok, error_message).

    Self-modification only ever checked ``.py`` files, so a malformed config
    edit was committed silently. That is not a cosmetic failure: a broken
    ``data/mcp.json`` makes every MCP server fail to load, and ECHO then
    genuinely loses file access and web search while still believing it has
    them. Non-config extensions pass through untouched.
    """
    suffix = Path(path).suffix.lower()
    try:
        text = Path(path).read_text(encoding="utf-8")
        if suffix == ".json":
            json.loads(text)
        elif suffix in {".yaml", ".yml"}:
            import yaml  # type: ignore[import-untyped]

            yaml.safe_load(text)
        else:
            return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return True, ""


def repo_root() -> Path:
    return REPO_ROOT
