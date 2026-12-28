"""ECHO writes a change to its own source.

1. It reads the evidence and picks the files to look at.
2. It reads those files, whole or around the lines that matter, and writes exact edits plus
   a test that shows the problem.
3. The edits must stay within ``limits``, must not add risky calls, the new test must fail
   on the current code and pass on the new one, and the checks of the CI must pass.
4. When a check fails it sees the output and may correct itself, twice.

What comes out is a commit on a branch. Whether it is worth keeping is decided elsewhere.
"""

from __future__ import annotations

import ast
import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from echo.core.config import settings
from echo.core.llm_client import llm
from echo.evolution.text import parse_json
from echo.self_modification import git_ops, limits

logger = logging.getLogger(__name__)

_ATTEMPTS = 3
_WHOLE_FILE_CHARS = 26_000
_CONTEXT_CHARS = 70_000
_AROUND = 70  # lines shown before and after a point of interest

_LOCATE = """\
You maintain ECHO, a cognitive assistant in Python (FastAPI, asyncio, SQLAlchemy) with a \
React frontend. Find the cause of this problem in its source.

PROBLEM
{problem}

ALREADY TRIED (do not repeat)
{tried}

FILES
{listing}

Answer only with JSON:
{{"diagnosis": "the cause, in one or two sentences", "files": ["path", …], "symbols": \
["function or class to look at", …]}}
At most 4 files, the ones you need to read to fix it. If the problem is not in this source \
(network down, model error, missing key) or is not worth a change: {{"files": []}}"""

_WRITE = """\
You maintain ECHO. Fix this problem with the smallest change that removes its cause.

PROBLEM
{problem}

DIAGNOSIS
{diagnosis}

SOURCE
{source}

RULES
- Change only what the fix needs. No new dependencies, notes, renames or reformatting.
- Keep the style of the file. Comment only what the code cannot say.
- You may not edit: {protected}, or any existing test.
- At most {max_files} files and {max_lines} changed lines.
- Add one new test file, {tests}/test_<topic>.py (pytest, asyncio_mode=auto; the `db` \
fixture gives an empty database). It must fail on the current code and pass after the fix, \
without network and without a model: replace `echo.core.llm_client.llm.chat` with \
monkeypatch where needed.

FORMAT, nothing else:
TITLE: what changes, in one line, in {language}
WHY: the reason, in one or two sentences, in {language}

FILE: path/of/file.py
<<<<<<< SEARCH
exact lines of the file, enough to be unique
=======
the lines that replace them
>>>>>>> REPLACE

Repeat the block for each edit, with its FILE line. For a new file leave SEARCH empty.
If no change is worth making, answer only: NONE"""

_RETRY = """\
That change did not pass:

{problem}

Write the complete answer again, in the same format, with all the edits: they are applied to \
the original files, not on top of the previous ones."""

_BLOCK = re.compile(
    r"^FILE:[ \t]*(?P<path>\S+)[ \t]*\n(?:```\w*\n)?<<<<<<< SEARCH\n(?P<old>.*?)^=======\n"
    r"(?P<new>.*?)^>>>>>>> REPLACE",
    re.MULTILINE | re.DOTALL,
)


class Rejected(Exception):
    """The change breaks a rule or fails a check. The text goes back to its author."""


@dataclass(frozen=True)
class Edit:
    path: str
    old: str
    new: str


@dataclass
class Change:
    title: str
    why: str
    edits: list[Edit]
    texts: dict[str, str] = field(default_factory=dict)  # each file as it was judged
    diff: str = ""

    @property
    def paths(self) -> list[str]:
        return list(self.texts)


# ── Reading the source ────────────────────────────────────────────────────────

