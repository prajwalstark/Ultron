"""Automations: what starts them, their history, and the public webhook endpoint."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..integrations.registry import PROVIDERS
from ..models import (
    Agent,
    Automation,
    Connection,
    Project,
    TaskStatus,
    TriggerEvent,
    User,
    new_id,
    utcnow,
)
from ..services import Services, Tx
from ..triggers.engine import fire, first_poll_at
from ..triggers.schedule import ScheduleError, next_run
from ..triggers.webhooks import MAX_BODY, HookError, authentic, parse
from .deps import ApiError, CurrentUser, Svc, not_found, owned
from .schemas import In, Name, Ok, Out

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["Automations"])

Kind = Literal["schedule", "email", "github", "webhook", "internal"]


class ScheduleConfig(In):
    mode: Literal["hourly", "daily", "weekly", "monthly", "cron", "once"]
    time: str = Field(default="09:00", max_length=5)
    #: 0 is Sunday.
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] = Field(default_factory=list, max_length=7)
    day: int = Field(default=1, ge=1, le=31)
    cron: str = Field(default="", max_length=120)
    at: str = Field(default="", max_length=40)
    timezone: str = Field(default="UTC", max_length=64)


class EmailConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    connection_id: str = Field(min_length=1, max_length=32)
    sender: str = Field(default="", max_length=320, alias="from")
    subject: str = Field(default="", max_length=300)
    important_only: bool = False


class GitHubConfig(In):
    event: Literal["issue_opened", "pull_request_opened", "review_requested", "ci_failed", "push"]
    repo: str = Field(pattern=r"^[\w.-]+/[\w.-]+$", max_length=200)
    branch: str = Field(default="", max_length=200)
    reviewer: str = Field(default="", max_length=100)
    #: Without a connection the automation listens for webhooks only.
    connection_id: str = Field(default="", max_length=32)


class WebhookConfig(In):
    pass


class InternalConfig(In):
    event: Literal["task.created", "task.completed", "task.failed", "approval.requested"]
    agent_id: str = Field(default="", max_length=32)


CONFIGS: dict[str, type[BaseModel]] = {
    "schedule": ScheduleConfig,
    "email": EmailConfig,
    "github": GitHubConfig,
    "webhook": WebhookConfig,
    "internal": InternalConfig,
}


class AutomationIn(In):
    name: Name
    kind: Kind
    config: dict[str, Any] = Field(default_factory=dict)
    prompt: str = Field(min_length=1, max_length=20_000)
    agent_id: str
    project_id: str | None = None
    enabled: bool = True


class AutomationPatch(In):
    name: Name | None = None
    config: dict[str, Any] | None = None
    prompt: str | None = Field(default=None, min_length=1, max_length=20_000)
    agent_id: str | None = None
    project_id: str | None = None
    enabled: bool | None = None


class AutomationOut(Out):
    id: str
    name: str
    kind: Kind
    config: dict[str, Any]
    prompt: str
    agent_id: str | None
    project_id: str | None
    enabled: bool
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_error: str
    run_count: int
    created_at: datetime
    #: Where to send webhooks, for the kinds that accept them.
    hook_url: str = ""


class AutomationCreated(AutomationOut):
    #: Shown once, when the automation is created or the secret is replaced.
    hook_secret: str = ""


class RunOut(Out):
    id: str
    summary: str
    task_id: str | None
    created_at: datetime


class PreviewOut(Out):
    runs: list[datetime]


def present(services: Services, row: Automation) -> AutomationOut:
    item = AutomationOut.model_validate(row)
    if row.kind in ("webhook", "github"):
        item.hook_url = f"{services.settings.public_url}/api/hooks/{row.public_id}"
    if row.kind in ("email", "github"):
        item.next_run_at = None  # the next check, which would only confuse
    return item


async def _clean_config(
    session: AsyncSession, user: User, kind: str, config: dict[str, Any]
) -> dict[str, Any]:
    if kind == "schedule":
        config = {"timezone": user.timezone, **config}
    try:
        clean = CONFIGS[kind].model_validate(config).model_dump(by_alias=True)
    except ValidationError as exc:
        errors = {".".join(map(str, e["loc"])): e["msg"] for e in exc.errors()}
        first = next(iter(errors.items()))
        raise ApiError(
            422, f"Check the trigger: {first[0]} {first[1].lower()}", errors=errors
        ) from exc
    if connection_id := clean.get("connection_id"):
        connection = await owned(session, Connection, connection_id, user, "This account")
        if PROVIDERS[connection.provider].polls != kind:
            raise ApiError(422, "This account cannot start this kind of automation")
    if clean.get("agent_id"):
        await owned(session, Agent, clean["agent_id"], user, "This teammate")
    return clean


def _plan_next(row: Automation) -> None:
    """Work out when the scheduler or poller should look at this automation next."""
    row.next_run_at = None
    if not row.enabled:
        return
    if row.kind == "schedule":
        try:
            row.next_run_at = next_run(row.config, utcnow())
        except ScheduleError as exc:
            raise ApiError(422, str(exc)) from exc
        if row.next_run_at is None:
            raise ApiError(422, "That time has passed. Choose a time in the future.")
    elif row.kind in ("email", "github") and row.config.get("connection_id"):
        row.next_run_at = first_poll_at()


def _new_secret(services: Services, row: Automation) -> str:
    secret = secrets.token_urlsafe(32)
    row.secret = services.vault.encrypt(secret, f"automation:{row.id}")
    return secret


@router.get("/automations")
async def list_automations(user: CurrentUser, services: Svc) -> list[AutomationOut]:
    async with services.db.read() as session:
        rows = await session.scalars(
            select(Automation)
            .where(Automation.user_id == user.id)
            .order_by(Automation.created_at.desc())
        )
        return [present(services, row) for row in rows]


@router.post("/automations", status_code=201)
async def create_automation(
    body: AutomationIn, user: CurrentUser, services: Svc
) -> AutomationCreated:
    secret = ""
    async with services.tx() as tx:
        await owned(tx.session, Agent, body.agent_id, user, "This teammate")
        if body.project_id:
            await owned(tx.session, Project, body.project_id, user, "This project")
        config = await _clean_config(tx.session, user, body.kind, body.config)
        row = Automation(
            id=new_id(), user_id=user.id, state={}, **{**body.model_dump(), "config": config}
        )
        row.public_id = secrets.token_urlsafe(18)
        if row.kind in ("webhook", "github"):
            secret = _new_secret(services, row)
        _plan_next(row)
        tx.session.add(row)
        await tx.session.flush()
        tx.record(
            user.id,
            "automation.created",
            f"Created the automation {row.name}",
            actor="user",
            agent_id=row.agent_id,
            automation_id=row.id,
        )
        tx.live(user.id, "automation", automation_id=row.id)
    return AutomationCreated(**present(services, row).model_dump(), hook_secret=secret)


@router.post("/automations/preview")
async def preview_schedule(body: ScheduleConfig, _: CurrentUser) -> PreviewOut:
    """The next five times a schedule would run."""
    runs: list[datetime] = []
    after = utcnow()
    try:
        while len(runs) < 5 and (found := next_run(body.model_dump(), after)):
            runs.append(found)
            after = found
    except ScheduleError as exc:
        raise ApiError(422, str(exc)) from exc
    return PreviewOut(runs=runs)


@router.patch("/automations/{automation_id}")
async def update_automation(
    automation_id: str, body: AutomationPatch, user: CurrentUser, services: Svc
) -> AutomationOut:
    async with services.tx() as tx:
        row = await owned(tx.session, Automation, automation_id, user, "This automation")
        if body.name is not None:
            row.name = body.name
        if body.prompt is not None:
            row.prompt = body.prompt
        if body.agent_id:
            row.agent_id = (await owned(tx.session, Agent, body.agent_id, user, "This teammate")).id
        if "project_id" in body.model_fields_set:
            if body.project_id:
                await owned(tx.session, Project, body.project_id, user, "This project")
            row.project_id = body.project_id
        if body.enabled is not None and body.enabled != row.enabled:
            row.enabled = body.enabled
            word = "Turned on" if row.enabled else "Turned off"
            tx.record(
                user.id,
                "automation.changed",
                f"{word} {row.name}",
                actor="user",
                automation_id=row.id,
            )
            row.state = {}  # start from now, not from where it stopped
        if body.config is not None:
            config = await _clean_config(tx.session, user, row.kind, body.config)
            if config != row.config:
                row.config = config
                row.state = {}
        if {"config", "enabled"} & body.model_fields_set:
            row.last_error = ""
            _plan_next(row)
        tx.live(user.id, "automation", automation_id=row.id)
    return present(services, row)


@router.delete("/automations/{automation_id}")
async def delete_automation(automation_id: str, user: CurrentUser, services: Svc) -> Ok:
    async with services.tx() as tx:
        row = await owned(tx.session, Automation, automation_id, user, "This automation")
        tx.record(user.id, "automation.deleted", f"Deleted the automation {row.name}", actor="user")
        await tx.session.delete(row)
        tx.live(user.id, "automation", automation_id=automation_id)
    return Ok()


@router.post("/automations/{automation_id}/secret")
async def replace_secret(automation_id: str, user: CurrentUser, services: Svc) -> AutomationCreated:
    """Replace the webhook secret. The old one stops working at once."""
    async with services.tx() as tx:
        row = await owned(tx.session, Automation, automation_id, user, "This automation")
        if row.kind not in ("webhook", "github"):
            raise ApiError(409, "This automation does not use a secret")
        secret = _new_secret(services, row)
        tx.record(user.id, "automation.secret", f"Replaced the secret of {row.name}", actor="user")
    return AutomationCreated(**present(services, row).model_dump(), hook_secret=secret)


@router.post("/automations/{automation_id}/run")
async def run_now(automation_id: str, user: CurrentUser, services: Svc) -> RunOut:
    """Start the automation's task once, without waiting for its trigger."""
    async with services.tx() as tx:
        row = await owned(tx.session, Automation, automation_id, user, "This automation")
        key = f"manual:{new_id()}"
        await fire(tx, row, key, summary="Started by hand")
        event = await tx.session.scalar(
            select(TriggerEvent).where(
                TriggerEvent.automation_id == row.id, TriggerEvent.dedupe_key == key
            )
        )
    return RunOut.model_validate(event)


