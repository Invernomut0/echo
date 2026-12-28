"""MCPClientManager — persistent connections to MCP servers.

Design
------
* Reads configuration from  ``data/mcp.json``  (see ``mcp.json.example``).
* Each server entry describes a *stdio* or *sse* (HTTP) transport.
* Connections are established at startup and kept alive; if a server dies
  the manager marks it as "disconnected" and re-tries on the next call.
* Tools are namespaced as  ``<server_name>__<tool_name>``  to avoid clashes.
* The manager exposes helpers that return tools in the *OpenAI function-call*
  format so they can be passed directly to ``LLMClient.chat_with_tools()``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echo.core.subprocess_env import child_env

logger = logging.getLogger(__name__)

# Default config path (relative to project root, i.e. where the server is run from)
_DEFAULT_CONFIG = Path("data/mcp.json")

# Word tokeniser used by tool relevance scoring.
_WORD_RE = re.compile(r"[a-z0-9]+")

# Servers whose tools are always worth offering: they are few, small and
# generically useful for answering a user message. ``echo-workspace`` is ECHO's
# own file surface — dropping it makes ECHO deny that it can read or write
# files, which is both false and corrosive to its self-model.
_ALWAYS_RELEVANT_SERVERS: frozenset[str] = frozenset({
    "echo-workspace", "brave_search", "fetch", "datetime",
})


# ---------------------------------------------------------------------------
# Config models (plain dataclasses, no Pydantic dep needed here)
# ---------------------------------------------------------------------------

@dataclass
class MCPServerConfig:
    name: str
    transport: str  # "stdio" | "sse"
    # stdio fields
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    # sse fields
    url: str = ""
    # common
    enabled: bool = True
    description: str = ""
    # user-configurable extra path (e.g. for filesystem server)
    user_path: str = ""
    user_path_mode: str = "read"  # "read" | "readwrite"
    # internal marker: auto-generated companion servers, not persisted to disk
    is_derived: bool = field(default=False, repr=False, compare=False)


@dataclass
class MCPToolDef:
    """Thin wrapper around an MCP tool with its server origin."""

    server_name: str
    name: str           # raw tool name from the server
    description: str
    input_schema: dict[str, Any]

    @property
    def qualified_name(self) -> str:
        """Unique name across all connected servers: ``<server>__<tool>``."""
        return f"{self.server_name}__{self.name}"

    def to_openai(self) -> dict[str, Any]:
        """Convert to OpenAI function-call tool dict."""
        return {
            "type": "function",
            "function": {
                "name": self.qualified_name,
                "description": f"[{self.server_name}] {self.description}",
                "parameters": self.input_schema or {"type": "object", "properties": {}},
            },
        }


@dataclass
class ServerStatus:
    name: str
    transport: str
    enabled: bool
    connected: bool
    error: str | None
    tool_count: int
    description: str
    user_path: str = ""
    user_path_mode: str = "read"
    is_derived: bool = False


# ---------------------------------------------------------------------------
# Internal connection wrapper
# ---------------------------------------------------------------------------

class _ServerConnection:
    """Holds one live MCP ClientSession (stdio or SSE)."""

    def __init__(self, cfg: MCPServerConfig) -> None:
        self.cfg = cfg
        self._session: Any = None          # mcp.ClientSession
        self._task: asyncio.Task[None] | None = None  # owns the session, see _serve()
        self._stop = asyncio.Event()
        self._tools: list[MCPToolDef] = []
        self.connected: bool = False
        self.error: str | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Open the MCP session and cache the tool list."""
        self._stop = asyncio.Event()
        ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._serve(ready), name=f"mcp-{self.cfg.name}")
        try:
            await ready
            logger.info("[MCP] %s connected — %d tool(s)", self.cfg.name, len(self._tools))
        except Exception as exc:  # noqa: BLE001
            while isinstance(exc, ExceptionGroup):  # anyio wraps the actual cause
                exc = exc.exceptions[0]
            self.error = str(exc) or type(exc).__name__
            logger.warning("[MCP] %s failed to connect: %s", self.cfg.name, self.error)

    async def _serve(self, ready: asyncio.Future[None]) -> None:
        """Own the connection from open to close.

        The MCP SDK requires both to happen in the same task. Opening it in one and
        closing it in another raised "Attempted to exit cancel scope in a different task"
        at every shutdown and could leave server processes behind.
        """
        from mcp import ClientSession  # late: loads even if `mcp` is not installed

        try:
            async with (
                self._transport() as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()
                result = await session.list_tools()
                self._tools = [
                    MCPToolDef(
                        server_name=self.cfg.name,
                        name=t.name,
                        description=t.description or "",
                        input_schema=t.inputSchema if isinstance(t.inputSchema, dict) else {},
                    )
                    for t in result.tools
                ]
                self._session = session
                self.connected = True
                self.error = None
                if not ready.done():
                    ready.set_result(None)
                await self._stop.wait()
        except Exception as exc:  # noqa: BLE001
            if ready.done():
                logger.info("[MCP] %s closed with an error: %s", self.cfg.name, exc)
            else:
                ready.set_exception(exc)
        finally:
            self._session = None
            self.connected = False
            if not ready.done():
                ready.cancel()

    def _transport(self) -> Any:
        """Async context manager yielding the (read, write) streams of the server."""
        if self.cfg.transport == "stdio":
            from mcp.client.stdio import StdioServerParameters, stdio_client  # type: ignore[import-untyped]

            merged_env = child_env(self.cfg.env)
            # Ensure common package-manager paths (npx, uvx, etc.) are reachable
            # even when the server is launched without the full interactive-shell PATH.
            _extra = "/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin"
            cur_path = merged_env.get("PATH", "")
            if _extra not in cur_path:
                merged_env["PATH"] = f"{_extra}:{cur_path}"

            _eff_user_path = (
                os.path.expandvars(os.path.expanduser(self.cfg.user_path))
                if self.cfg.user_path else ""
            )
            params = StdioServerParameters(
                command=self.cfg.command,
                args=(
                    self.cfg.args + [_eff_user_path]
                    if _eff_user_path and self.cfg.user_path_mode == "readwrite"
                    else self.cfg.args
                ),
                env=merged_env,
            )
            return stdio_client(params)
        if self.cfg.transport == "sse":
            from mcp.client.sse import sse_client  # type: ignore[import-untyped]

            return sse_client(url=self.cfg.url)
        raise ValueError(f"Unknown transport: {self.cfg.transport!r}")

    async def disconnect(self) -> None:
        """Close the MCP session cleanly."""
        task, self._task = self._task, None
        if task is None:
            return
        self._stop.set()
        done, _ = await asyncio.wait({task}, timeout=5.0)
        if not done:  # still connecting, or the server does not close
            task.cancel()
            await asyncio.wait({task}, timeout=5.0)

    # ------------------------------------------------------------------
    # Tool invocation
    # ------------------------------------------------------------------

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> str:
        """Call a tool on this server and return the text content."""
        async with self._lock:
            if not self.connected or self._session is None:
                # Try once to reconnect
                await self.disconnect()
                await self.connect()
                if not self.connected:
                    return f"[MCP ERROR] Server '{self.cfg.name}' is not connected: {self.error}"

            try:
                result = await self._session.call_tool(tool_name, arguments)
            except Exception as exc:  # noqa: BLE001
                # Mark as disconnected so next call retries
                self.connected = False
                self.error = str(exc)
                return f"[MCP ERROR] Tool call failed on '{self.cfg.name}': {exc}"

        # Extract text from the result content list
        parts: list[str] = []
        for item in result.content:
            if hasattr(item, "text"):
                parts.append(item.text)
            elif isinstance(item, dict):
                parts.append(item.get("text", json.dumps(item)))
        return "\n".join(parts) if parts else "(empty result)"

    @property
    def tools(self) -> list[MCPToolDef]:
        return self._tools


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------

class MCPClientManager:
    """Manages a pool of MCP server connections."""

    def __init__(self, config_path: Path = _DEFAULT_CONFIG) -> None:
        self._config_path = config_path
        self._all_configs: dict[str, MCPServerConfig] = {}  # ALL servers (enabled + disabled)
        self._connections: dict[str, _ServerConnection] = {}  # only active connections
        self._running = False
        # Internal (native Python) tools: qualified_name → (openai_def, async handler)
        self._internal_tools: dict[
            str,
            tuple[dict[str, Any], Callable[[dict[str, Any]], Coroutine[Any, Any, str]]],
        ] = {}

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def startup(self) -> None:
        """Load config and connect to all enabled servers."""
        configs = self._load_config()
        self._all_configs = {cfg.name: cfg for cfg in configs}
        for cfg in configs:
            if not cfg.enabled:
                logger.info("[MCP] %s skipped (disabled)", cfg.name)
                continue
            conn = _ServerConnection(cfg)
            self._connections[cfg.name] = conn
            # Connect in background so a slow server doesn't block ECHO startup
            asyncio.create_task(conn.connect(), name=f"mcp-connect-{cfg.name}")
        self._running = True
        logger.info("[MCP] Manager started with %d server(s)", len(self._connections))

    async def shutdown(self) -> None:
        """Close all server connections."""
        tasks = [conn.disconnect() for conn in self._connections.values()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._connections.clear()
        self._all_configs.clear()
        self._running = False
        logger.info("[MCP] Manager shut down")

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------

    def _load_config(self) -> list[MCPServerConfig]:
        if not self._config_path.exists():
            logger.info("[MCP] Config not found at %s — no servers loaded", self._config_path)
            return []
        try:
            raw = json.loads(self._config_path.read_text())
        except Exception as exc:  # noqa: BLE001
            logger.error("[MCP] Failed to parse %s: %s", self._config_path, exc)
            return []

        configs: list[MCPServerConfig] = []
        for entry in raw.get("servers", []):
            try:
                user_path = entry.get("user_path", "")
                user_path_mode = entry.get("user_path_mode", "read")
                cfg = MCPServerConfig(
                    name=entry["name"],
                    transport=entry.get("transport", "stdio"),
                    command=entry.get("command", ""),
                    args=entry.get("args", []),
                    env=entry.get("env", {}),
                    url=entry.get("url", ""),
                    enabled=entry.get("enabled", True),
                    description=entry.get("description", ""),
                    user_path=user_path,
                    user_path_mode=user_path_mode,
                )
                configs.append(cfg)
                # Auto-generate a companion server when mode is "read".
                # NOTE: @modelcontextprotocol/server-filesystem (current version) does not
                # support a --read-only CLI flag; all args are treated as directory paths.
                # The companion gives isolated access to user_path (separate from /tmp);
                # true read-only enforcement is aspirational until a supported version is used.
                if user_path and user_path_mode == "read":
                    # Strip path-like args to get just the launcher flags + package name
                    pre_path = [
                        a for a in cfg.args
                        if not a.startswith("/") and not a.startswith("~")
                    ]
                    # Expand ~ and $HOME so the path works on any OS
                    expanded_user_path = os.path.expandvars(os.path.expanduser(user_path))
                    companion = MCPServerConfig(
                        name=f"{cfg.name}_user",
                        transport=cfg.transport,
                        command=cfg.command,
                        args=pre_path + [expanded_user_path],
                        env=dict(cfg.env),
                        enabled=cfg.enabled,
                        description=f"User path access to {expanded_user_path}",
                        is_derived=True,
                    )
                    configs.append(companion)
            except KeyError as exc:
                logger.warning("[MCP] Skipping invalid server entry (missing key %s): %s", exc, entry)
        return configs

    def save_config(self) -> None:
        """Persist the current server configs (_all_configs) to mcp.json."""
        servers: list[dict[str, Any]] = []
        for cfg in self._all_configs.values():
            if cfg.is_derived:
                continue  # companion servers are auto-generated, not persisted
            entry: dict[str, Any] = {
                "name": cfg.name,
                "transport": cfg.transport,
                "enabled": cfg.enabled,
                "description": cfg.description,
            }
            if cfg.transport == "stdio":
                entry["command"] = cfg.command
                entry["args"] = cfg.args
                if cfg.env:
                    entry["env"] = cfg.env
                if cfg.user_path:
                    entry["user_path"] = cfg.user_path
                    entry["user_path_mode"] = cfg.user_path_mode
            else:
                entry["url"] = cfg.url
            servers.append(entry)
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        self._config_path.write_text(json.dumps({"servers": servers}, indent=2))
        logger.info("[MCP] Config saved to %s", self._config_path)

    def reload_config(self) -> asyncio.Task:
        """Reload config from disk and reconnect servers asynchronously."""
        return asyncio.create_task(self._reload_async(), name="mcp-reload")

    async def _reload_async(self) -> None:
        await self.shutdown()
        await self.startup()

    # ------------------------------------------------------------------
    # Tool discovery
    # ------------------------------------------------------------------

    def list_tools(self) -> list[MCPToolDef]:
        """Return all tools: connected MCP server tools + registered internal tools."""
        result: list[MCPToolDef] = []
        for conn in self._connections.values():
            if conn.connected:
                result.extend(conn.tools)
        # Include internal (native Python) tools as MCPToolDef objects so they
        # appear in the synthesis system prompt and any other caller that uses
        # list_tools() for discovery.
        for qualified_name, (openai_def, _) in self._internal_tools.items():
            fn = openai_def.get("function", {})
            # Split "server__tool" → server_name="server", name="tool"
            parts = qualified_name.split("__", 1)
            server_name = parts[0] if len(parts) == 2 else "echo"
            tool_name = parts[1] if len(parts) == 2 else qualified_name
            result.append(MCPToolDef(
                server_name=server_name,
                name=tool_name,
                description=fn.get("description", ""),
                input_schema=fn.get("parameters", {}),
            ))
        return result

    def list_tools_openai(self) -> list[dict[str, Any]]:
        """Return tools in OpenAI function-call format (MCP + internal)."""
        # External MCP server tools
        result: list[dict[str, Any]] = [
            t.to_openai()
            for conn in self._connections.values()
            if conn.connected
            for t in conn.tools
        ]
        # Internal tools: use the original OpenAI defs exactly as registered
        result.extend(openai_def for openai_def, _ in self._internal_tools.values())
        return result

    def select_tools_openai(
        self,
        query: str,
        *,
        max_tools: int,
    ) -> list[dict[str, Any]]:
        """Return a relevance-ranked subset of the OpenAI tool schemas.

        Sending every connected tool on every request is the single largest
        contributor to prompt size: a rich MCP setup exceeds 100 schemas
        (~20k tokens), which on a local backend costs minutes of prompt
        processing and frequently trips the HTTP read timeout.

        Selection rules, in order:

        1. ECHO's own ``echo__*`` tools are always kept — they are few and they
           are the model's only handle on its own cognitive scheduling.
        2. Tools from :data:`_ALWAYS_RELEVANT_SERVERS` (web search, fetch,
           datetime) are kept — they are cheap and broadly useful.
        3. The remaining slots go to the tools whose name and description
           overlap the most with ``query``; ties are broken by schema size so
           that cheaper tools win.

        ``max_tools <= 0`` disables the cap and returns everything.
        """
        all_defs = self.list_tools_openai()
        if max_tools <= 0 or len(all_defs) <= max_tools:
            return all_defs

        keywords = {w for w in _WORD_RE.findall(query.lower()) if len(w) >= 4}

        always: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        for defn in all_defs:
            name = defn.get("function", {}).get("name", "")
            server = name.split("__", 1)[0] if "__" in name else "echo"
            if server == "echo" or server in _ALWAYS_RELEVANT_SERVERS:
                always.append(defn)
            else:
                candidates.append(defn)

        # Rule 1+2 alone may already exceed the budget — keep them anyway,
        # they are the functional floor below which the model loses capability.
        remaining = max_tools - len(always)
        if remaining <= 0:
            return always

        def _score(defn: dict[str, Any]) -> tuple[int, int]:
            fn = defn.get("function", {})
            text = f"{fn.get('name', '')} {fn.get('description', '')}".lower()
            words = set(_WORD_RE.findall(text))
            overlap = len(keywords & words)
            # Negative size → smaller schemas rank higher on ties.
            return (overlap, -len(json.dumps(fn, ensure_ascii=False)))

        candidates.sort(key=_score, reverse=True)
        return always + candidates[:remaining]

    # ------------------------------------------------------------------
    # Tool invocation
    # ------------------------------------------------------------------

    async def call_tool(self, qualified_name: str, arguments: dict[str, Any]) -> str:
        """Call a tool by its qualified name  ``<server>__<tool>`` or internal name."""
        # Internal tools take priority — dispatched directly to Python handlers
        internal = self._internal_tools.get(qualified_name)
        if internal is not None:
            _, handler = internal
            try:
                return await handler(dict(arguments))
            except Exception as exc:  # noqa: BLE001
                return f"[Internal tool error] {qualified_name}: {exc}"

        # Split on the first __ to support tools whose names contain __
        parts = qualified_name.split("__", 1)
        if len(parts) != 2:
            return f"[MCP ERROR] Invalid tool name (expected '<server>__<tool>'): {qualified_name!r}"

        server_name, tool_name = parts
        conn = self._connections.get(server_name)
        if conn is None:
            return f"[MCP ERROR] Unknown server: {server_name!r}"

        return await conn.call_tool(tool_name, arguments)

    # ------------------------------------------------------------------
    # Internal tool registry
    # ------------------------------------------------------------------

    def register_internal_tool(
        self,
        qualified_name: str,
        openai_def: dict[str, Any],
        handler: Callable[[dict[str, Any]], Coroutine[Any, Any, str]],
    ) -> None:
        """Register a native Python async function as an LLM-callable tool.

        Parameters
        ----------
        qualified_name:
            Unique tool name as it appears in the LLM's tool list, e.g.
            ``echo__cron_list_tasks``.
        openai_def:
            Full OpenAI function-call tool definition dict
            (``{"type": "function", "function": {...}}``).
        handler:
            Async callable ``(arguments: dict) -> str`` that executes the tool
            and returns a JSON string result.
        """
        self._internal_tools[qualified_name] = (openai_def, handler)
        logger.debug("[MCP] Registered internal tool: %s", qualified_name)

    def unregister_internal_tool(self, qualified_name: str) -> None:
        if self._internal_tools.pop(qualified_name, None) is not None:
            logger.debug("[MCP] Unregistered internal tool: %s", qualified_name)

    def internal_tool_names(self) -> list[str]:
        return list(self._internal_tools)

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    def get_status(self) -> list[ServerStatus]:
        """Return status for ALL configured servers (enabled and disabled)."""
        statuses: list[ServerStatus] = []
        for name, cfg in self._all_configs.items():
            conn = self._connections.get(name)
            statuses.append(
                ServerStatus(
                    name=name,
                    transport=cfg.transport,
                    enabled=cfg.enabled,
                    connected=conn.connected if conn else False,
                    error=conn.error if conn else None,
                    tool_count=len(conn.tools) if conn else 0,
                    description=cfg.description,
                    user_path=cfg.user_path,
                    user_path_mode=cfg.user_path_mode,
                    is_derived=cfg.is_derived,
                )
            )
        return statuses

    # ------------------------------------------------------------------
    # Dynamic server management (runtime add/remove)
    # ------------------------------------------------------------------

    async def add_server(self, cfg: MCPServerConfig, persist: bool = True) -> ServerStatus:
        """Add (or replace) a server, connect if enabled, and optionally save to mcp.json."""
        existing = self._connections.pop(cfg.name, None)
        if existing:
            await existing.disconnect()
        self._all_configs[cfg.name] = cfg
        if persist:
            self.save_config()
        conn: _ServerConnection | None = None
        if cfg.enabled:
            conn = _ServerConnection(cfg)
            self._connections[cfg.name] = conn
            await conn.connect()
        return ServerStatus(
            name=cfg.name,
            transport=cfg.transport,
            enabled=cfg.enabled,
            connected=conn.connected if conn else False,
            error=conn.error if conn else None,
            tool_count=len(conn.tools) if conn else 0,
            description=cfg.description,
            user_path=cfg.user_path,
            user_path_mode=cfg.user_path_mode,
            is_derived=cfg.is_derived,
        )

    async def remove_server(self, name: str, persist: bool = True) -> bool:
        """Disconnect and fully remove a server; optionally persist to mcp.json."""
        conn = self._connections.pop(name, None)
        if conn:
            await conn.disconnect()
        removed = self._all_configs.pop(name, None) is not None
        if (removed or conn is not None) and persist:
            self.save_config()
        return removed or conn is not None

    async def set_enabled(self, name: str, enabled: bool) -> ServerStatus | None:
        """Toggle enabled state, persist to mcp.json, and connect/disconnect as needed."""
        cfg = self._all_configs.get(name)
        if cfg is None:
            return None
        cfg.enabled = enabled
        # Propagate to companion server if one exists
        companion_name = f"{name}_user"
        companion_cfg = self._all_configs.get(companion_name)
        if companion_cfg and companion_cfg.is_derived:
            companion_cfg.enabled = enabled
        self.save_config()
        for target_name, target_cfg in [(name, cfg), (companion_name, companion_cfg)]:
            if target_cfg is None:
                continue
            if enabled and target_name not in self._connections:
                conn = _ServerConnection(target_cfg)
                self._connections[target_name] = conn
                await conn.connect()
            elif not enabled and target_name in self._connections:
                conn = self._connections.pop(target_name)
                await conn.disconnect()
        active = self._connections.get(name)
        return ServerStatus(
            name=name,
            transport=cfg.transport,
            enabled=cfg.enabled,
            connected=active.connected if active else False,
            error=active.error if active else None,
            tool_count=len(active.tools) if active else 0,
            description=cfg.description,
            user_path=cfg.user_path,
            user_path_mode=cfg.user_path_mode,
            is_derived=cfg.is_derived,
        )

    async def update_user_path(
        self,
        name: str,
        user_path: str,
        user_path_mode: str = "read",
    ) -> ServerStatus | None:
        """Update the user_path / user_path_mode for a server, regenerate its companion, reconnect."""
        cfg = self._all_configs.get(name)
        if cfg is None or cfg.is_derived:
            return None

        # 1. Remove old companion server if present
        companion_name = f"{name}_user"
        old_companion_conn = self._connections.pop(companion_name, None)
        if old_companion_conn:
            await old_companion_conn.disconnect()
        self._all_configs.pop(companion_name, None)

        # 2. Update parent config
        cfg.user_path = user_path
        cfg.user_path_mode = user_path_mode

        # 3. Reconnect parent (effective args may have changed for readwrite mode)
        old_conn = self._connections.pop(name, None)
        if old_conn:
            await old_conn.disconnect()
        conn: _ServerConnection | None = None
        if cfg.enabled:
            conn = _ServerConnection(cfg)
            self._connections[name] = conn
            await conn.connect()

        # 4. Regenerate companion for read mode
        if user_path and user_path_mode == "read":
            pre_path = [
                a for a in cfg.args
                if not a.startswith("/") and not a.startswith("~")
            ]
            companion = MCPServerConfig(
                name=companion_name,
                transport=cfg.transport,
                command=cfg.command,
                args=pre_path + [user_path],
                env=dict(cfg.env),
                enabled=cfg.enabled,
                description=f"User path access to {user_path}",
                is_derived=True,
            )
            self._all_configs[companion_name] = companion
            if companion.enabled:
                companion_conn = _ServerConnection(companion)
                self._connections[companion_name] = companion_conn
                await companion_conn.connect()

        # 5. Persist (skips derived)
        self.save_config()

        active = self._connections.get(name)
        return ServerStatus(
            name=name,
            transport=cfg.transport,
            enabled=cfg.enabled,
            connected=active.connected if active else False,
            error=active.error if active else None,
            tool_count=len(active.tools) if active else 0,
            description=cfg.description,
            user_path=cfg.user_path,
            user_path_mode=cfg.user_path_mode,
            is_derived=cfg.is_derived,
        )
