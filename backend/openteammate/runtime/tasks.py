"""Task lifecycle: every status change goes through here, inside one transaction.

pending -> queued -> running -> completed | failed | cancelled | needs_attention
                       |  ^
                       v  |
          waiting_approval, waiting_subtasks
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import Select, func, select, update

from ..models import (
    CALL_DONE,
    SETTLED,
    Agent,
    Approval,
    CallStatus,
    Message,
    RunMessage,
    Task,
    TaskStatus,
    ToolCall,
    utcnow,
)
from ..services import Tx

MAX_DEPTH = 2
MAX_SUBTASKS_PER_TREE = 12


class TaskStateError(Exception):
    """The requested change does not fit the task's current status."""


def touch(tx: Tx, task: Task) -> None:
    """Mark activity and tell open browsers to refresh this task."""
    task.last_activity_at = utcnow()
    tx.live(
        task.user_id,
        "task",
        task_id=task.id,
        status=task.status,
        conversation_id=task.conversation_id,
    )


def title_from(text: str) -> str:
    """A short title from the first line of a request."""
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "Untitled task")
    line = re.sub(r"^(?:@[\w-]+[,:]?\s*)+", "", line).strip("#*-> ") or line
    if len(line) <= 90:
        return line
    return line[:90].rsplit(" ", 1)[0].rstrip(",.;:") + "..."


async def create_task(
    tx: Tx,
    *,
    user_id: str,
    agent: Agent | None,
    description: str,
    title: str = "",
    kind: str = "task",
    parent: Task | None = None,
    actor: str = "user",
    start: bool = True,
    fire_triggers: bool = True,
    **fields: Any,
) -> Task:
    """Create a task and, unless it is a draft, put it in the queue."""
    task = Task(
        user_id=user_id,
        agent_id=agent.id if agent else None,
        kind=kind,
        title=(title or title_from(description))[:300],
        description=description,
        status=TaskStatus.QUEUED if start and agent else TaskStatus.PENDING,
        **fields,
    )
    if parent:
        from .policy import effective_level

        parent_agent = await tx.session.get(Agent, parent.agent_id) if parent.agent_id else None
        task.parent_id = parent.id
        task.root_id = parent.root_id or parent.id
        task.depth = parent.depth + 1
        task.trigger_chain = parent.trigger_chain
        task.permission_ceiling = effective_level(
            parent_agent.permission_level if parent_agent else "read_only",
            parent.permission_ceiling,
        )
    tx.session.add(task)
    await tx.session.flush()
    if kind != "chat":
        who = f" for {agent.name}" if agent else ""
        tx.record(
            user_id,
            "task.created",
            f"Created{who}: {task.title}",
            actor=actor,
            task_id=task.id,
            agent_id=task.agent_id,
        )
    touch(tx, task)
    tx.wake_workers()
    if fire_triggers and kind == "task":
        from ..triggers.engine import fire_internal

        await fire_internal(tx, "task.created", task)
    return task


async def subtasks_in_tree(tx: Tx, task: Task) -> int:
    root = task.root_id or task.id
    return int(
        await tx.session.scalar(select(func.count()).select_from(Task).where(Task.root_id == root))
        or 0
    )


async def next_seq(tx: Tx, task_id: str) -> int:
    top = await tx.session.scalar(
        select(func.max(RunMessage.seq)).where(RunMessage.task_id == task_id)
    )
    return (top or 0) + 1


