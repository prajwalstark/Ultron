"""Tasks, their timeline and results, and the approval inbox."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

import jsonschema
from fastapi import APIRouter, Query, Response
from pydantic import Field
from sqlalchemy import func, select, update

from ..models import (
    ACTIVE,
    SETTLED,
    Agent,
    Approval,
    Attachment,
    CallStatus,
    Event,
    Project,
    RunMessage,
    Task,
    TaskStatus,
    ToolCall,
    utcnow,
)
from ..runtime.files import path_for
from ..runtime.projects import workspace_id
from ..runtime.receipt import Receipt, build_receipt
from ..runtime.tasks import TaskStateError, cancel, create_task, enqueue, resume, settle
from ..sandbox.base import SandboxUnavailableError
from ..tools.files import SKIP_DIRS
from ..workspaces import WorkspaceError, read_inside
from .conversations import attachment_out
from .deps import ApiError, CurrentActor, CurrentUser, Svc, not_found, owned
from .schemas import ApprovalOut, AttachmentOut, In, Ok, Out, TaskOut, ToolCallOut

router = APIRouter(prefix="/api", tags=["Tasks"])

MAX_DOWNLOAD = 50_000_000

Filter = Literal["all", "open", "running", "completed", "failed", "approval", "attention"]
FILTERS: dict[str, tuple[TaskStatus, ...]] = {
    "all": (),
    "open": (TaskStatus.PENDING, *ACTIVE, TaskStatus.NEEDS_ATTENTION),
    "running": (TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.WAITING_SUBTASKS),
    "completed": (TaskStatus.COMPLETED,),
    "failed": (TaskStatus.FAILED, TaskStatus.CANCELLED),
    "approval": (TaskStatus.WAITING_APPROVAL,),
    "attention": (TaskStatus.NEEDS_ATTENTION,),
}


class TaskIn(In):
    title: str = Field(default="", max_length=300)
    description: str = Field(min_length=1, max_length=100_000)
    agent_id: str | None = None
    project_id: str | None = None
    priority: int = Field(default=0, ge=-10, le=10)
    attachment_ids: list[str] = Field(default_factory=list, max_length=20)
    #: False saves a draft that starts later.
    start: bool = True


class TaskPatch(In):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, min_length=1, max_length=100_000)
    agent_id: str | None = None
    priority: int | None = Field(default=None, ge=-10, le=10)


class ResumeIn(In):
    message: str = Field(default="", max_length=20_000)


class TaskPage(Out):
    tasks: list[TaskOut]
    next_before: datetime | None
    counts: dict[str, int]


class TaskDetail(TaskOut):
    description: str
    result: str
    receipt: Receipt
    subtasks: list[TaskOut]
    approvals: list[ApprovalOut]
    attachments: list[AttachmentOut]
    #: Set while a teammate waits for an answer from the user.
    question: str
    has_workspace: bool


class TimelineItem(Out):
    id: str
    kind: Literal["event", "tool", "message", "thinking"]
    at: datetime
    title: str
    body: str = ""
    actor: str = "system"
    tool: ToolCallOut | None = None


class WorkspaceFile(Out):
    path: str
    size: int


class DiffOut(Out):
    diff: str
    truncated: bool


class DecisionIn(In):
    #: The arguments to run instead, if the user edited them.
    arguments: dict[str, Any] | None = None
    note: str = Field(default="", max_length=2000)


@router.get("/tasks")
async def list_tasks(
    user: CurrentUser,
    services: Svc,
    filter: Filter = "all",
    agent_id: str | None = None,
    project_id: str | None = None,
    automation_id: str | None = None,
    q: Annotated[str, Query(max_length=200)] = "",
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> TaskPage:
    """Newest first. Chat replies and subtasks are left out; subtasks appear on their parent."""
    scope = [Task.user_id == user.id, Task.kind == "task"]
    if agent_id:
        scope.append(Task.agent_id == agent_id)
    if project_id:
        scope.append(Task.project_id == project_id)
    if automation_id:
        scope.append(Task.automation_id == automation_id)
    if q.strip():
        scope.append(Task.title.icontains(q.strip(), autoescape=True))
    async with services.db.read() as session:
        by_status = dict(
            (
                await session.execute(
                    select(Task.status, func.count()).where(*scope).group_by(Task.status)
                )
            )
            .tuples()
            .all()
        )
        query = select(Task).where(*scope)
        if FILTERS[filter]:
            query = query.where(Task.status.in_(FILTERS[filter]))
        if before:
            query = query.where(Task.created_at < before)
        rows = list(await session.scalars(query.order_by(Task.created_at.desc()).limit(limit + 1)))
    counts = {
        name: sum(by_status.get(s, 0) for s in statuses) if statuses else sum(by_status.values())
        for name, statuses in FILTERS.items()
    }
    return TaskPage(
        tasks=[TaskOut.model_validate(t) for t in rows[:limit]],
        next_before=rows[limit - 1].created_at if len(rows) > limit else None,
        counts=counts,
    )


@router.post("/tasks", status_code=201)
async def add_task(body: TaskIn, user: CurrentUser, services: Svc) -> TaskOut:
    async with services.tx() as tx:
        agent = (
            await owned(tx.session, Agent, body.agent_id, user, "This teammate")
            if body.agent_id
            else None
        )
        if body.start and agent is None:
            raise ApiError(422, "Choose a teammate for this task", errors={"agent_id": "Required"})
        if body.project_id:
            await owned(tx.session, Project, body.project_id, user, "This project")
        task = await create_task(
            tx,
            user_id=user.id,
            agent=agent,
            title=body.title.strip(),
            description=body.description,
            project_id=body.project_id,
            priority=body.priority,
            start=body.start,
        )
        if body.attachment_ids:  # same transaction, so no worker can start without the files
            await tx.session.execute(
                update(Attachment)
                .where(
                    Attachment.id.in_(body.attachment_ids),
                    Attachment.user_id == user.id,
                    Attachment.message_id.is_(None),
                    Attachment.task_id.is_(None),
                )
                .values(task_id=task.id)
            )
    return TaskOut.model_validate(task)


@router.get("/tasks/{task_id}")
async def get_task(task_id: str, user: CurrentUser, services: Svc) -> TaskDetail:
    async with services.db.read() as session:
        task = await owned(session, Task, task_id, user, "This task")
        calls = list(
            await session.scalars(
                select(ToolCall)
                .where(ToolCall.task_id == task.id)
                .order_by(ToolCall.created_at, ToolCall.position)
            )
        )
        subtasks = await session.scalars(
            select(Task).where(Task.parent_id == task.id).order_by(Task.created_at)
        )
        approvals = await session.scalars(
            select(Approval).where(Approval.task_id == task.id).order_by(Approval.created_at)
        )
        files = await session.scalars(
            select(Attachment).where(Attachment.task_id == task.id).order_by(Attachment.created_at)
        )
        question = next(
            (
                c.data.get("question", "")
                for c in calls
                if c.name == "ask_user" and c.status == CallStatus.WAITING
            ),
            "",
        )
        base = TaskOut.model_validate(task).model_dump()
        return TaskDetail(
            **base,
            description=task.description,
            result=task.result,
            receipt=build_receipt(calls),
            subtasks=[TaskOut.model_validate(t) for t in subtasks],
            approvals=[ApprovalOut.model_validate(a) for a in approvals],
            attachments=[attachment_out(f) for f in files],
            question=question,
            has_workspace=services.workspaces.path(workspace_id(task)).exists(),
        )


@router.get("/tasks/{task_id}/timeline")
async def task_timeline(task_id: str, user: CurrentUser, services: Svc) -> list[TimelineItem]:
    """Everything that happened, in order: status changes, tool calls and what the teammate wrote."""
    async with services.db.read() as session:
        await owned(session, Task, task_id, user, "This task")
        events = await session.scalars(
            select(Event).where(Event.task_id == task_id).order_by(Event.id).limit(1000)
        )
        items = [
            TimelineItem(
                id=f"event-{e.id}",
                kind="event",
                at=e.created_at,
                title=e.message,
                actor=e.actor,
                body=e.type,
            )
            for e in events
            if not e.type.startswith("action.")  # shown as tool calls
        ]
        for call in await session.scalars(
            select(ToolCall)
            .where(ToolCall.task_id == task_id)
            .order_by(ToolCall.created_at)
            .limit(1000)
        ):
            items.append(
                TimelineItem(
                    id=call.id,
                    kind="tool",
                    at=call.started_at or call.created_at,
                    actor="agent",
                    title=call.summary or call.name.replace("_", " "),
                    tool=ToolCallOut.model_validate(call),
                )
            )
        for row in await session.scalars(
            select(RunMessage)
            .where(RunMessage.task_id == task_id, RunMessage.role == "assistant")
            .order_by(RunMessage.seq)
            .limit(1000)
        ):
            if row.thinking:
                items.append(
                    TimelineItem(
                        id=f"{row.id}-t",
                        kind="thinking",
                        at=row.created_at,
                        title="Thinking",
                        body=row.thinking,
                        actor="agent",
                    )
                )
            if row.content.strip():
                items.append(
                    TimelineItem(
                        id=row.id,
                        kind="message",
                        at=row.created_at,
                        title="Note",
                        body=row.content,
                        actor="agent",
                    )
                )
    return sorted(items, key=lambda i: i.at)


@router.get("/tasks/{task_id}/diff")
async def task_diff(task_id: str, user: CurrentUser, services: Svc) -> DiffOut:
    """The changes a task made to its copy of the project."""
    async with services.db.read() as session:
        task = await owned(session, Task, task_id, user, "This task")
    path = services.workspaces.path(workspace_id(task))
    if not path.exists():
        return DiffOut(diff="", truncated=False)
    try:
        diff = await services.workspaces.diff(path)
    except (WorkspaceError, SandboxUnavailableError) as exc:
        raise ApiError(409, str(exc)) from exc
    return DiffOut(diff=diff[:500_000], truncated=len(diff) > 500_000)


def _walk(root: Path) -> list[WorkspaceFile]:
    """Regular files only. Links are left out, because an agent could point them anywhere."""
    found = []
    for folder, folders, names in os.walk(root, followlinks=False):
        folders[:] = sorted(f for f in folders if f not in SKIP_DIRS)
        for name in sorted(names):
            path = Path(folder) / name
            if not path.is_symlink() and path.is_file():
                relative = path.relative_to(root).as_posix()
                found.append(WorkspaceFile(path=relative, size=path.stat().st_size))
            if len(found) >= 1000:
                return found
    return found


@router.get("/tasks/{task_id}/files")
async def workspace_files(task_id: str, user: CurrentUser, services: Svc) -> list[WorkspaceFile]:
    """Files in the task's workspace, without dependencies and build output."""
    async with services.db.read() as session:
        task = await owned(session, Task, task_id, user, "This task")
    path = services.workspaces.path(workspace_id(task))
    return await asyncio.to_thread(_walk, path) if path.is_dir() else []