def listing(root: Path) -> str:
    """Every editable file, with the first line of its description."""
    lines = []
    for folder in ("src/echo", "frontend/src"):
        for path in sorted((root / folder).rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.suffix not in (".py", ".ts", ".tsx") or limits.why_forbidden(rel):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            about = ""
            if path.suffix == ".py" and (found := re.match(r'\s*"""(.+)', text)):
                about = found[1].strip('" ')[:90]
            count = len(text.splitlines())
            lines.append(f"{rel} ({count} lines) {about}".rstrip())
    return "\n".join(lines)


def _focus(text: str, rel: str, problem: str, symbols: list[str]) -> set[int]:
    """Line numbers worth showing: those in the traceback and those of the symbols."""
    lines = {
        int(n) for n in re.findall(rf'File "[^"]*{re.escape(rel)}", line (\d+)', problem)
    }
    names = [s.split(".")[-1].strip("()") for s in symbols]
    for number, line in enumerate(text.splitlines(), 1):
        if any(re.search(rf"\b(def|class|function|const)\s+{re.escape(n)}\b", line)
               for n in names if n):
            lines.update((number, number + _AROUND))
    return lines


def excerpt(text: str, focus: set[int]) -> str:
    """*text* whole if it is short, else its beginning and the parts around *focus*."""
    if len(text) <= _WHOLE_FILE_CHARS:
        return text
    lines = text.splitlines(keepends=True)
    keep = set(range(1, 61))
    for number in focus:
        keep.update(range(number - _AROUND, number + _AROUND + 1))
    shown: list[str] = []
    last = 0
    for number in sorted(n for n in keep if 1 <= n <= len(lines)):
        if number != last + 1:
            shown.append(f"\n[… lines {last + 1}-{number - 1} not shown …]\n\n")
        shown.append(lines[number - 1])
        last = number
    if last < len(lines):
        shown.append(f"\n[… lines {last + 1}-{len(lines)} not shown …]\n")
    return "".join(shown)


def read_source(root: Path, files: list[str], problem: str, symbols: list[str]) -> str:
    parts: list[str] = []
    size = 0
    for rel in files:
        path = root / rel
        if limits.why_forbidden(rel) or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        shown = f"=== {rel}\n{excerpt(text, _focus(text, rel, problem, symbols))}"
        if parts and size + len(shown) > _CONTEXT_CHARS:
            break
        parts.append(shown)
        size += len(shown)
    return "\n\n".join(parts)


# ── Judging the change ────────────────────────────────────────────────────────

def parse_change(reply: str) -> Change | None:
    """The change in *reply*, None if the author declined."""
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL).strip()
    if text == "NONE" or text.startswith("NONE\n"):
        return None
    edits = [Edit(m["path"].strip("`"), m["old"], m["new"]) for m in _BLOCK.finditer(text)]
    if not edits:
        raise Rejected("no FILE / SEARCH / REPLACE block found in the answer")
    title = re.search(r"^TITLE:\s*(.+)", text, re.MULTILINE)
    why = re.search(r"^WHY:\s*(.+?)(?=\n\s*\n|\nFILE:)", text, re.MULTILINE | re.DOTALL)
    return Change(
        title=(title[1].replace("`", "").strip() if title else "Modifica autonoma")[:120],
        why=(" ".join(why[1].split()) if why else "")[:600],
        edits=edits,
    )


_RISKY = frozenset({
    "eval", "exec", "compile", "__import__", "os.system", "os.popen", "os.execv", "os.kill",
    "os.remove", "os.unlink", "os.rmdir", "shutil.rmtree", "asyncio.create_subprocess_exec",
    "asyncio.create_subprocess_shell", "pickle.loads", "importlib.import_module",
})
_RISKY_MODULES = frozenset({"subprocess", "socket", "ctypes", "pty", "multiprocessing"})
_RISKY_WEB = re.compile(r"dangerouslySetInnerHTML|\beval\(")


def risky_calls(source: str) -> Counter[str]:
    """Calls and imports that reach outside ECHO, by name."""
    found: Counter[str] = Counter()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if name in _RISKY or name.split(".")[0] in _RISKY_MODULES or name.endswith(".unlink"):
                found[name] += 1
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.split(".")[0] in _RISKY_MODULES)
        elif (
            isinstance(node, ast.ImportFrom)
            and (node.module or "").split(".")[0] in _RISKY_MODULES
        ):
            found[node.module or ""] += 1
    return found


def _spelled_right(tree: Path, rel: str) -> bool:
    """Whether *rel* names what is on disk letter for letter, as far as it exists.

    On a case-insensitive disk another spelling opens the same file, but git calls it new.
    """
    folder = tree
    for part in Path(rel).parts:
        names = [p.name for p in folder.iterdir()] if folder.is_dir() else []
        if part not in names and part.casefold() in {n.casefold() for n in names}:
            return False
        folder /= part
    return True


def _new_texts(tree: Path, change: Change) -> tuple[dict[str, str | None], dict[str, str]]:
    """The files before (None if new) and after the edits, nothing written yet."""
    before: dict[str, str | None] = {}
    after: dict[str, str] = {}
    for edit in change.edits:
        path = tree / edit.path
        if edit.path not in before:
            before[edit.path] = path.read_text(encoding="utf-8") if path.is_file() else None
            if reason := limits.why_forbidden(edit.path, is_new=before[edit.path] is None):
                raise Rejected(f"{edit.path}: {reason}")
            if path.resolve() != tree.resolve() / edit.path:
                raise Rejected(f"{edit.path}: symbolic links are not editable")
            if not _spelled_right(tree, edit.path):
                raise Rejected(f"{edit.path}: a file with this name exists in different case")
        current = after.get(edit.path, before[edit.path])
        if not edit.old.strip():
            if current is not None:
                raise Rejected(f"{edit.path} exists: SEARCH must contain the lines to replace")
            after[edit.path] = edit.new
            continue
        times = (current or "").count(edit.old)
        if current is None or times != 1:
            raise Rejected(
                f"{edit.path}: SEARCH found {times} times instead of once:\n{edit.old[:400]}"
            )
        after[edit.path] = current.replace(edit.old, edit.new)
    return before, after