async def settle(
    tx: Tx, task: Task, status: TaskStatus, *, reason: str = "", result: str = ""
) -> None:
    """Stop work on a task: finished, failed, cancelled, or handed to the user."""
    task.status = status
    task.status_reason = reason
    if result:
        task.result = result
    task.lease_token = None
    task.lease_expires_at = None
    if status in SETTLED:
        task.finished_at = utcnow()
    if status is TaskStatus.COMPLETED:
        task.progress = 100
    text = {
        TaskStatus.COMPLETED: "Completed",
        TaskStatus.FAILED: "Failed",
        TaskStatus.CANCELLED: "Stopped",
        TaskStatus.NEEDS_ATTENTION: "Needs your attention",
    }[status]
    tx.record(
        task.user_id,
        f"task.{status.value}",
        f"{text}: {task.title}" + (f" ({reason})" if reason else ""),
        actor="agent" if status in (TaskStatus.COMPLETED, TaskStatus.NEEDS_ATTENTION) else "system",
        task_id=task.id,
        agent_id=task.agent_id,
        reason=reason,
    )
    touch(tx, task)

    if task.kind == "chat":
        await _settle_chat_message(tx, task, status, reason)
    elif status is TaskStatus.NEEDS_ATTENTION or (
        task.kind == "task" and status is not TaskStatus.CANCELLED
    ):
        tx.notify(
            task.user_id,
            f"task.{status.value}",
            f"{text}: {task.title}",
            (reason or task.result)[:500],
            f"/tasks/{task.id}",
        )
    if task.parent_id:
        # Later, because two subtasks that end together do not see each other's result before both
        # are saved, and then neither would wake the parent.
        tx.then(partial(wake_parent, parent_id=task.parent_id))
    if task.kind == "task":
        from ..triggers.engine import fire_internal

        kind = {TaskStatus.COMPLETED: "task.completed", TaskStatus.FAILED: "task.failed"}.get(
            status
        )
        if kind:
            await fire_internal(tx, kind, task)


async def _settle_chat_message(tx: Tx, task: Task, status: TaskStatus, reason: str) -> None:
    message = await tx.session.scalar(
        select(Message).where(Message.task_id == task.id, Message.role == "agent")
    )
    if message is None:
        return
    message.status = {
        TaskStatus.COMPLETED: "complete",
        TaskStatus.CANCELLED: "stopped",
        TaskStatus.FAILED: "failed",
        TaskStatus.NEEDS_ATTENTION: "waiting",
    }[status]
    if status is TaskStatus.COMPLETED or (task.result and not message.content):
        message.content = task.result
    tx.live(task.user_id, "message", conversation_id=task.conversation_id, message_id=message.id)


async def wake_parent(tx: Tx, parent_id: str) -> None:
    """Queue the parent again once none of the subtasks it waits for is still open."""
    parent = await tx.session.get(Task, parent_id, with_for_update=True)
    if parent is None or parent.status != TaskStatus.WAITING_SUBTASKS:
        return
    calls = await tx.session.scalars(
        select(ToolCall).where(ToolCall.task_id == parent_id, ToolCall.status == CallStatus.WAITING)
    )
    waiting_for = {child for call in calls for child in call.data.get("subtasks", [])}
    if await open_tasks(tx, waiting_for) == 0:
        await enqueue(tx, parent)


async def open_tasks(tx: Tx, ids: Iterable[str]) -> int:
    """How many of these tasks are not settled. One that needs attention still counts as open."""
    ids = list(ids)
    if not ids:
        return 0
    return int(
        await tx.session.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.id.in_(ids), Task.status.not_in(SETTLED))
        )
        or 0
    )


async def enqueue(tx: Tx, task: Task, *, delay: timedelta = timedelta(0), reason: str = "") -> None:
    task.status = TaskStatus.QUEUED
    task.status_reason = reason
    task.run_after = utcnow() + delay
    task.lease_token = None
    task.lease_expires_at = None
    task.finished_at = None
    touch(tx, task)
    tx.wake_workers()