@router.get("/tasks/{task_id}/files/download", response_class=Response)
async def download_workspace_file(
    task_id: str,
    path: Annotated[str, Query(min_length=1, max_length=1000)],
    user: CurrentUser,
    services: Svc,
) -> Response:
    async with services.db.read() as session:
        task = await owned(session, Task, task_id, user, "This task")
    root = services.workspaces.path(workspace_id(task))
    if not root.is_dir():
        raise not_found("This file")
    try:
        data = await asyncio.to_thread(read_inside, root, path, MAX_DOWNLOAD)
    except WorkspaceError as exc:
        raise ApiError(404, str(exc)) from exc
    name = quote(path.rsplit("/", 1)[-1])
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}"},
    )


@router.patch("/tasks/{task_id}")
async def update_task(task_id: str, body: TaskPatch, user: CurrentUser, services: Svc) -> TaskOut:
    """Change a task that is not being worked on."""
    async with services.tx() as tx:
        task = await owned(tx.session, Task, task_id, user, "This task")
        if task.status in (
            TaskStatus.RUNNING,
            TaskStatus.WAITING_SUBTASKS,
            TaskStatus.WAITING_APPROVAL,
        ):
            raise ApiError(409, "Stop this task before you change it")
        if body.description is not None and task.started_at:
            raise ApiError(409, "This task has started. Send a message to give new instructions.")
        if body.title is not None:
            task.title = body.title.strip()
        if body.description is not None:
            task.description = body.description
        if body.priority is not None:
            task.priority = body.priority
        if body.agent_id:
            agent = await owned(tx.session, Agent, body.agent_id, user, "This teammate")
            task.agent_id = agent.id
        tx.live(user.id, "task", task_id=task.id, status=task.status)
    return TaskOut.model_validate(task)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str, user: CurrentUser, services: Svc) -> TaskOut:
    """Stop a task and everything it delegated."""
    async with services.tx() as tx:
        task = await owned(tx.session, Task, task_id, user, "This task")
        try:
            await cancel(tx, task)
        except TaskStateError as exc:
            raise ApiError(409, str(exc)) from exc
    return TaskOut.model_validate(task)