@router.get("/automations/{automation_id}/runs")
async def list_runs(
    automation_id: str,
    user: CurrentUser,
    services: Svc,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[RunOut]:
    async with services.db.read() as session:
        await owned(session, Automation, automation_id, user, "This automation")
        rows = await session.scalars(
            select(TriggerEvent)
            .where(TriggerEvent.automation_id == automation_id)
            .order_by(TriggerEvent.created_at.desc())
            .limit(limit)
        )
        return [RunOut.model_validate(row) for row in rows]


# --- Webhooks ---------------------------------------------------------------------------------

#: Work a webhook has started but nobody has finished. More than this and deliveries are refused.
MAX_BACKLOG = 50


class HookAccepted(Out):
    accepted: bool
    #: The same delivery arrived before, or the automation does not listen for this event.
    ignored: bool = False
    task_id: str | None = None


async def _backlog(tx: Tx, automation_id: str) -> int:
    from ..models import Task

    open_states = (TaskStatus.QUEUED, TaskStatus.RUNNING)
    count = await tx.session.scalar(
        select(func.count())
        .select_from(Task)
        .where(Task.automation_id == automation_id, Task.status.in_(open_states))
    )
    return count or 0


@router.post("/hooks/{public_id}", status_code=202, tags=["Webhooks"])
async def receive_hook(public_id: str, request: Request, services: Svc) -> HookAccepted:
    """Public endpoint for other systems. The sender must know the automation's secret."""
    limiter = request.app.state.limiter
    ip = request.client.host if request.client else "unknown"
    if wait := limiter.check(f"hook:{ip}", 240, 60):
        raise ApiError(429, f"Too many requests. Try again in {int(wait) + 1} seconds.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise ApiError(413, "The body is larger than 1 MB")
    async with services.db.read() as session:
        row = await session.scalar(select(Automation).where(Automation.public_id == public_id))
    if row is None or row.kind not in ("webhook", "github") or not row.secret:
        raise not_found("This webhook")
    if not authentic(
        request.headers, body, services.vault.decrypt(row.secret, f"automation:{row.id}")
    ):
        logger.warning("webhook refused: wrong secret", extra={"automation_id": row.id, "ip": ip})
        raise ApiError(401, "The secret or signature is not correct")
    if limiter.check(f"hook-automation:{row.id}", 120, 60):
        raise ApiError(429, "Too many deliveries for this automation")
    if request.headers.get("x-github-event") == "ping":
        return HookAccepted(accepted=True, ignored=True)
    try:
        event = parse(row, request.headers, body)
    except HookError as exc:
        raise ApiError(400, str(exc)) from exc
    if event is None or not row.enabled:
        return HookAccepted(accepted=True, ignored=True)
    async with services.tx() as tx:
        automation = await tx.session.get(Automation, row.id)
        if automation is None:
            raise not_found("This webhook")
        owner = await tx.session.get(User, automation.user_id)
        if owner is None or not owner.is_active:
            return HookAccepted(accepted=True, ignored=True)
        if await _backlog(tx, automation.id) >= MAX_BACKLOG:
            raise ApiError(429, "This automation has too much unfinished work")
        task = await fire(
            tx, automation, event["key"], summary=event["summary"], payload=event["payload"]
        )
    return HookAccepted(accepted=True, ignored=task is None, task_id=task.id if task else None)
