#!/usr/bin/env python3
"""Puts ECHO's changes to its own code in place, and takes them back if they do harm.

ECHO cannot do it alone: a version that does not start cannot undo itself. This process is
started next to it by start.sh, uses only the standard library and loads its rules once, so
nothing ECHO promotes can change how it is judged while it runs.

They talk through files in data/evolution/:
  guard.json     written here every few seconds, so ECHO knows someone is watching
  request.json   written by ECHO: {"action", "trial", "commit", "branch", "push"}
  outcomes/      written here, one file per request
  watch.json     the last promotion, until it has proved stable

Promotion: rules → fast-forward → the new version must answer /health → push.
Otherwise the commit is reverted at once. For 15 minutes after, if ECHO stops answering, too.
A broken version that cannot be reverted, because you are editing the same lines, is tried
again every few seconds until it can.
"""

from __future__ import annotations

import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from importlib import util
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TRAILER = "ECHO-Trial"
IDENTITY = ("-c", "user.name=ECHO", "-c", "user.email=echo@localhost")
START_TIMEOUT_S = 240.0  # a shutdown may first have to finish what ECHO was learning
WATCH_S = 900.0
DOWN_S = 75.0


class Refused(Exception):
    """The request breaks a rule. Nothing was changed."""


def load_limits(root: Path) -> ModuleType:
    path = root / "src" / "echo" / "self_modification" / "limits.py"
    spec = util.spec_from_file_location("echo_limits", path)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Guard:
    def __init__(self, root: Path = ROOT, url: str = "http://127.0.0.1:8000/health") -> None:
        self.root = root
        self.url = url
        self.box = root / "data" / "evolution"
        self.limits = load_limits(root)
        self.start_timeout_s = START_TIMEOUT_S
        self._down_since: float | None = None
        (self.box / "outcomes").mkdir(parents=True, exist_ok=True)

    # ── Tools ─────────────────────────────────────────────────────────────────

    def git(self, *args: str, env: dict[str, str] | None = None, stdin: bytes = b"") -> str:
        return self.git_raw(*args, env=env, stdin=stdin).decode(errors="replace").strip()

    def git_raw(self, *args: str, env: dict[str, str] | None = None, stdin: bytes = b"") -> bytes:
        done = subprocess.run(
            ["git", *args], cwd=self.root, capture_output=True, timeout=120, input=stdin,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true", **(env or {})},
        )
        if done.returncode != 0:
            said = (done.stderr or done.stdout).decode(errors="replace").strip()
            raise RuntimeError(f"git {args[0]}: {said[:400]}")
        return done.stdout

    def write(self, name: str, value: dict[str, Any]) -> None:
        path = self.box / name
        part = path.with_suffix(".part")
        part.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        part.replace(path)

    def read(self, name: str) -> dict[str, Any] | None:
        try:
            data = json.loads((self.box / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def health(self) -> dict[str, Any] | None:
        try:
            with urllib.request.urlopen(self.url, timeout=5) as reply:
                data = json.loads(reply.read())
        except (OSError, ValueError, urllib.error.URLError):
            return None
        return data if isinstance(data, dict) else None

    def wait_for_disk(self) -> bool:
        """Wait until ECHO answers and is running the source now on disk."""
        deadline = time.monotonic() + self.start_timeout_s
        while time.monotonic() < deadline:
            state = self.health()
            # Read each time: you may save a file of yours in the meantime, and ECHO reload.
            if (
                state and state.get("status") == "ok"
                and state.get("revision") == self.limits.fingerprint(self.root)
            ):
                return True
            self.beat()
            time.sleep(1.0)
        return False

    def beat(self) -> None:
        self.write("guard.json", {"pid": os.getpid(), "at": time.time()})

    # ── Rules ─────────────────────────────────────────────────────────────────

    def changes(self, commit: str) -> list[tuple[str, str]]:
        """(status, path) of every file *commit* changes."""
        raw = self.git("diff-tree", "-r", "--no-commit-id", "--name-status", "--no-renames", commit)
        return [(line[0], line.split("\t", 1)[1]) for line in raw.splitlines()]

    def check(self, commit: str) -> None:
        """Raise Refused unless *commit* may go live."""
        if self.git("diff", "--cached", "--name-only"):
            raise Refused("ci sono modifiche tue in stage: non le tocco")
        if self.git("rev-parse", f"{commit}^@") != self.git("rev-parse", "HEAD"):
            raise Refused("nel frattempo il codice è cambiato: la prova non vale più")
        changed = self.changes(commit)
        if not changed or len(changed) > self.limits.MAX_FILES:
            raise Refused(f"{len(changed)} file modificati, il limite è {self.limits.MAX_FILES}")
        for status, path in changed:
            if status == "D":
                raise Refused(f"{path}: non può eliminare file")
            if reason := self.limits.why_forbidden(path, is_new=status == "A"):
                raise Refused(f"{path}: {reason}")

    # ── Actions ───────────────────────────────────────────────────────────────

    def promote(self, request: dict[str, Any]) -> dict[str, Any]:
        commit = self.git("rev-parse", "--verify", f"{request['commit']}^{{commit}}")
        self.check(commit)
        if self.health() is None:
            raise Refused("ECHO non risponde già adesso: non aggiungo una modifica")
        # Written first: if this process dies half-way, the next one knows what to check.
        self.write("watch.json", {"trial": request["trial"], "commit": commit,
                                  "until": time.time() + WATCH_S,
                                  "push": bool(request.get("push"))})
        try:
            self.git("merge", "--ff-only", commit)
        except RuntimeError as exc:
            self.forget_watch()
            raise Refused(f"non applicabile sul codice attuale: {exc}") from exc
        if not self.wait_for_disk():
            return self.rescue("la nuova versione non si avvia")
        return {"state": "promoted", "detail": "", **self.push(bool(request.get("push")))}

    def rescue(self, why: str) -> dict[str, Any]:
        """Take back the promotion under watch. If that is not possible now, keep trying."""
        watch = self.read("watch.json")
        assert watch is not None
        try:
            result = self.take_back(watch["commit"], why)
        except Exception as exc:  # noqa: BLE001 — whatever it is, giving up leaves ECHO down
            self.write("watch.json", {**watch, "broken": why})
            return {"state": "broken", "detail": f"{why}; ripristino non riuscito: {exc}"[:500]}
        self.forget_watch()
        return {**result, **self.push(bool(watch.get("push")))}

    def take_back(self, commit: str, why: str) -> dict[str, Any]:
        self.revert(commit)
        if not self.wait_for_disk():
            why = f"{why}; ECHO non risponde nemmeno dopo il ripristino".lstrip("; ")
        return {"state": "rolled_back", "detail": why}

    def revert(self, commit: str) -> None:
        """Add a commit that undoes *commit*, leaving your unsaved work where it is.

        ``git revert`` refuses as soon as a file it needs has other changes. Here the undo is
        prepared aside, and only lines you are editing too can stop it.
        """
        if self.is_undone(commit):
            return  # a previous guard did it and was stopped before saying so
        patch = self.git_raw(
            "diff-tree", "-p", "--binary", "--no-ext-diff", "--no-textconv",
            "--src-prefix=a/", "--dst-prefix=b/", f"{commit}^", commit,
        )
        self.git("apply", "--reverse", "--check", stdin=patch)
        self.git("apply", "--reverse", "--cached", "--check", stdin=patch)
        subject = self.git("show", "-s", "--format=%s", commit)
        head = self.git("rev-parse", "HEAD")
        with tempfile.TemporaryDirectory(prefix="echo_guard_") as tmp:
            aside = {"GIT_INDEX_FILE": f"{tmp}/index"}
            self.git("read-tree", head, env=aside)
            self.git("apply", "--reverse", "--cached", env=aside, stdin=patch)
            tree = self.git("write-tree", env=aside)
        undo = self.git(
            *IDENTITY, "commit-tree", tree, "-p", head, "-m",
            f"revert(autonomous): {subject}\n\nReverts {commit}.\n\n{TRAILER}: rollback",
        )
        self.git("apply", "--reverse", stdin=patch)
        self.git("apply", "--reverse", "--cached", stdin=patch)  # what you staged stays staged
        self.git("update-ref", "-m", "echo guard: rollback", "HEAD", undo, head)

    def is_undone(self, commit: str) -> bool:
        return bool(self.git(
            "log", "--format=%H", "-F", f"--grep=Reverts {commit}.", f"{commit}..HEAD"
        ))

    def rollback(self, request: dict[str, Any]) -> dict[str, Any]:
        commit = self.git("rev-parse", "--verify", f"{request['commit']}^{{commit}}")
        if TRAILER not in self.git("show", "-s", "--format=%B", commit):
            raise Refused("non è una modifica fatta da ECHO")
        if self.git("diff", "--cached", "--name-only"):
            raise Refused("ci sono modifiche tue in stage: non le tocco")
        result = self.take_back(commit, "")
        watch = self.read("watch.json")
        if watch is not None and watch["commit"] == commit:
            self.forget_watch()
        return {**result, **self.push(bool(request.get("push")))}

    def is_own(self, sha: str) -> bool:
        """Made by ECHO and not touched since: amending it changes who committed it."""
        email, _, body = self.git("show", "-s", "--format=%ce%n%B", sha).partition("\n")
        return email == "echo@localhost" and TRAILER in body

    def push(self, wanted: bool) -> dict[str, Any]:
        """Publish, if everything unpublished is ECHO's own work. Never forces."""
        if not wanted:
            return {"pushed": False}
        try:
            branch, head = self.git("symbolic-ref", "--short", "HEAD"), self.git("rev-parse", "HEAD")
            with self.credentials() as env:
                self.git("fetch", "--quiet", "origin", branch, env=env)
                remote = self.git("rev-parse", "FETCH_HEAD")
                if self.git("rev-list", "--count", f"{head}..{remote}") != "0":
                    return {"pushed": False, "detail": (
                        "attiva qui ma non pubblicata: su GitHub ci sono commit che qui mancano")}
                if not all(self.is_own(sha) for sha in self.git("rev-list", f"{remote}..{head}").split()):
                    return {"pushed": False, "detail": (
                        "attiva qui ma non pubblicata: ci sono anche commit tuoi da pubblicare")}
                # That commit and not HEAD: you may have committed in the meantime.
                self.git("push", "--quiet", "origin", f"{head}:refs/heads/{branch}", env=env)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            return {"pushed": False, "detail": f"attiva qui ma non pubblicata: {exc}"[:400]}
        return {"pushed": True}

    def credentials(self) -> _Credentials:
        return _Credentials(self.root / ".env")

    def forget_watch(self) -> None:
        (self.box / "watch.json").unlink(missing_ok=True)
        self._down_since = None

    # ── Loop ──────────────────────────────────────────────────────────────────

    def answer(self, request: dict[str, Any]) -> dict[str, Any]:
        actions = {"promote": self.promote, "rollback": self.rollback}
        try:
            result = actions[request["action"]](request)
        except Refused as exc:
            result = {"state": "refused", "detail": str(exc)}
        except Exception as exc:  # noqa: BLE001 — ECHO is waiting for an answer
            result = {"state": "error", "detail": f"{type(exc).__name__}: {exc}"[:500]}
        return {"trial": request.get("trial"), "action": request.get("action"),
                "at": time.time(), **result}

    def report(self, outcome: dict[str, Any]) -> None:
        name = f"{int(outcome['at'] * 1000)}-{outcome['trial']}.json"
        self.write(f"outcomes/{name}", outcome)
        print(f"[guard] {outcome['action']} {outcome['trial']}: {outcome['state']} "
              f"{outcome.get('detail', '')}", flush=True)

    def tick(self) -> None:
        self.beat()
        request = self.read("request.json")
        if request is not None:
            outcome = self.answer(request)
            self.report(outcome)
            (self.box / "request.json").unlink(missing_ok=True)
            return
        self.watch()

    def watch(self) -> None:
        """Undo the last promotion if ECHO stops answering soon after it."""
        watch = self.read("watch.json")
        if watch is None:
            return
        broken = watch.get("broken")
        state = self.health()
        if state is not None and broken:
            # The version from before may still be answering: only the source on disk counts.
            if state.get("revision") == self.limits.fingerprint(self.root):
                self.forget_watch()  # someone repaired it by hand
                return
        elif state is not None:
            self._down_since = None
            if time.time() > watch["until"]:
                self.forget_watch()
            return
        self._down_since = self._down_since or time.monotonic()
        if not broken and time.monotonic() - self._down_since < DOWN_S:
            return
        result = self.rescue(broken or "ECHO ha smesso di rispondere dopo la modifica")
        if broken and result["state"] == "broken":
            return  # already said
        self.report({"trial": watch["trial"], "action": "rollback", "at": time.time(), **result})

    def recover(self) -> None:
        """Settle what a previous guard left half-way."""
        watch, request = self.read("watch.json"), self.read("request.json")
        if watch is None:
            return
        commit = watch["commit"]
        applied = self.git("merge-base", commit, "HEAD") == commit
        if not applied or self.is_undone(commit):
            self.forget_watch()
        elif request is not None and request.get("action") == "promote":
            # Applied but not confirmed: the watch below decides, with a fresh start.
            self.report({"trial": watch["trial"], "action": "promote", "at": time.time(),
                         "state": "promoted", "pushed": False,
                         "detail": "attiva qui ma non pubblicata: il guardiano è stato riavviato"})
            (self.box / "request.json").unlink(missing_ok=True)


class _Credentials:
    """GITHUB_TOKEN from .env through GIT_ASKPASS: never in arguments, logs or .git/config."""

    def __init__(self, env_file: Path) -> None:
        self._env_file = env_file
        self._script: Path | None = None

    def _token(self) -> str:
        try:
            lines = self._env_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return ""
        for line in lines:
            name, _, value = line.partition("=")
            if name.strip() in ("GITHUB_TOKEN", "ECHO_GITHUB_TOKEN") and value.strip():
                return value.strip().strip("'\"")
        return ""

    def __enter__(self) -> dict[str, str]:
        token = self._token()
        if not token:
            return {}
        fd, name = tempfile.mkstemp(prefix="echo_askpass_", suffix=".sh")
        self._script = Path(name)
        with os.fdopen(fd, "w") as f:
            f.write('#!/bin/sh\ncase "$1" in\nUsername*) echo x-access-token ;;\n'
                    f"*) echo {shlex.quote(token)} ;;\nesac\n")
        self._script.chmod(stat.S_IRWXU)
        return {"GIT_ASKPASS": name}

    def __exit__(self, *_: object) -> None:
        if self._script is not None:
            self._script.unlink(missing_ok=True)


def main() -> None:
    guard = Guard()
    try:
        guard.recover()
        while True:
            try:
                guard.tick()
            except Exception as exc:  # noqa: BLE001 — a guard that stops guards nothing
                print(f"[guard] {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            time.sleep(3.0)
    except KeyboardInterrupt:
        pass
    finally:
        (guard.box / "guard.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
