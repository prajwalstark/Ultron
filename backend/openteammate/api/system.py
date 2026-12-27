"""Overview, activity, notifications, system status and the live update channel."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import Field
from sqlalchemy import func, select, text, update

from .. import __version__
from ..integrations.oauth import redirect_uri
from ..integrations.registry import PROVIDERS
from ..llm.registry import usable_providers
from ..models import (
    ACTIVE,
    Agent,
    Approval,
    Automation,
    Connection,
    Conversation,
    Event,
    McpServer,
    Notification,
    Task,
    TaskStatus,
    utcnow,
)
from ..services import Services
from .agents import AgentOut, present_agents
from .automations import AutomationOut, present
from .deps import ApiError, CurrentUser, Svc, authenticate, check_origin
from .schemas import ApprovalOut, EventOut, In, Ok, Out, TaskOut

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


class ConnectedApp(Out):
    id: str
    provider: str
    #: What people call the app, e.g. "Google Calendar".
    name: str
    account: str
    status: str


class SetupStatus(Out):
    """What is left to do before teammates can work."""

    has_model: bool
    has_teammate: bool
    has_conversation: bool


class Overview(Out):
    agents: list[AgentOut]
    active_tasks: list[TaskOut]
    approvals: list[ApprovalOut]
    attention: list[TaskOut]
    completed_week: int
    failed_week: int
    events: list[EventOut]
    upcoming: list[AutomationOut]
    apps: list[ConnectedApp]
    mcp_servers: int
    setup: SetupStatus


class Counts(Out):
    """Numbers shown in the navigation."""

    approvals: int
    attention: int
    running: int
    unread: int


class NotificationOut(Out):
    id: str
    kind: str
    title: str
    body: str
    link: str
    created_at: datetime
    read_at: datetime | None


class ReadIn(In):
    #: Empty marks everything as read.
    ids: list[str] = Field(default_factory=list, max_length=500)


class SandboxOut(Out):
    name: str
    description: str
    ready: bool


class SystemOut(Out):
    version: str
    database: str
    redis: bool
    sandbox: SandboxOut
    web_search: bool
    public_url: str
    oauth_redirect_uri: str
    #: False when this process only serves the API and a separate worker runs the tasks.
    worker_in_process: bool
    running_tasks: int
    max_running_tasks: int
    max_upload_mb: int


class Health(Out):
    status: str


@router.get("/health", tags=["System"])
async def health() -> Health:
    """The process is up."""
    return Health(status="ok")


@router.get("/ready", tags=["System"])
async def ready(services: Svc) -> Health:
    """The database answers."""
    try:
        async with asyncio.timeout(5), services.db.read() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.exception("readiness check failed")
        raise ApiError(503, "The database is not available") from exc
    return Health(status="ready")


@router.get("/system", tags=["System"])
async def system(user: CurrentUser, services: Svc, request: Request) -> SystemOut:
    settings = services.settings
    box = services.workspaces.sandbox
    worker = request.app.state.worker
    return SystemOut(
        version=__version__,
        database="SQLite" if services.db.is_sqlite else "PostgreSQL",
        redis=bool(settings.redis_url),
        sandbox=SandboxOut(name=box.name, description=box.description, ready=box.name != "none"),
        web_search=bool(settings.searxng_url),
        public_url=settings.public_url,
        oauth_redirect_uri=redirect_uri(services),
        worker_in_process=worker is not None,
        running_tasks=len(worker.running) if worker else 0,
        max_running_tasks=settings.worker_concurrency,
        max_upload_mb=settings.max_upload_mb,
    )


@router.get("/overview", tags=["Overview"])
async def overview(user: CurrentUser, services: Svc) -> Overview:
    week = utcnow() - timedelta(days=7)
    mine = (Task.user_id == user.id, Task.kind == "task")
    async with services.db.read() as session:
        agents = list(
            await session.scalars(
                select(Agent)
                .where(Agent.user_id == user.id, Agent.archived_at.is_(None))
                .order_by(Agent.created_at)
            )
        )
        active = await session.scalars(
            select(Task)
            .where(*mine, Task.status.in_(ACTIVE))
            .order_by(Task.last_activity_at.desc())
            .limit(8)
        )
        attention = await session.scalars(
            select(Task)
            .where(*mine, Task.status == TaskStatus.NEEDS_ATTENTION)
            .order_by(Task.last_activity_at.desc())
            .limit(8)
        )
        approvals = await session.scalars(
            select(Approval)
            .where(Approval.user_id == user.id, Approval.status == "pending")
            .order_by(Approval.created_at)
            .limit(8)
        )
        finished: dict[str, int] = {}
        for status, count in await session.execute(
            select(Task.status, func.count())
            .where(*mine, Task.finished_at >= week)
            .group_by(Task.status)
        ):
            finished[status] = count
        events = await session.scalars(
            select(Event).where(Event.user_id == user.id).order_by(Event.id.desc()).limit(12)
        )
        upcoming = await session.scalars(
            select(Automation)
            .where(
                Automation.user_id == user.id,
                Automation.enabled.is_(True),
                Automation.kind == "schedule",
                Automation.next_run_at.is_not(None),
            )
            .order_by(Automation.next_run_at)
            .limit(5)
        )
        apps = await session.scalars(
            select(Connection).where(Connection.user_id == user.id).order_by(Connection.created_at)
        )
        servers = await session.scalar(
            select(func.count())
            .select_from(McpServer)
            .where(McpServer.user_id == user.id, McpServer.enabled.is_(True))
        )
        talked = await session.scalar(
            select(Conversation.id).where(Conversation.user_id == user.id).limit(1)
        )
        provider = await session.scalar(usable_providers(user.id).limit(1))
        return Overview(
            agents=await present_agents(session, user, agents),
            active_tasks=[TaskOut.model_validate(t) for t in active],
            attention=[TaskOut.model_validate(t) for t in attention],
            approvals=[ApprovalOut.model_validate(a) for a in approvals],
            completed_week=finished.get(TaskStatus.COMPLETED, 0),
            failed_week=finished.get(TaskStatus.FAILED, 0),
            events=[EventOut.model_validate(e) for e in events],
            upcoming=[present(services, a) for a in upcoming],
            apps=[
                ConnectedApp(
                    id=a.id,
                    provider=a.provider,
                    name=PROVIDERS[a.provider].name,
                    account=a.account,
                    status=a.status,
                )
                for a in apps
            ],
            mcp_servers=servers or 0,
            setup=SetupStatus(
                has_model=provider is not None and bool(provider.default_model),
                has_teammate=bool(agents),
                has_conversation=talked is not None,
            ),
        )


@router.get("/counts", tags=["Overview"])
async def counts(user: CurrentUser, services: Svc) -> Counts:
    async with services.db.read() as session:

        async def count(*where: Any) -> int:
            return await session.scalar(select(func.count()).where(*where)) or 0

        return Counts(
            approvals=await count(Approval.user_id == user.id, Approval.status == "pending"),
            attention=await count(
                Task.user_id == user.id,
                Task.kind == "task",
                Task.status == TaskStatus.NEEDS_ATTENTION,
            ),
            running=await count(
                Task.user_id == user.id, Task.kind == "task", Task.status.in_(ACTIVE)
            ),
            unread=await count(Notification.user_id == user.id, Notification.read_at.is_(None)),
        )


@router.get("/activity", tags=["Activity"])
async def activity(
    user: CurrentUser,
    services: Svc,
    before: int | None = None,
    kind: Annotated[str, Query(max_length=40, pattern=r"^[a-z._]*$")] = "",
    actor: Annotated[str, Query(pattern=r"^(user|agent|system)?$")] = "",
    agent_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
) -> list[EventOut]:
    """The audit trail, newest first. ``kind`` matches the first part, e.g. ``approval``."""
    async with services.db.read() as session:
        query = select(Event).where(Event.user_id == user.id)
        if before is not None:
            query = query.where(Event.id < before)
        if kind:
            query = query.where(Event.type.startswith(kind, autoescape=True))
        if actor:
            query = query.where(Event.actor == actor)
        if agent_id:
            query = query.where(Event.agent_id == agent_id)
        rows = await session.scalars(query.order_by(Event.id.desc()).limit(limit))
        return [EventOut.model_validate(row) for row in rows]


@router.get("/notifications", tags=["Notifications"])
async def notifications(user: CurrentUser, services: Svc) -> list[NotificationOut]:
    async with services.db.read() as session:
        rows = await session.scalars(
            select(Notification)
            .where(Notification.user_id == user.id)
            .order_by(Notification.created_at.desc())
            .limit(50)
        )
        return [NotificationOut.model_validate(row) for row in rows]


@router.post("/notifications/read", tags=["Notifications"])
async def mark_read(body: ReadIn, user: CurrentUser, services: Svc) -> Ok:
    query = update(Notification).where(
        Notification.user_id == user.id, Notification.read_at.is_(None)
    )
    if body.ids:
        query = query.where(Notification.id.in_(body.ids))
    async with services.tx() as tx:
        await tx.session.execute(query.values(read_at=utcnow()))
        tx.live(user.id, "notification_read")
    return Ok()


# --- Live updates -----------------------------------------------------------------------------

RECHECK_SECONDS = 60


async def _forward(socket: WebSocket, services: Services, user_id: str) -> None:
    """Send events until the session ends. Idle connections get a ping to keep proxies open."""
    loop = asyncio.get_running_loop()
    recheck = loop.time() + RECHECK_SECONDS
    async with services.bus.subscribe(f"user:{user_id}") as queue:
        await socket.send_json({"type": "ready"})
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=25)
            except TimeoutError:
                event = {"type": "ping"}
            if loop.time() >= recheck:
                actor = await authenticate(socket, services)
                if actor is None or actor.user.id != user_id:
                    await socket.close(4401, "Signed out")
                    return
                recheck = loop.time() + RECHECK_SECONDS
            await socket.send_json(event)


async def _drain(socket: WebSocket) -> None:
    """Nothing is accepted from the client; reading is how a disconnect gets noticed."""
    while True:
        await socket.receive_text()


@router.websocket("/ws")
async def live(socket: WebSocket) -> None:
    services: Services = socket.app.state.services
    try:
        check_origin(socket, services)
        actor = await authenticate(socket, services)
    except ApiError:
        actor = None
    if actor is None or actor.kind != "browser" or not socket.headers.get("origin"):
        await socket.close(4401)
        return
    await socket.accept()
    jobs = [
        asyncio.create_task(_forward(socket, services, actor.user.id)),
        asyncio.create_task(_drain(socket)),
    ]
    try:
        done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
        for job in done:
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                job.result()
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
