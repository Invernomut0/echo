"""Environment handed to child processes.

The server loads all of ``.env`` into ``os.environ``. Children used to inherit it whole,
so third-party MCP servers received every API key and ``GITHUB_TOKEN``, and a pytest run
started from ECHO inherited the path of the real database.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

_ALLOWED = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR", "TZ",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
})
_ALLOWED_PREFIXES = ("LC_", "XDG_", "UV_CACHE", "UV_PYTHON", "NVM_")


def child_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment plus *extra*.

    An empty value in *extra* means "pass this variable through from my own
    environment", so a config can name a secret without containing it.
    """
    env = {
        k: v for k, v in os.environ.items()
        if k.upper() in _ALLOWED or k.upper().startswith(_ALLOWED_PREFIXES)
    }
    for name, value in (extra or {}).items():
        resolved = value or os.environ.get(name, "")
        if resolved:
            env[name] = resolved
    return env
