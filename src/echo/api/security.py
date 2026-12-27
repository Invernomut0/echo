"""Access control for the HTTP and WebSocket API.

ECHO's model can call tools, so whoever reaches the API can make ECHO act on the
machine it runs on. Two modes:

* **No token** (default): only this computer. The peer must be loopback, the ``Host``
  header must name loopback (blocks DNS rebinding) and a browser ``Origin`` must be
  local or listed in ``cors_origins`` (blocks other sites from driving the API).
* **``API_TOKEN`` set**: every API call must carry it, from anywhere.
"""

from __future__ import annotations

import hmac
import json
import logging
from typing import Any
from urllib.parse import parse_qs, urlsplit

from echo.core.config import settings

logger = logging.getLogger(__name__)

_LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})
_PROTECTED = ("/api", "/ws", "/docs", "/redoc", "/openapi.json", "/health/llm")


def _is_protected(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in _PROTECTED)


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit(f"//{netloc}").hostname or "").lower()
    except ValueError:
        return ""


def _supplied_token(scope: dict[str, Any], headers: dict[str, str]) -> str:
    scheme, _, value = headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    # Browsers cannot set headers on a WebSocket handshake.
    if scope["type"] == "websocket":
        query: str = scope.get("query_string", b"").decode()
        return parse_qs(query).get("token", [""])[0]
    return ""


def check_access(scope: dict[str, Any]) -> tuple[int, str] | None:
    """Return ``(status, reason)`` when the request must be refused, else None."""
    if not _is_protected(scope["path"]):
        return None
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}

    token = settings.api_token.strip()
    if token:
        supplied = _supplied_token(scope, headers)
        if hmac.compare_digest(supplied.encode(), token.encode()):
            return None
        return 401, "Missing or wrong API token."

    client = scope.get("client")
    if not client or client[0] not in _LOOPBACK_NAMES:
        return 403, "Remote access needs API_TOKEN to be set in .env."
    if _hostname(headers.get("host", "")) not in _LOOPBACK_NAMES:
        return 403, "Unexpected Host header."
    origin = headers.get("origin")
    if (
        origin
        and origin not in settings.cors_origins
        and urlsplit(origin).hostname not in _LOOPBACK_NAMES
    ):
        return 403, "Origin not allowed."
    return None


class AccessControlMiddleware:
    """Pure ASGI, so it covers WebSockets and never buffers SSE responses."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        refusal = check_access(scope)
        if refusal is None:
            await self.app(scope, receive, send)
            return

        status, reason = refusal
        logger.warning("Refused %s %s: %s", scope["type"], scope["path"], reason)
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 4401, "reason": reason})
            return
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({"type": "http.response.body", "body": json.dumps({"detail": reason}).encode()})
