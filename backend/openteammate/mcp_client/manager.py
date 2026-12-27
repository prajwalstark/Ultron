"""Connections to MCP servers.

Each server gets one long-lived session, owned by a task that both opens and closes it (the SDK
requires that) and closed when idle. Whatever a server says about itself, including whether its
tools are safe, is untrusted: people set the risk of each tool, and a tool whose definition changes
later is blocked until someone reviews it again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

import httpx2
from mcp import Client, StdioServerParameters, stdio_client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation, Tool
from sqlalchemy import select

from .. import __version__
from ..db import Database
from ..models import McpServer, McpTool, Risk, User, utcnow
from ..security.net import BlockedAddressError, checked_address
from ..security.vault import Vault
from ..tools.base import ToolContext, ToolError, ToolOutput, ToolSpec
from ..tools.toolbox import safe_name

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT = 60
CALL_TIMEOUT = 300
IDLE_SECONDS = 900
LOG_LIMIT = 2_000_000
MAX_TOOLS = 500


class McpError(Exception):
    """An MCP server could not be reached or refused. Safe to show."""


@dataclass
class _Session:
    fingerprint: str
    ready: asyncio.Future[Client]
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    last_used: float = field(default_factory=time.monotonic)
    active: int = 0


def _open_log(path: Path) -> TextIO:
    """Start an empty log. Append mode, so that it can be emptied while a server writes to it."""
    path.write_text("")
    return path.open("a")


def _limit_log(path: Path) -> None:
    if path.exists() and path.stat().st_size > LOG_LIMIT:
        path.write_text("(Older output was removed.)\n")


def _flatten(exc: BaseException) -> BaseException:
    """The SDK wraps failures in exception groups; dig out the first real cause."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


class _PinnedTransport(httpx2.AsyncBaseTransport):
    """Connects only to the public address that was checked, so DNS cannot change in between."""

    def __init__(self) -> None:
        self._direct = httpx2.AsyncHTTPTransport()
        self._proxied = httpx2.AsyncClient(follow_redirects=False)

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        url = request.url
        port = url.port or (443 if url.scheme == "https" else 80)
        address = await checked_address(url.scheme, url.host, port)
        if address is None:
            return await self._proxied.send(request, stream=True)
        request.extensions = {**request.extensions, "sni_hostname": url.host}
        request.url = url.copy_with(host=address)  # the Host header is already set
        return await self._direct.handle_async_request(request)

    async def aclose(self) -> None:
        await self._direct.aclose()
        await self._proxied.aclose()


def _http_factory(*, private: bool) -> Callable[..., httpx2.AsyncClient]:
    def make(
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
    ) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(
            headers=headers,
            timeout=timeout or httpx2.Timeout(30, read=CALL_TIMEOUT),
            auth=auth,
            # Credentials travel in headers, so a redirect must not carry them somewhere else.
            follow_redirects=False,
            transport=None if private else _PinnedTransport(),
        )

    return make