def apply(tree: Path, change: Change) -> dict[str, str | None]:
    """Write the edits in *tree*. Returns the previous text of each file, None if new.

    Raises Rejected, with nothing written, if a rule is broken.
    """
    before, after = _new_texts(tree, change)
    code = [p for p in after if p.startswith(("src/", "frontend/"))]
    if not code:
        raise Rejected("nothing changes in the code: documentation alone solves no problem")
    if len(after) > limits.MAX_FILES:
        raise Rejected(f"{len(after)} files changed, the limit is {limits.MAX_FILES}")
    lines = sum(max(e.old.count("\n"), e.new.count("\n")) for e in change.edits if e.path in code)
    if lines > limits.MAX_CHANGED_LINES:
        raise Rejected(f"{lines} lines changed, the limit is {limits.MAX_CHANGED_LINES}")
    for path, text in after.items():
        old = before[path] or ""
        if text == old:
            raise Rejected(f"{path}: the edits change nothing")
        if path.endswith(".py"):
            try:
                added = risky_calls(text) - risky_calls(old)
            except SyntaxError as exc:
                raise Rejected(f"{path}, line {exc.lineno}: {exc.msg}") from exc
            if added:
                raise Rejected(f"{path}: not allowed to add {', '.join(sorted(added))}")
        elif len(_RISKY_WEB.findall(text)) > len(_RISKY_WEB.findall(old)):
            raise Rejected(f"{path}: not allowed to insert raw HTML or to evaluate text")
    for path, text in after.items():
        (tree / path).parent.mkdir(parents=True, exist_ok=True)
        (tree / path).write_text(text, encoding="utf-8")
    change.texts = after
    return before


def _write_back(tree: Path, texts: dict[str, str | None]) -> None:
    for path, text in texts.items():
        if text is None:
            (tree / path).unlink(missing_ok=True)
        else:
            (tree / path).write_text(text, encoding="utf-8")


async def _check(tree: Path, before: dict[str, str | None], change: Change) -> None:
    """Raise Rejected unless the new test shows the problem and every check passes."""
    tests = [p for p in change.paths if p.startswith(limits.NEW_TESTS + "/")]
    python = [p for p in change.paths if p.endswith(".py") and p not in tests]
    if python:
        if not tests:
            raise Rejected(f"a test in {limits.NEW_TESTS}/ that shows the problem is required")
        fixed: dict[str, str | None] = {
            p: (tree / p).read_text(encoding="utf-8") for p in python
        }
        _write_back(tree, {p: before[p] for p in python})
        try:
            shows_problem = await git_ops.run_pytest(tree, *tests) is not None
        finally:
            _write_back(tree, fixed)
        if not shows_problem:
            raise Rejected("the new test passes on the current code: it does not show the problem")
        if problem := await git_ops.run_pytest(tree, *tests):
            raise Rejected(problem)
    if problem := await git_ops.run_gates(tree, change.paths):
        raise Rejected(problem)
    await git_ops.confirm(tree, change.texts)


async def write_change(
    tree: Path, problem: str, tried: str, report: Callable[[str], None]
) -> Change | None:
    """Write a change for *problem* in *tree*, checked but not committed.

    None if ECHO finds nothing worth changing. Raises Rejected when no attempt passes.
    """
    model = settings.evolution_code_model or None
    report("Cerco la causa")
    plan = parse_json(await llm.chat(
        [{"role": "user", "content": _LOCATE.format(
            problem=problem, tried=tried or "(nothing)", listing=listing(tree))}],
        temperature=0.2, max_tokens=16_000, model=model, timeout_s=settings.evolution_timeout_s,
    ))
    files = [str(f) for f in plan.get("files") or []][:4]
    if files:
        # The files of the traceback come first: a guess about the cause may leave them out.
        named = re.findall(r'File "(src/echo/[^"]+\.py)"', problem)
        files = list(dict.fromkeys([*reversed(named), *files]))[:5]
    source = read_source(tree, files, problem, [str(s) for s in plan.get("symbols") or []])
    if not source:
        return None

    language = {"it": "Italian", "en": "English"}.get(settings.echo_language, settings.echo_language)
    ask = {"role": "user", "content": _WRITE.format(
        problem=problem, diagnosis=plan.get("diagnosis", ""), source=source, language=language,
        protected=", ".join(limits.PROTECTED), tests=limits.NEW_TESTS,
        max_files=limits.MAX_FILES, max_lines=limits.MAX_CHANGED_LINES,
    )}
    messages = [ask]
    failure = ""
    for attempt in range(1, _ATTEMPTS + 1):
        report(f"Scrivo la modifica, tentativo {attempt} di {_ATTEMPTS}")
        reply = await llm.chat(
            messages, temperature=0.2, max_tokens=32_000, model=model,
            timeout_s=settings.evolution_timeout_s,
        )
        before: dict[str, str | None] = {}
        try:
            change = parse_change(reply)
            if change is None:
                return None
            before = apply(tree, change)
            report(f"Verifico la modifica, tentativo {attempt} di {_ATTEMPTS}")
            await _check(tree, before, change)
            await git_ops.git(["add", "-N", "--", *change.paths], tree)
            change.diff = await git_ops.git(["diff", "--", *change.paths], tree)
            return change
        except Rejected as exc:
            failure = str(exc)
            logger.info("Attempt %d rejected: %.300s", attempt, failure)
            _write_back(tree, before)
            messages = [ask, {"role": "assistant", "content": reply},
                        {"role": "user", "content": _RETRY.format(problem=failure)}]
    raise Rejected(failure)
