"""Teammates, their templates, tool permissions and memory."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Response
from pydantic import Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..integrations.registry import PROVIDERS
from ..integrations.rest import rest_spec
from ..llm.registry import usable_providers
from ..mcp_client.manager import mcp_spec
from ..memory import MAX_FILE, MemoryChanged, version_of
from ..models import (
    ACTIVE,
    Agent,
    Connection,
    McpServer,
    McpTool,
    ModelProvider,
    Project,
    RestTool,
    Task,
    TaskStatus,
    ToolGrant,
    User,
    utcnow,
)
from ..runtime.tasks import cancel
from ..services import Tx
from ..templates import BY_KEY, TEMPLATES, Color, Pattern, Template
from ..tools.base import BUILTIN, ToolSpec
from ..tools.toolbox import TOOLSETS
from .deps import ApiError, CurrentUser, Svc, not_found, owned
from .schemas import In, Level, Name, Ok, Out, RiskName

router = APIRouter(prefix="/api", tags=["Teammates"])

Toolset = Literal["files", "shell", "git", "web", "tasks"]


class Avatar(In):
    """A small signal flag: a pattern in one color."""

    color: Color = "indigo"
    symbol: Pattern = "halves"


class GrantIn(In):
    source: Literal["integration", "mcp", "rest", "builtin"]
    source_id: str = Field(default="", max_length=40)
    tool: str = Field(min_length=1, max_length=160)
    pre_authorized: bool = False


class AgentIn(In):
    name: Name
    role: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)
    instructions: str = Field(default="", max_length=20_000)
    soul: str = Field(default="", max_length=8000)
    avatar: Avatar = Avatar()
    template: str = Field(default="custom", max_length=60)
    provider_id: str | None = None
    model: str = Field(default="", max_length=200)
    temperature: float = Field(default=0.3, ge=0, le=2)
    context_tokens: int = Field(default=8192, ge=4096, le=1_000_000)
    thinking: bool = False
    permission_level: Level = "assisted"
    toolsets: list[Toolset] = Field(default_factory=list, max_length=10)
    can_delegate: bool = False
    max_steps: int = Field(default=40, ge=1, le=500)
    max_minutes: int = Field(default=60, ge=1, le=1440)
    max_parallel: int = Field(default=2, ge=1, le=10)


class AgentPatch(In):
    name: Name | None = None
    role: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    instructions: str | None = Field(default=None, max_length=20_000)
    avatar: Avatar | None = None
    provider_id: str | None = None
    model: str | None = Field(default=None, max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    context_tokens: int | None = Field(default=None, ge=4096, le=1_000_000)
    thinking: bool | None = None
    permission_level: Level | None = None
    toolsets: list[Toolset] | None = None
    can_delegate: bool | None = None
    max_steps: int | None = Field(default=None, ge=1, le=500)
    max_minutes: int | None = Field(default=None, ge=1, le=1440)
    max_parallel: int | None = Field(default=None, ge=1, le=10)
    paused: bool | None = None
    archived: bool | None = None


class AgentOut(Out):
    id: str
    name: str
    handle: str
    role: str
    description: str
    instructions: str
    avatar: Avatar
    template: str
    provider_id: str | None
    model: str
    temperature: float
    context_tokens: int
    thinking: bool
    permission_level: Level
    toolsets: list[str]
    can_delegate: bool
    max_steps: int
    max_minutes: int
    max_parallel: int
    paused: bool
    archived_at: datetime | None
    created_at: datetime
    #: "waiting" means waiting for you.
    status: Literal["paused", "working", "waiting", "idle"] = "idle"
    current_task: str = ""
    completed_tasks: int = 0
    failed_tasks: int = 0


class GrantOut(Out):
    source: str
    source_id: str
    tool: str
    pre_authorized: bool


class ToolOut(Out):
    #: The name used in grants.
    tool: str
    description: str
    risk: RiskName
    #: Set when the tool cannot be used at the moment, with the reason.
    unavailable: str = ""


class ToolSource(Out):
    source: str
    source_id: str
    name: str
    #: Integration key, used for the icon.
    kind: str
    account: str = ""
    connected: bool = True
    tools: list[ToolOut]


class ToolsetOut(Out):
    key: str
    name: str
    description: str
    tools: list[ToolOut]


class ToolCatalog(Out):
    toolsets: list[ToolsetOut]
    sources: list[ToolSource]


class MemoryFile(Out):
    file: str
    owner_id: str
    owner_name: str
    content: str
    size: int
    max_size: int = MAX_FILE
    version: str


class MemoryIn(In):
    content: str = Field(max_length=MAX_FILE)
    version: str | None = Field(
        default=None,
        max_length=64,
        description="The version these changes are based on. Refused with 409 if it is outdated.",
    )


# --- Teammates --------------------------------------------------------------------------------


async def _handle(session: AsyncSession, user_id: str, name: str, own_id: str = "") -> str:
    """A unique @mention name, e.g. "Ada Lovelace" -> "ada-lovelace"."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60] or "teammate"
    if base in ("all", "everyone"):
        base = f"{base}-1"
    taken = set(
        await session.scalars(
            select(Agent.handle).where(Agent.user_id == user_id, Agent.id != own_id)
        )
    )
    handle, number = base, 2
    while handle in taken:
        handle = f"{base}-{number}"
        number += 1
    return handle