class McpManager:
    def __init__(self, db: Database, vault: Vault, log_dir: Path | None = None) -> None:
        self._db = db
        self._vault = vault
        self._log_dir = log_dir
        self._sessions: dict[str, _Session] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def close(self) -> None:
        for server_id in list(self._sessions):
            await self.disconnect(server_id)

    async def disconnect(self, server_id: str) -> None:
        session = self._sessions.pop(server_id, None)
        if session and session.task:
            session.stop.set()
            _, pending = await asyncio.wait({session.task}, timeout=10)
            for task in pending:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def _log_path(self, server_id: str) -> Path | None:
        if self._log_dir is None:
            return None
        self._log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self._log_dir / f"{server_id}.log"

    def stderr_tail(self, server_id: str, size: int = 4000) -> str:
        """The end of what a local server printed, for troubleshooting."""
        path = self._log_path(server_id)
        if path is None or not path.exists():
            return ""
        with path.open("rb") as handle:
            handle.seek(max(path.stat().st_size - size, 0))
            return handle.read().decode(errors="replace")

    def remove_log(self, server_id: str) -> None:
        if path := self._log_path(server_id):
            path.unlink(missing_ok=True)

    async def _open(self, server: McpServer, stack: AsyncExitStack) -> Client:
        secret: dict[str, str] = {}
        if server.secret:
            secret = self._vault.decrypt(server.secret, f"mcp:{server.id}")
        transport: Any
        admin = await self._owner_is_admin(server)
        if server.transport == "stdio" and not admin:
            raise McpError("Only an administrator can run local MCP servers.")
        if server.transport == "stdio":
            # The SDK passes on only a few harmless variables such as PATH, plus the ones given here.
            parameters = StdioServerParameters(
                command=server.command, args=server.args, env=secret or None
            )
            path = self._log_path(server.id)
            if path is not None:
                log = stack.enter_context(_open_log(path))
                transport = stdio_client(parameters, errlog=log)
            else:
                transport = stdio_client(parameters)
        else:
            factory = _http_factory(private=admin)
            if server.transport == "sse":
                transport = sse_client(server.url, headers=secret, httpx_client_factory=factory)
            else:
                http = await stack.enter_async_context(factory(headers=secret))
                transport = streamable_http_client(server.url, http_client=http)
        client = Client(
            transport,
            read_timeout_seconds=CALL_TIMEOUT,
            client_info=Implementation(name="OpenTeammate", version=__version__),
        )
        return await stack.enter_async_context(client)

    async def _owner_is_admin(self, server: McpServer) -> bool:
        """Only administrators may run programs on this machine or reach its private network."""
        async with self._db.read() as session:
            owner = await session.get(User, server.user_id)
        return owner is not None and owner.role == "admin"

    async def _own_session(self, server: McpServer, session: _Session) -> None:
        try:
            async with AsyncExitStack() as stack:
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    client = await self._open(server, stack)
                session.ready.set_result(client)
                while not session.stop.is_set():
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(session.stop.wait(), 30)
                    if log := self._log_path(server.id):
                        _limit_log(log)
                    if not session.active and time.monotonic() - session.last_used > IDLE_SECONDS:
                        break
        except asyncio.CancelledError:
            if not session.ready.done():
                session.ready.set_exception(McpError("The connection was closed"))
            raise
        except BaseException as exc:
            cause = _flatten(exc)
            if session.ready.done():
                logger.info(
                    "mcp session ended", extra={"server": server.name, "error": repr(cause)}
                )
            else:
                session.ready.set_exception(McpError(self._explain(server, cause)))
        finally:
            if self._sessions.get(server.id) is session:
                del self._sessions[server.id]

    def _explain(self, server: McpServer, cause: BaseException) -> str:
        if isinstance(cause, McpError):
            return str(cause)
        if isinstance(cause, FileNotFoundError):
            return f"The command '{server.command}' was not found on the server that runs OpenTeammate."
        if isinstance(cause, TimeoutError):
            text = f"No answer within {CONNECT_TIMEOUT} seconds."
        elif isinstance(cause, BlockedAddressError):
            text = str(cause)
        else:
            text = f"Could not connect: {str(cause)[:300] or type(cause).__name__}."
        tail = self.stderr_tail(server.id, 600).strip() if server.transport == "stdio" else ""
        return f"{text} The server printed: {tail}" if tail else text

    async def _client(self, server: McpServer) -> tuple[Client, _Session]:
        fingerprint = "|".join(
            [server.transport, server.command, *server.args, server.url, server.secret or ""]
        )
        lock = self._locks.setdefault(server.id, asyncio.Lock())
        async with lock:
            session = self._sessions.get(server.id)
            if session and session.fingerprint != fingerprint:
                await self.disconnect(server.id)
                session = None
            if session is None:
                session = _Session(fingerprint, asyncio.get_running_loop().create_future())
                self._sessions[server.id] = session
                session.task = asyncio.create_task(
                    self._own_session(server, session), name=f"mcp-{server.name}"
                )
        client = await asyncio.shield(session.ready)
        return client, session

    async def call(
        self, server: McpServer, tool: str, arguments: dict[str, Any]
    ) -> tuple[str, bool]:
        """Run a tool. Returns its text and whether the server reported an error."""
        client, session = await self._client(server)
        session.active += 1
        try:
            result = await client.call_tool(tool, arguments, read_timeout_seconds=CALL_TIMEOUT)
        except Exception as exc:
            await self.disconnect(server.id)  # the next call starts with a fresh session
            raise McpError(f"{server.name} failed: {str(_flatten(exc))[:300]}") from exc
        finally:
            session.active -= 1
            session.last_used = time.monotonic()
        parts = []
        for block in result.content:
            if text := getattr(block, "text", None):
                parts.append(str(text))
            elif resource := getattr(block, "resource", None):
                parts.append(
                    str(
                        getattr(resource, "text", "")
                        or f"[resource {getattr(resource, 'uri', '')}]"
                    )
                )
            else:
                parts.append(f"[{getattr(block, 'type', 'unknown')} content is not supported]")
        if not parts and result.structured_content is not None:
            parts.append(str(result.structured_content))
        return "\n".join(parts) or "Done.", bool(result.is_error)

    async def refresh(self, server_id: str) -> None:
        """Connect, read the tool list and store it. Records the outcome on the server row."""
        async with self._db.read() as session:
            server = await session.get_one(McpServer, server_id)
        try:
            client, handle = await self._client(server)
            handle.active += 1
            try:
                tools: dict[str, Tool] = {}
                cursor = None
                for _ in range(50):  # a server could go on forever
                    page = await client.list_tools(cursor=cursor, cache_mode="refresh")
                    # Longer names do not fit, and a shortened one could not be called.
                    tools |= {t.name: t for t in page.tools if len(t.name) <= 160}
                    cursor = page.next_cursor
                    if not cursor or len(tools) > MAX_TOOLS:
                        break
            finally:
                handle.active -= 1
                handle.last_used = time.monotonic()
            info = client.server_info
        except Exception as exc:
            message = (
                str(exc)
                if isinstance(exc, McpError)
                else f"Could not read the tools: {str(_flatten(exc))[:300]}"
            )
            await self.disconnect(server_id)
            async with self._db.write() as session:
                row = await session.get_one(McpServer, server_id)
                row.status, row.last_error = "error", message
            raise McpError(message) from exc

        async with self._db.write() as session:
            row = await session.get_one(McpServer, server_id)
            row.status, row.last_error, row.last_connected_at = "connected", "", utcnow()
            row.server_info = {"name": info.name, "version": info.version} if info else {}
            known = {
                t.name: t
                for t in await session.scalars(
                    select(McpTool).where(McpTool.server_id == server_id)
                )
            }
            for tool in list(tools.values())[:MAX_TOOLS]:
                description = (tool.description or tool.title or "")[:4000]
                hints = tool.annotations.model_dump(exclude_none=True) if tool.annotations else {}
                stored = known.pop(tool.name, None)
                if stored is None:
                    session.add(
                        McpTool(
                            server_id=server_id,
                            name=tool.name,
                            description=description,
                            input_schema=tool.input_schema,
                            annotations=hints,
                        )
                    )
                    continue
                if (stored.description, stored.input_schema) != (description, tool.input_schema):
                    stored.description, stored.input_schema = description, tool.input_schema
                    stored.changed = True
                stored.annotations = hints
                stored.missing = False
            for gone in known.values():
                gone.missing = True


def mcp_spec(server: McpServer, row: McpTool) -> ToolSpec:
    async def handler(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        try:
            text, failed = await ctx.services.mcp.call(server, row.name, args)
        except McpError as exc:
            raise ToolError(str(exc)) from exc
        return ToolOutput(text, is_error=failed)

    schema = (
        row.input_schema
        if row.input_schema.get("type") == "object"
        else {"type": "object", "properties": {}}
    )
    return ToolSpec(
        name=safe_name("mcp", server.name, row.name),
        label=row.name,
        description=f"{row.description[:1000]} (from the MCP server {server.name})".strip(),
        parameters=schema,
        risk=Risk(row.risk),
        handler=handler,
        source="mcp",
        source_id=server.id,
        untrusted=True,
        repeatable=row.risk == Risk.READ,
    )