async def cancel(tx: Tx, task: Task, *, actor: str = "user", reason: str = "") -> None:
    """Stop a task and everything it delegated."""
    await tx.session.refresh(task, with_for_update=True)  # it may have finished just now
    if task.status in SETTLED:
        raise TaskStateError("This task has already finished")
    children = select(Task).where(Task.parent_id == task.id, Task.status.not_in(SETTLED))
    await cancel_all(tx, children, "The task that started this one was stopped.", actor=actor)
    await tx.session.execute(
        update(Approval)
        .where(Approval.task_id == task.id, Approval.status == "pending")
        .values(status="withdrawn", decided_at=utcnow())
    )
    task.cancel_requested = True
    # A running worker notices either the control message or, at the latest, its next heartbeat.
    tx.control(cancel=task.id)
    await settle(tx, task, TaskStatus.CANCELLED, reason=reason or "Stopped by you.")
    tx.live(task.user_id, "approval", task_id=task.id)


async def cancel_all(tx: Tx, tasks: Select[Any], reason: str, *, actor: str = "user") -> None:
    """Stop these tasks, except those that end by themselves, or with their parent, meanwhile."""
    for task in list(await tx.session.scalars(tasks)):
        with contextlib.suppress(TaskStateError):
            await cancel(tx, task, actor=actor, reason=reason)


async def resume(tx: Tx, task: Task, message: str = "", *, actor: str = "user") -> None:
    """Continue a stopped, failed, finished or waiting task from where it left off."""
    await tx.session.refresh(task, with_for_update=True)  # a second click must not start it twice
    if task.status == TaskStatus.PENDING:
        if not task.agent_id:
            raise TaskStateError("Assign a teammate first")
        task.pending_note = message
        await enqueue(tx, task)
        return
    if task.status not in (*SETTLED, TaskStatus.NEEDS_ATTENTION):
        raise TaskStateError("This task is already in progress")
    if task.status == TaskStatus.COMPLETED and not message:
        raise TaskStateError("Add a message to continue a finished task")
    if not task.agent_id:
        raise TaskStateError("The teammate for this task no longer exists")

    # Approvals withdrawn when the task was stopped have to be asked for again.
    withdrawn = select(Approval.tool_call_id).where(
        Approval.task_id == task.id, Approval.status == "withdrawn"
    )
    for call in await tx.session.scalars(select(ToolCall).where(ToolCall.id.in_(withdrawn))):
        if call.status == CallStatus.AWAITING_APPROVAL:
            call.status = CallStatus.REQUESTED
    for approval in await tx.session.scalars(
        select(Approval).where(Approval.task_id == task.id, Approval.status == "withdrawn")
    ):
        await tx.session.delete(approval)

    question = await tx.session.scalar(
        select(ToolCall).where(
            ToolCall.task_id == task.id,
            ToolCall.name == "ask_user",
            ToolCall.status == CallStatus.WAITING,
        )
    )
    if question:
        question.data = {
            **question.data,
            "answer": message or "(no answer; use your best judgement)",
        }
    elif message:
        open_calls = await tx.session.scalar(
            select(func.count())
            .select_from(ToolCall)
            .where(ToolCall.task_id == task.id, ToolCall.status.not_in(CALL_DONE))
        )
        if open_calls:
            # The transcript needs a result for each call before the next user message.
            await tx.session.execute(
                update(ToolCall)
                .where(ToolCall.task_id == task.id, ToolCall.status.not_in(CALL_DONE))
                .values(
                    status=CallStatus.INTERRUPTED,
                    result="Stopped before this finished.",
                    finished_at=utcnow(),
                )
            )
        task.pending_note = "\n\n".join(filter(None, [task.pending_note, message]))
    if message:
        tx.record(
            task.user_id,
            "task.message",
            message[:2000],
            actor=actor,
            task_id=task.id,
            agent_id=task.agent_id,
        )
    task.cancel_requested = False
    task.attempt = 0
    task.crashes = 0
    task.nudges = 0
    # A person chose to continue, so the run gets a fresh budget.
    task.steps_used = 0
    task.seconds_used = 0.0
    await enqueue(tx, task)


def backoff(attempt: int) -> timedelta:
    return timedelta(seconds=min(30 * 4 ** max(attempt - 1, 0), 900))


def due(now: datetime | None = None) -> Any:
    return Task.run_after <= (now or utcnow())