async def _check_provider(session: AsyncSession, user: User, provider_id: str | None) -> None:
    if provider_id and not await session.scalar(
        usable_providers(user.id).where(ModelProvider.id == provider_id)
    ):
        raise not_found("This model provider")


async def present_agents(session: AsyncSession, user: User, agents: list[Agent]) -> list[AgentOut]:
    """Add live status and counts."""
    ids = [a.id for a in agents]
    counts: dict[tuple[str | None, str], int] = {}
    for agent_id, status, count in await session.execute(
        select(Task.agent_id, Task.status, func.count())
        .where(Task.user_id == user.id, Task.agent_id.in_(ids), Task.kind != "chat")
        .group_by(Task.agent_id, Task.status)
    ):
        counts[(agent_id, status)] = count
    current: dict[str, Task] = {}
    for task in await session.scalars(
        select(Task)
        .where(Task.agent_id.in_(ids), Task.status.in_((*ACTIVE, TaskStatus.NEEDS_ATTENTION)))
        .order_by(Task.last_activity_at)
    ):
        previous = current.get(task.agent_id or "")
        if previous is None or previous.status != TaskStatus.RUNNING:
            current[task.agent_id or ""] = task
    result = []
    for agent in agents:
        item = AgentOut.model_validate(agent)
        now = current.get(agent.id)
        if agent.paused:
            item.status = "paused"
        elif now and now.status in (TaskStatus.WAITING_APPROVAL, TaskStatus.NEEDS_ATTENTION):
            item.status = "waiting"
        elif now:
            item.status = "working"
        item.current_task = now.title if now else ""
        item.completed_tasks = counts.get((agent.id, TaskStatus.COMPLETED), 0)
        item.failed_tasks = counts.get((agent.id, TaskStatus.FAILED), 0)
        result.append(item)
    return result


@router.get("/templates")
async def list_templates(_: CurrentUser) -> list[Template]:
    return TEMPLATES


@router.get("/agents")
async def list_agents(user: CurrentUser, services: Svc, archived: bool = False) -> list[AgentOut]:
    async with services.db.read() as session:
        query = select(Agent).where(Agent.user_id == user.id).order_by(Agent.created_at)
        if not archived:
            query = query.where(Agent.archived_at.is_(None))
        return await present_agents(session, user, list(await session.scalars(query)))


