"""MCP servers: adding, testing, reviewing their tools and reading their logs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import select

from ..mcp_client.manager import McpError
from ..models import McpServer, McpTool, User, new_id
from ..security.net import BlockedAddressError, resolve_public
from ..services import Services
from .deps import ApiError, CurrentUser, Svc, not_found, owned
from .integrations import CallOut, check_headers, drop_grants, recent_calls
from .schemas import In, Name, Ok, Out, RiskName

router = APIRouter(prefix="/api/mcp", tags=["MCP"])


class ServerIn(In):
    name: Name
    transport: Literal["stdio", "http", "sse"]
    command: str = Field(default="", max_length=500)
    args: list[str] = Field(default_factory=list, max_length=50)
    url: str = Field(default="", max_length=2000)
    #: Environment variables for a local server, headers for a remote one. ``null`` keeps a value.
    secrets: dict[str, str | None] = Field(default_factory=dict, max_length=40)
    enabled: bool = True


class McpToolOut(Out):
    id: str
    name: str
    description: str
    input_schema: dict[str, Any]
    annotations: dict[str, Any]
    risk: RiskName
    changed: bool
    missing: bool


class ServerOut(Out):
    id: str
    name: str
    transport: Literal["stdio", "http", "sse"]
    command: str
    args: list[str]
    url: str
    secret_names: list[str]
    enabled: bool
    status: str
    last_error: str
    server_info: dict[str, Any]
    last_connected_at: datetime | None
    created_at: datetime
    tools: list[McpToolOut] = []


class ToolPatch(In):
    risk: RiskName | None = None
    #: True accepts the tool's current definition after it changed.
    reviewed: bool | None = None


class LogOut(Out):
    #: What a local server printed to its error output.
    stderr: str
    calls: list[CallOut]


async def _present(services: Services, row: McpServer) -> ServerOut:
    async with services.db.read() as session:
        tools = await session.scalars(
            select(McpTool).where(McpTool.server_id == row.id).order_by(McpTool.name)
        )
        item = ServerOut.model_validate(
            {**{k: getattr(row, k) for k in ServerOut.model_fields if k != "tools"}}
        )
        item.tools = [McpToolOut.model_validate(t) for t in tools]
    return item


async def _apply(services: Services, user: User, row: McpServer, body: ServerIn) -> None:
    if body.transport == "stdio":
        if user.role != "admin":
            raise ApiError(
                403, "Only an administrator can add local servers, because they run on this machine"
            )
        if not body.command.strip():
            raise ApiError(
                422, "Enter the command that starts the server", errors={"command": "Required"}
            )
        if bad := [k for k in body.secrets if not k.replace("_", "a").isalnum()]:
            raise ApiError(422, f"{bad[0][:60]} is not a valid variable name")
    else:
        parts = urlsplit(body.url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
            raise ApiError(
                422, "Enter a full address starting with https://", errors={"url": "Not valid"}
            )
        if user.role != "admin":
            try:
                await resolve_public(parts.hostname, parts.port or 443)
            except BlockedAddressError as exc:
                raise ApiError(422, str(exc), errors={"url": str(exc)}) from exc
        check_headers(body.secrets)
    stored: dict[str, str] = (
        services.vault.decrypt(row.secret, f"mcp:{row.id}") if row.secret else {}
    )
    if (row.transport, row.url, row.command) != (
        body.transport,
        body.url,
        body.command,
    ) and row.name:
        # A stored key must not follow the server to a new address or program unnoticed.
        kept = [k for k, v in body.secrets.items() if v is None]
        if kept:
            raise ApiError(
                422, f"Enter {', '.join(kept)} again, because the address or command changed"
            )
    values = {k: stored.get(k, "") if v is None else v for k, v in body.secrets.items()}
    row.name, row.transport, row.enabled = body.name, body.transport, body.enabled
    remote = body.transport != "stdio"
    row.command, row.args = ("", []) if remote else (body.command.strip(), body.args)
    row.url = body.url if remote else ""
    row.secret_names = sorted(values)
    row.secret = services.vault.encrypt(values, f"mcp:{row.id}") if values else None


async def _refresh(services: Services, server_id: str) -> None:
    try:
        await services.mcp.refresh(server_id)
    except McpError:
        pass  # recorded on the row, which the caller returns


@router.get("/servers")
async def list_servers(user: CurrentUser, services: Svc) -> list[ServerOut]:
    async with services.db.read() as session:
        rows = list(
            await session.scalars(
                select(McpServer).where(McpServer.user_id == user.id).order_by(McpServer.name)
            )
        )
    return [await _present(services, row) for row in rows]


@router.post("/servers", status_code=201)
async def add_server(body: ServerIn, user: CurrentUser, services: Svc) -> ServerOut:
    """Add a server and read its tool list. It is saved even if it cannot be reached yet."""
    row = McpServer(id=new_id(), user_id=user.id, name="")
    await _apply(services, user, row, body)
    async with services.tx() as tx:
        await _check_name(tx.session, user, body.name)
        tx.session.add(row)
        await tx.session.flush()
        tx.record(
            user.id, "mcp.added", f"Added the MCP server {row.name}", actor="user", server_id=row.id
        )
    if row.enabled:
        await _refresh(services, row.id)
    return await get_server(row.id, user, services)


async def _check_name(session: Any, user: User, name: str, own_id: str = "") -> None:
    if await session.scalar(
        select(McpServer.id).where(
            McpServer.user_id == user.id, McpServer.name == name, McpServer.id != own_id
        )
    ):
        raise ApiError(409, "You already have a server with this name", errors={"name": "Taken"})


@router.get("/servers/{server_id}")
async def get_server(server_id: str, user: CurrentUser, services: Svc) -> ServerOut:
    async with services.db.read() as session:
        row = await owned(session, McpServer, server_id, user, "This server")
    return await _present(services, row)


@router.put("/servers/{server_id}")
async def update_server(
    server_id: str, body: ServerIn, user: CurrentUser, services: Svc
) -> ServerOut:
    async with services.tx() as tx:
        row = await owned(tx.session, McpServer, server_id, user, "This server")
        await _check_name(tx.session, user, body.name, row.id)
        await _apply(services, user, row, body)
        tx.record(
            user.id,
            "mcp.changed",
            f"Changed the MCP server {row.name}",
            actor="user",
            server_id=row.id,
        )
    await services.mcp.disconnect(server_id)
    if row.enabled:
        await _refresh(services, server_id)
    return await get_server(server_id, user, services)


@router.delete("/servers/{server_id}")
async def delete_server(server_id: str, user: CurrentUser, services: Svc) -> Ok:
    async with services.tx() as tx:
        row = await owned(tx.session, McpServer, server_id, user, "This server")
        await drop_grants(tx, user, "mcp", row.id)
        await tx.session.delete(row)
        tx.record(user.id, "mcp.deleted", f"Deleted the MCP server {row.name}", actor="user")
    await services.mcp.disconnect(server_id)
    services.mcp.remove_log(server_id)
    return Ok()


@router.post("/servers/{server_id}/test")
async def test_server(server_id: str, user: CurrentUser, services: Svc) -> ServerOut:
    """Connect again and read the current tool list."""
    async with services.db.read() as session:
        await owned(session, McpServer, server_id, user, "This server")
    await services.mcp.disconnect(server_id)
    await _refresh(services, server_id)
    return await get_server(server_id, user, services)


@router.patch("/servers/{server_id}/tools/{tool_id}")
async def update_tool(
    server_id: str, tool_id: str, body: ToolPatch, user: CurrentUser, services: Svc
) -> McpToolOut:
    """Say what a tool can do, which decides whether teammates need approval for it."""
    async with services.tx() as tx:
        server = await owned(tx.session, McpServer, server_id, user, "This server")
        tool = await tx.session.get(McpTool, tool_id)
        if tool is None or tool.server_id != server.id:
            raise not_found("This tool")
        if body.risk in ("internal", "workspace"):
            raise ApiError(422, "Choose read, write, send or destructive")
        if body.risk and body.risk != tool.risk:
            tx.record(
                user.id,
                "mcp.tool_risk",
                f"Set {server.name} {tool.name} from {tool.risk} to {body.risk}",
                actor="user",
                server_id=server.id,
            )
            tool.risk = body.risk
        if body.reviewed:
            tool.changed = False
    return McpToolOut.model_validate(tool)


@router.get("/servers/{server_id}/logs")
async def server_logs(server_id: str, user: CurrentUser, services: Svc) -> LogOut:
    async with services.db.read() as session:
        await owned(session, McpServer, server_id, user, "This server")
    return LogOut(
        stderr=services.mcp.stderr_tail(server_id),
        calls=await recent_calls(services, user, "mcp", server_id),
    )