@router.post("/tasks/{task_id}/resume")
async def resume_task(task_id: str, body: ResumeIn, user: CurrentUser, services: Svc) -> TaskOut:
    """Start a draft, answer a question, retry, or continue a finished task with a message."""
    async with services.tx() as tx:
        task = await owned(tx.session, Task, task_id, user, "This task")
        try:
            await resume(tx, task, body.message.strip())
        except TaskStateError as exc:
            raise ApiError(409, str(exc)) from exc
    return TaskOut.model_validate(task)


@router.post("/tasks/{task_id}/complete")
async def complete_task(task_id: str, user: CurrentUser, services: Svc) -> TaskOut:
    """Mark a task as done by hand. The record shows that a person decided this."""
    async with services.tx() as tx:
        task = await owned(tx.session, Task, task_id, user, "This task")
        if task.status not in (TaskStatus.NEEDS_ATTENTION, TaskStatus.PENDING, TaskStatus.FAILED):
            raise ApiError(409, "Only a task that is waiting for you can be marked as done")
        await settle(tx, task, TaskStatus.COMPLETED, reason="Marked as done by you.")
    return TaskOut.model_validate(task)


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: str, user: CurrentUser, services: Svc) -> Ok:
    async with services.tx() as tx:
        task = await owned(tx.session, Task, task_id, user, "This task")
        if task.status not in (*SETTLED, TaskStatus.PENDING, TaskStatus.NEEDS_ATTENTION):
            raise ApiError(409, "Stop this task before you delete it")
        tree = [task, *await tx.session.scalars(select(Task).where(Task.root_id == task.id))]
        spaces = [workspace_id(t) for t in tree]
        files = list(
            await tx.session.scalars(
                select(Attachment).where(Attachment.task_id.in_([t.id for t in tree]))
            )
        )
        for item in files:
            await tx.session.delete(item)
        tx.record(user.id, "task.deleted", f"Deleted the task {task.title}", actor="user")
        await tx.session.delete(task)
        tx.live(user.id, "task", task_id=task_id, status="deleted")
    for item in files:
        path_for(services.settings, item.id).unlink(missing_ok=True)
    for name in spaces:
        services.workspaces.remove(name)
    return Ok()


