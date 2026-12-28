# Module 22: Python Tools

**Source:** `src/echo/pytools/`, `src/echo/api/routers/pytools.py`, `frontend/src/components/ToolsPanel.tsx`

ECHO can write its own tools in Python, keep them and run them. When a task needs computation,
parsing, data processing or an HTTP call that no existing tool does, it writes one, tests it and
from then on calls it like any other tool. The page **Tools** (group *Autonomia*) lists every
tool, with its code, its last outcome and a switch to enable or disable it.

## A tool

A tool is a name (`snake_case`, 2–48 characters), a description, a JSON Schema of its arguments
and Python source that defines a top-level `run`:

```python
def run(text: str) -> dict:
    """Count words and characters."""
    return {"words": len(text.split()), "chars": len(text)}
```

`run` receives the arguments as keyword arguments and returns a JSON-serialisable value
(anything else is returned as its `repr`). `async def run` works too. What it `print`s is
returned alongside the result. Code that does not parse, or has no top-level `run`, is refused
with the reason, so the model can fix it and try again.

## From chat

| Tool | What it does |
|---|---|
| `echo__pytool_create` | writes and keeps a new tool, enabled unless `PYTOOLS_AUTO_ENABLE=false`; `test_arguments` runs it once right away |
| `echo__pytool_update` | new code, description or parameters for an existing tool; optional test run |
| `echo__pytool_list` | lists the tools; with `name`, also that tool's code and parameters |
| `echo__pytool_run` | runs an enabled tool by name — usable in the same turn the tool was written |

Every **enabled** tool is also offered to the model as `pytool__<name>` with its own schema.
Disabled tools are removed from the model's tool list and refuse to run; only the person can
enable them again, from the page. ECHO's updates never change whether a tool is enabled.

Disabling stops one tool, not ECHO's ability to write tools: it could write the same code again
under another name. To review every tool before it can run, set `PYTOOLS_AUTO_ENABLE=false`: the
tools ECHO writes are then saved disabled, and the page says so.

## Running

The code never runs inside the server. Each call starts a new `python -I` (ECHO's own
interpreter, so its installed packages such as `httpx` are importable) and:

- passes only the minimal environment of `core/subprocess_env.py`: no API keys, no `GITHUB_TOKEN`;
- runs in its own working folder, `PYTOOLS_WORKDIR` (default `data/tools/`), where it may keep files;
- is killed, with its whole process group, after `PYTOOLS_TIMEOUT_S` seconds (default 300, 5 minutes);
- keeps at most 1 MB of each of stdout and stderr in the server, and stops a tool that writes more;
  8 000 characters of each are returned;
- does not wait for processes the tool started and left running: once `run` has returned, the
  tool's process group is killed and the call ends.

This is isolation from the server, not a sandbox: a tool can read and write files the user can
and has open internet access (HTTP, HTTPS, DNS). The model is told so, and a failed network call
comes back with a hint that the error is the host's, so one site that does not answer is not
mistaken for a blocked network. Disable or delete any tool you do not want ECHO to use.

Each run updates the tool's count, time, duration and last error.

## API

| Method | Path | |
|---|---|---|
| GET | `/api/tools` | all tools with code and last outcome, `total`, `enabled`, `auto_enable` |
| POST | `/api/tools` | `{"name", "description", "code", "parameters", "enabled"}`; `201`, `422` if invalid or the name is taken |
| PATCH | `/api/tools/{name}` | any of `description`, `code`, `parameters`, `enabled` |
| POST | `/api/tools/{name}/run` | `{"arguments": {...}}` → `ok`, `result` or `error`/`traceback`, `stdout`, `stderr`, `duration_ms` |
| DELETE | `/api/tools/{name}` | remove a tool |

Tools are stored in the `python_tools` table of the SQLite database.