@router.post("/agents", status_code=201)
async def create_agent(body: AgentIn, user: CurrentUser, services: Svc) -> AgentOut:
    if body.template != "custom" and body.template not in BY_KEY:
        raise not_found("This template")
    async with services.tx() as tx:
        await _check_provider(tx.session, user, body.provider_id)
        agent = Agent(
            user_id=user.id,
            handle=await _handle(tx.session, user.id, body.name),
            **body.model_dump(exclude={"soul"}),
        )
        tx.session.add(agent)
        await tx.session.flush()
        if body.soul.strip():
            services.memory.write("SOUL.md", agent.id, body.soul)
        tx.record(user.id, "agent.created", f"Added {agent.name}", actor="user", agent_id=agent.id)
    async with services.db.read() as session:
        return (await present_agents(session, user, [agent]))[0]


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str, user: CurrentUser, services: Svc) -> AgentOut:
    async with services.db.read() as session:
        agent = await owned(session, Agent, agent_id, user, "This teammate")
        return (await present_agents(session, user, [agent]))[0]


@router.patch("/agents/{agent_id}")
async def update_agent(
    agent_id: str, body: AgentPatch, user: CurrentUser, services: Svc
) -> AgentOut:
    changes = body.model_dump(exclude_unset=True)
    archived = changes.pop("archived", None)
    nullable = {"provider_id"}
    changes = {k: v for k, v in changes.items() if v is not None or k in nullable}
    async with services.tx() as tx:
        agent = await owned(tx.session, Agent, agent_id, user, "This teammate")
        await _check_provider(tx.session, user, changes.get("provider_id"))
        if changes.get("name", agent.name) != agent.name:
            agent.handle = await _handle(tx.session, user.id, changes["name"], agent.id)
        before = agent.permission_level
        for key, value in changes.items():
            setattr(agent, key, value)
        if archived is not None:
            agent.archived_at = utcnow() if archived else None
            if archived:
                await _stop_all(tx, agent)
        if agent.permission_level != before:
            tx.record(
                user.id,
                "agent.permissions",
                f"Changed {agent.name} from {before} to {agent.permission_level}",
                actor="user",
                agent_id=agent.id,
            )
        if "paused" in changes:
            word = "Paused" if agent.paused else "Resumed"
            tx.record(
                user.id, "agent.paused", f"{word} {agent.name}", actor="user", agent_id=agent.id
            )
            tx.wake_workers()
        tx.live(user.id, "agent", agent_id=agent.id)
    async with services.db.read() as session:
        return (await present_agents(session, user, [agent]))[0]


async def _stop_all(tx: Tx, agent: Agent) -> None:
    for task in await tx.session.scalars(
        select(Task).where(
            Task.agent_id == agent.id,
            Task.status.in_((*ACTIVE, TaskStatus.PENDING, TaskStatus.NEEDS_ATTENTION)),
        )
    ):
        # Stopping a parent also stops its subtasks, so this one may be done already.
        await tx.session.refresh(task)
        if task.status != TaskStatus.CANCELLED:
            await cancel(tx, task, reason=f"{agent.name} was removed from the team.")