# --- Approvals --------------------------------------------------------------------------------


@router.get("/approvals", tags=["Approvals"])
async def list_approvals(
    user: CurrentUser,
    services: Svc,
    status: Literal["pending", "decided"] = "pending",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[ApprovalOut]:
    async with services.db.read() as session:
        query = select(Approval).where(Approval.user_id == user.id)
        if status == "pending":
            query = query.where(Approval.status == "pending").order_by(Approval.created_at)
        else:
            query = query.where(Approval.status != "pending").order_by(Approval.decided_at.desc())
        return [ApprovalOut.model_validate(a) for a in await session.scalars(query.limit(limit))]


def _check_edit(approval: Approval, arguments: dict[str, Any]) -> None:
    """Edited arguments must still fit the tool. Unknown names are refused, not ignored."""
    properties = approval.parameters.get("properties", {})
    if unknown := set(arguments) - set(properties):
        raise ApiError(422, f"This action has no field named {', '.join(sorted(unknown))}")
    try:
        jsonschema.validate(arguments, approval.parameters)
    except jsonschema.ValidationError as exc:
        where = str(exc.absolute_path[0]) if exc.absolute_path else ""
        raise ApiError(
            422, exc.message[:300], errors={where: exc.message[:300]} if where else None
        ) from exc


async def _decide(
    services: Svc, actor: CurrentActor, approval_id: str, approve: bool, body: DecisionIn
) -> ApprovalOut:
    if actor.kind != "browser":
        raise ApiError(403, "Approvals need a person who is signed in")
    async with services.tx() as tx:
        approval = await tx.session.get(
            Approval, approval_id, with_for_update=not services.db.is_sqlite
        )
        if approval is None or approval.user_id != actor.user.id:
            raise not_found("This request")
        if approval.status != "pending":
            raise ApiError(409, f"This request was already {approval.status}")
        if approve and body.arguments is not None and body.arguments != approval.arguments:
            _check_edit(approval, body.arguments)
            approval.arguments = body.arguments
            approval.edited = True
        approval.status = "approved" if approve else "rejected"
        approval.note = body.note.strip()
        approval.decided_by = actor.user.id
        approval.decided_at = utcnow()
        verb = "Approved" if approve else "Rejected"
        edited = " after editing it" if approval.edited else ""
        tx.record(
            actor.user.id,
            f"approval.{approval.status}",
            f"{verb}{edited}: {approval.summary}",
            actor="user",
            task_id=approval.task_id,
            agent_id=approval.agent_id,
            tool=approval.tool,
            risk=approval.risk,
            tool_call_id=approval.tool_call_id,
            edited=approval.edited,
            note=approval.note,
        )
        task = await tx.session.get_one(Task, approval.task_id)
        if task.status == TaskStatus.WAITING_APPROVAL:
            await enqueue(tx, task)
        tx.live(actor.user.id, "approval", task_id=task.id)
    return ApprovalOut.model_validate(approval)


@router.post("/approvals/{approval_id}/approve", tags=["Approvals"])
async def approve(
    approval_id: str, body: DecisionIn, actor: CurrentActor, services: Svc
) -> ApprovalOut:
    """Allow one action, exactly as shown or as edited here."""
    return await _decide(services, actor, approval_id, True, body)


@router.post("/approvals/{approval_id}/reject", tags=["Approvals"])
async def reject(
    approval_id: str, body: DecisionIn, actor: CurrentActor, services: Svc
) -> ApprovalOut:
    return await _decide(services, actor, approval_id, False, body)
