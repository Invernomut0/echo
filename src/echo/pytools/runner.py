"""Running a Python tool: a separate interpreter, a time limit and no secrets.

The tool's code never runs inside the server. Each call starts ``python -I`` (ECHO's own
interpreter, so its installed packages are importable) with the minimal environment of
:func:`echo.core.subprocess_env.child_env` — no API keys, no ``GITHUB_TOKEN`` — in its own
working folder, and kills the whole process group when the time is up.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

from echo.core.config import settings
from echo.core.subprocess_env import child_env

SENTINEL = "\x1e__ECHO_TOOL_RESULT__\x1e"
MAX_STREAM = 8_000
# Kept in the server per stream; a tool that writes more is stopped.
MAX_CAPTURE = 1_000_000

_HARNESS = f"""
import asyncio, contextlib, io, json, linecache, sys, traceback
payload = json.loads(sys.stdin.read())
real_out, buf = sys.stdout, io.StringIO()
fname = "<tool " + payload["name"] + ">"
code = payload["code"]
linecache.cache[fname] = (len(code), None, code.splitlines(True), fname)
try:
    with contextlib.redirect_stdout(buf):
        ns = {{"__name__": "echo_tool", "__file__": fname}}
        exec(compile(code, fname, "exec"), ns)
        result = ns["run"](**payload["arguments"])
        if asyncio.iscoroutine(result):
            result = asyncio.run(result)
    out = {{"ok": True, "result": result}}
except BaseException as e:
    out = {{"ok": False, "error": f"{{type(e).__name__}}: {{e}}", "traceback": traceback.format_exc(limit=-6)}}
out["stdout"] = buf.getvalue()
real_out.write({SENTINEL!r} + json.dumps(out, ensure_ascii=False, default=repr))
real_out.flush()
"""


def workdir() -> Path:
    path = Path(settings.pytools_workdir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _clip(text: str) -> str:
    return text if len(text) <= MAX_STREAM else text[:MAX_STREAM] + f"\n… [{len(text) - MAX_STREAM} characters cut]"


def _kill(proc: asyncio.subprocess.Process) -> None:
    """Kill the tool and anything it started in its process group."""
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        elif proc.returncode is None:
            proc.kill()
    except OSError:
        pass


async def _read(stream: asyncio.StreamReader, proc: asyncio.subprocess.Process, buf: bytearray) -> bool:
    """Read *stream* into *buf* up to :data:`MAX_CAPTURE` bytes; past that, kill the tool.

    *buf* belongs to the caller, so what was read survives if this task is cancelled.
    """
    while chunk := await stream.read(65_536):
        if len(buf) + len(chunk) > MAX_CAPTURE:
            buf += chunk[: MAX_CAPTURE - len(buf)]
            _kill(proc)
            return True
        buf += chunk
    return False


async def _feed_and_wait(proc: asyncio.subprocess.Process, payload: bytes) -> None:
    assert proc.stdin is not None
    try:
        proc.stdin.write(payload)
        await proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass
    proc.stdin.close()
    # Not proc.wait(): it also waits for the pipes to close, and a process the tool
    # started in another session can keep them open for as long as it lives.
    while proc.returncode is None:
        await asyncio.sleep(0.02)


async def _collect(proc: asyncio.subprocess.Process, readers: list[asyncio.Task[bool]]) -> list[bool]:
    """Let the readers finish, without waiting on pipes held open by leftover processes."""
    _kill(proc)
    await asyncio.wait(readers, timeout=0.5)
    out = []
    for task in readers:
        if task.done() and not task.cancelled():
            out.append(task.result())
        else:
            task.cancel()
            out.append(False)
    transport = getattr(proc, "_transport", None)
    if transport is not None:
        transport.close()
    return out


async def execute(name: str, code: str, arguments: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
    """Run ``run(**arguments)`` from *code*; never raises, the outcome is in the dict."""
    timeout = timeout or settings.pytools_timeout_s
    started = time.monotonic()
    payload = json.dumps({"name": name, "code": code, "arguments": arguments}, ensure_ascii=False, default=str)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-X", "utf8", "-c", _HARNESS,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        cwd=workdir(), env=child_env(), start_new_session=True,
    )
    assert proc.stdout is not None and proc.stderr is not None
    out_buf, err_buf = bytearray(), bytearray()
    readers = [
        asyncio.create_task(_read(proc.stdout, proc, out_buf)),
        asyncio.create_task(_read(proc.stderr, proc, err_buf)),
    ]
    timed_out = False
    try:
        await asyncio.wait_for(_feed_and_wait(proc, payload.encode()), timeout)
    except TimeoutError:
        timed_out = True
    except BaseException:
        _kill(proc)
        for task in readers:
            task.cancel()
        raise
    out_cut, err_cut = await _collect(proc, readers)
    duration_ms = int((time.monotonic() - started) * 1000)
    stdout, stderr = out_buf.decode(errors="replace"), err_buf.decode(errors="replace")

    def failed(error: str) -> dict[str, Any]:
        return {"ok": False, "error": error, "stdout": _clip(stdout), "stderr": _clip(stderr), "duration_ms": duration_ms}

    if timed_out:
        return failed(f"timed out after {timeout:g} s")
    if out_cut or err_cut:
        return failed(f"the tool wrote more than {MAX_CAPTURE // 1_000_000} MB of output and was stopped")
    before, found, envelope = stdout.rpartition(SENTINEL)
    try:
        out, end = json.JSONDecoder().raw_decode(envelope) if found else (None, 0)
    except json.JSONDecodeError:
        out = None
    if not isinstance(out, dict):
        return failed(f"the tool process ended without a result (exit code {proc.returncode})")
    out["stdout"] = _clip(before + out.get("stdout", "") + envelope[end:])
    out["stderr"] = _clip(stderr)
    out["duration_ms"] = duration_ms
    return out
