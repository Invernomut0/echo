"""Runs code a model just wrote with as little reach as possible.

On macOS the kernel sandbox stops it from writing outside its own folders, from reading
keys and ECHO's data, and from reaching the network or the running ECHO. Elsewhere there is no
equivalent without extra software: the code still gets no secrets in its environment.
"""

from __future__ import annotations

import sys
from collections.abc import Collection
from pathlib import Path

_SANDBOX = Path("/usr/bin/sandbox-exec")


def _quoted(path: Path) -> str:
    return '"' + str(path.resolve()).replace("\\", "\\\\").replace('"', '\\"') + '"'


def sandboxed(
    args: list[str],
    *,
    repo: Path,
    writable: list[Path],
    frozen: list[Path] | None = None,
    internet: bool = False,
    local_ports: Collection[int] = (),
) -> list[str]:
    """*args* wrapped so that it can write only under *writable*, minus *frozen*.

    On this computer it may connect only to *local_ports*: the running ECHO listens here too,
    and its API can start programs.
    """
    if sys.platform != "darwin" or not _SANDBOX.exists():
        return args
    home = Path.home()
    private = [home / p for p in (".ssh", ".aws", ".gnupg", ".config/gh", "Library/Keychains")]
    rules = [
        "(version 1)", "(allow default)", "(deny file-write*)",
        "(allow file-write* " + " ".join(f"(subpath {_quoted(p)})" for p in writable)
        + ' (subpath "/dev"))',
        *(f"(deny file-write* (literal {_quoted(p)}) (subpath {_quoted(p)}))" for p in frozen or []),
        "(deny file-read* " + " ".join(f"(subpath {_quoted(p)})" for p in private)
        + f" (literal {_quoted(repo / '.env')}) (subpath {_quoted(repo / 'data')}))",
        '(deny network-outbound (remote ip "localhost:*"))' if internet else "(deny network-outbound)",
    ]
    if internet:  # name resolution goes through a socket of the system
        rules.append("(allow network-outbound (literal \"/private/var/run/mDNSResponder\"))")
    rules += [f'(allow network-outbound (remote ip "localhost:{port}"))' for port in local_ports]
    return [str(_SANDBOX), "-p", "".join(rules), *args]