@router.delete("/agents/{agent_id}")
async def delete_agent(agent_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Delete a teammate and its memory. Finished tasks and messages stay."""
    async with services.tx() as tx:
        agent = await owned(tx.session, Agent, agent_id, user, "This teammate")
        await _stop_all(tx, agent)
        await tx.session.delete(agent)
        tx.record(user.id, "agent.deleted", f"Deleted {agent.name}", actor="user")
        tx.live(user.id, "agent", agent_id=agent_id)
    services.memory.delete_owner("agents", agent_id)
    return Ok()


# --- Tool permissions -------------------------------------------------------------------------


def _tool(spec: ToolSpec, unavailable: str = "") -> ToolOut:
    return ToolOut(
        tool=spec.label, description=spec.description, risk=spec.risk, unavailable=unavailable
    )


@router.get("/tools")
async def tool_catalog(user: CurrentUser, services: Svc) -> ToolCatalog:
    """Every tool that can be given to a teammate."""
    no_search = "" if services.settings.searxng_url else "Set OPENTEAMMATE_SEARXNG_URL to use this"
    toolsets = [
        ToolsetOut(
            key=key,
            name=name,
            description=description,
            tools=[
                _tool(s, no_search if s.name == "web_search" else "")
                for s in BUILTIN.values()
                if s.toolset == key
            ],
        )
        for key, (name, description) in TOOLSETS.items()
    ]
    sources: list[ToolSource] = []
    async with services.db.read() as session:
        for connection in await session.scalars(
            select(Connection).where(Connection.user_id == user.id).order_by(Connection.created_at)
        ):
            provider = PROVIDERS[connection.provider]
            sources.append(
                ToolSource(
                    source="integration",
                    source_id=connection.id,
                    name=provider.name,
                    kind=provider.key,
                    account=connection.account,
                    connected=connection.status == "connected",
                    tools=[
                        ToolOut(tool=a.name, description=a.description, risk=a.risk)
                        for a in provider.actions.values()
                    ],
                )
            )
        for server in await session.scalars(
            select(McpServer).where(McpServer.user_id == user.id).order_by(McpServer.name)
        ):
            rows = await session.scalars(
                select(McpTool).where(McpTool.server_id == server.id).order_by(McpTool.name)
            )
            tools = []
            for row in rows:
                reason = "Changed since you reviewed it" if row.changed else ""
                item = _tool(mcp_spec(server, row), "No longer offered" if row.missing else reason)
                item.description = row.description[:500]
                tools.append(item)
            sources.append(
                ToolSource(
                    source="mcp",
                    source_id=server.id,
                    name=server.name,
                    kind="mcp",
                    connected=server.enabled and server.status != "error",
                    tools=tools,
                )
            )
        for rest in await session.scalars(
            select(RestTool).where(RestTool.user_id == user.id).order_by(RestTool.name)
        ):
            sources.append(
                ToolSource(
                    source="rest",
                    source_id=rest.id,
                    name=rest.name,
                    kind="rest",
                    tools=[_tool(rest_spec(rest))],
                )
            )
    return ToolCatalog(toolsets=toolsets, sources=sources)


@router.get("/agents/{agent_id}/grants")
async def list_grants(agent_id: str, user: CurrentUser, services: Svc) -> list[GrantOut]:
    async with services.db.read() as session:
        await owned(session, Agent, agent_id, user, "This teammate")
        rows = await session.scalars(select(ToolGrant).where(ToolGrant.agent_id == agent_id))
        return [GrantOut.model_validate(row) for row in rows]


@router.put("/agents/{agent_id}/grants")
async def set_grants(
    agent_id: str, body: list[GrantIn], user: CurrentUser, services: Svc
) -> list[GrantOut]:
    """Replace the list of tools this teammate may use."""
    if len(body) > 1000:
        raise ApiError(422, "Too many tools")
    async with services.tx() as tx:
        agent = await owned(tx.session, Agent, agent_id, user, "This teammate")
        models: dict[str, Any] = {"integration": Connection, "mcp": McpServer, "rest": RestTool}
        for kind, row_id in {(g.source, g.source_id) for g in body if g.source != "builtin"}:
            await owned(tx.session, models[kind], row_id, user, "This tool")
        before = {
            (g.source, g.source_id, g.tool, g.pre_authorized)
            for g in await tx.session.scalars(
                select(ToolGrant).where(ToolGrant.agent_id == agent_id)
            )
        }
        after = {(g.source, g.source_id, g.tool, g.pre_authorized) for g in body}
        if len({key[:3] for key in after}) != len(after):
            raise ApiError(422, "A tool is listed twice with different settings")
        await tx.session.execute(delete(ToolGrant).where(ToolGrant.agent_id == agent_id))
        for source, source_id, tool, pre in sorted(after):
            tx.session.add(
                ToolGrant(
                    agent_id=agent_id,
                    source=source,
                    source_id=source_id,
                    tool=tool,
                    pre_authorized=pre,
                )
            )
        if before != after:
            tx.record(
                user.id,
                "agent.permissions",
                f"Changed which tools {agent.name} may use",
                actor="user",
                agent_id=agent_id,
                added=sorted(g[2] for g in after - before),
                removed=sorted(g[2] for g in before - after),
            )
        tx.live(user.id, "agent", agent_id=agent_id)
    return [
        GrantOut(source=s, source_id=i, tool=t, pre_authorized=p) for s, i, t, p in sorted(after)
    ]


# --- Memory -----------------------------------------------------------------------------------

MemoryName = Literal["SOUL.md", "MEMORY.md", "USER.md", "PROJECT.md"]


async def _owner_name(session: AsyncSession, user: User, file: str, owner_id: str) -> str:
    """Check that this user may see the file, and say whose it is."""
    if file == "USER.md":
        if owner_id != user.id:
            raise not_found("This memory")
        return user.name
    if file == "PROJECT.md":
        return (await owned(session, Project, owner_id, user, "This memory")).name
    return (await owned(session, Agent, owner_id, user, "This memory")).name


def _memory(services: Any, file: str, owner_id: str, name: str) -> MemoryFile:
    content = services.memory.read(file, owner_id)
    return MemoryFile(
        file=file,
        owner_id=owner_id,
        owner_name=name,
        content=content,
        size=len(content),
        version=version_of(content),
    )


async def _all_memory(services: Any, user: User) -> list[MemoryFile]:
    async with services.db.read() as session:
        agents = list(
            await session.scalars(
                select(Agent).where(Agent.user_id == user.id).order_by(Agent.created_at)
            )
        )
        projects = list(
            await session.scalars(
                select(Project).where(Project.user_id == user.id).order_by(Project.name)
            )
        )
    files = [_memory(services, "USER.md", user.id, user.name)]
    files += [_memory(services, "PROJECT.md", p.id, p.name) for p in projects]
    for agent in agents:
        files += [
            _memory(services, name, agent.id, agent.name) for name in ("SOUL.md", "MEMORY.md")
        ]
    return files


@router.get("/memory", tags=["Memory"])
async def list_memory(user: CurrentUser, services: Svc) -> list[MemoryFile]:
    return await _all_memory(services, user)


@router.get("/memory/export", tags=["Memory"], response_class=Response)
async def export_memory(user: CurrentUser, services: Svc) -> Response:
    """Download every memory file as a zip archive."""
    entries = []
    for item in await _all_memory(services, user):
        folder = re.sub(r"[^\w -]+", "", item.owner_name).strip() or "unnamed"
        entries.append((f"{folder}-{item.owner_id[:6]}/{item.file}", item.file, item.owner_id))
    return Response(
        services.memory.export(entries),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="openteammate-memory.zip"'},
    )


@router.get("/memory/{file}/{owner_id}", tags=["Memory"])
async def read_memory(
    file: MemoryName, owner_id: str, user: CurrentUser, services: Svc
) -> MemoryFile:
    async with services.db.read() as session:
        name = await _owner_name(session, user, file, owner_id)
    return _memory(services, file, owner_id, name)


@router.put("/memory/{file}/{owner_id}", tags=["Memory"])
async def write_memory(
    file: MemoryName, owner_id: str, body: MemoryIn, user: CurrentUser, services: Svc
) -> MemoryFile:
    async with services.tx() as tx:
        name = await _owner_name(tx.session, user, file, owner_id)
        try:
            services.memory.write(file, owner_id, body.content, version=body.version)
        except MemoryChanged as exc:
            raise ApiError(409, str(exc)) from exc
        tx.live(user.id, "memory")
        tx.record(user.id, "memory.edited", f"Edited {file} of {name}", actor="user")
    return _memory(services, file, owner_id, name)


@router.delete("/memory/{file}/{owner_id}", tags=["Memory"])
async def reset_memory(
    file: MemoryName, owner_id: str, user: CurrentUser, services: Svc
) -> MemoryFile:
    """Forget everything in one file."""
    async with services.tx() as tx:
        name = await _owner_name(tx.session, user, file, owner_id)
        services.memory.reset(file, owner_id)
        tx.live(user.id, "memory")
        tx.record(user.id, "memory.reset", f"Reset {file} of {name}", actor="user")
    return _memory(services, file, owner_id, name)
