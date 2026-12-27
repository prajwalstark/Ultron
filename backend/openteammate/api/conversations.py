"""Chat: conversations, messages and attachments."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    ACTIVE,
    Agent,
    Attachment,
    Conversation,
    Message,
    Project,
    RunMessage,
    Task,
    TaskStatus,
    ToolCall,
    User,
    utcnow,
)
from ..runtime.chat import post_message
from ..runtime.files import clean_filename, extract_text, path_for, store_bytes
from ..runtime.tasks import TaskStateError, cancel, resume
from .deps import ApiError, CurrentUser, Svc, not_found, owned
from .schemas import AttachmentOut, CallRisk, CallStatusName, In, Ok, Out, TaskOut

router = APIRouter(prefix="/api", tags=["Chat"])


class ConversationIn(In):
    agent_ids: list[str] = Field(min_length=1, max_length=12)
    title: str = Field(default="", max_length=200)
    project_id: str | None = None


class ConversationPatch(In):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    agent_ids: list[str] | None = Field(default=None, min_length=1, max_length=12)
    project_id: str | None = None
    archived: bool | None = None


class ConversationOut(Out):
    id: str
    title: str
    kind: str
    agent_ids: list[str]
    project_id: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    last_message: str = ""
    #: A teammate is writing, or waits for the user.
    busy: bool = False
    waiting: bool = False


class StepOut(Out):
    """One tool call, short enough to show inside a chat message."""

    id: str
    name: str
    summary: str
    status: CallStatusName
    risk: CallRisk


class MessageOut(Out):
    seq: int
    id: str
    role: Literal["user", "agent"]
    agent_id: str | None
    task_id: str | None
    content: str
    status: Literal["queued", "working", "waiting", "complete", "stopped", "failed"]
    created_at: datetime
    attachments: list[AttachmentOut] = []
    task: TaskOut | None = None
    steps: list[StepOut] = []
    thinking: str = ""


class MessagePage(Out):
    messages: list[MessageOut]
    has_more: bool


class MessageIn(In):
    content: str = Field(default="", max_length=100_000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=20)


def attachment_out(row: Attachment) -> AttachmentOut:
    item = AttachmentOut.model_validate(row)
    item.readable = bool(row.text)
    return item


async def _check_agents(session: AsyncSession, user: User, ids: list[str]) -> list[str]:
    unique = list(dict.fromkeys(ids))
    found = set(
        await session.scalars(
            select(Agent.id).where(
                Agent.id.in_(unique), Agent.user_id == user.id, Agent.archived_at.is_(None)
            )
        )
    )
    if len(found) != len(unique):
        raise not_found("One of these teammates")
    return unique


async def _present(session: AsyncSession, rows: list[Conversation]) -> list[ConversationOut]:
    ids = [r.id for r in rows]
    newest = (
        select(Message.conversation_id, func.max(Message.seq).label("seq"))
        .where(Message.conversation_id.in_(ids), Message.content != "")
        .group_by(Message.conversation_id)
        .subquery()
    )
    last: dict[str, str] = {}
    for conversation_id, content in await session.execute(
        select(Message.conversation_id, func.substr(Message.content, 1, 200)).join(
            newest, Message.seq == newest.c.seq
        )
    ):
        last[conversation_id] = " ".join(content.split())
    busy: dict[str | None, set[str]] = {}
    for owner_id, status in await session.execute(
        select(Task.conversation_id, Task.status).where(
            Task.conversation_id.in_(ids), Task.status.in_((*ACTIVE, TaskStatus.NEEDS_ATTENTION))
        )
    ):
        busy.setdefault(owner_id, set()).add(status)
    result = []
    for row in rows:
        item = ConversationOut.model_validate(row)
        item.last_message = last.get(row.id, "")
        states = busy.get(row.id, set())
        item.waiting = bool(states & {TaskStatus.WAITING_APPROVAL, TaskStatus.NEEDS_ATTENTION})
        item.busy = bool(states - {TaskStatus.WAITING_APPROVAL, TaskStatus.NEEDS_ATTENTION})
        result.append(item)
    return result


@router.get("/conversations")
async def list_conversations(
    user: CurrentUser,
    services: Svc,
    archived: bool = False,
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[ConversationOut]:
    """The newest conversations. ``q`` searches titles and messages."""
    async with services.db.read() as session:
        query = select(Conversation).where(
            Conversation.user_id == user.id,
            Conversation.archived_at.is_not(None)
            if archived
            else Conversation.archived_at.is_(None),
        )
        if q.strip():
            inside = select(Message.conversation_id).where(
                Message.content.icontains(q.strip(), autoescape=True)
            )
            query = query.where(
                Conversation.title.icontains(q.strip(), autoescape=True)
                | Conversation.id.in_(inside)
            )
        rows = await session.scalars(query.order_by(Conversation.updated_at.desc()).limit(limit))
        return await _present(session, list(rows))


@router.post("/conversations", status_code=201)
async def create_conversation(
    body: ConversationIn, user: CurrentUser, services: Svc
) -> ConversationOut:
    async with services.tx() as tx:
        ids = await _check_agents(tx.session, user, body.agent_ids)
        if body.project_id:
            await owned(tx.session, Project, body.project_id, user, "This project")
        row = Conversation(
            user_id=user.id,
            title=body.title.strip(),
            agent_ids=ids,
            project_id=body.project_id,
            kind="direct" if len(ids) == 1 else "group",
        )
        tx.session.add(row)
        await tx.session.flush()
        tx.live(user.id, "conversation", conversation_id=row.id)
    return ConversationOut.model_validate(row)


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str, user: CurrentUser, services: Svc
) -> ConversationOut:
    async with services.db.read() as session:
        row = await owned(session, Conversation, conversation_id, user, "This conversation")
        return (await _present(session, [row]))[0]


@router.patch("/conversations/{conversation_id}")
async def update_conversation(
    conversation_id: str, body: ConversationPatch, user: CurrentUser, services: Svc
) -> ConversationOut:
    async with services.tx() as tx:
        row = await owned(tx.session, Conversation, conversation_id, user, "This conversation")
        if body.title:
            row.title = body.title.strip()
        if body.agent_ids:
            row.agent_ids = await _check_agents(tx.session, user, body.agent_ids)
            row.kind = "direct" if len(row.agent_ids) == 1 else "group"
        if "project_id" in body.model_fields_set:
            if body.project_id:
                await owned(tx.session, Project, body.project_id, user, "This project")
            row.project_id = body.project_id
        if body.archived is not None:
            row.archived_at = utcnow() if body.archived else None
        tx.live(user.id, "conversation", conversation_id=row.id)
    async with services.db.read() as session:
        return (await _present(session, [row]))[0]


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Delete a conversation with its messages, files and workspace."""
    async with services.tx() as tx:
        row = await owned(tx.session, Conversation, conversation_id, user, "This conversation")
        for task in await tx.session.scalars(
            select(Task).where(Task.conversation_id == row.id, Task.status.in_(ACTIVE))
        ):
            await cancel(tx, task, reason="The conversation was deleted.")
        ids = select(Message.id).where(Message.conversation_id == row.id)
        files = list(
            await tx.session.scalars(select(Attachment.id).where(Attachment.message_id.in_(ids)))
        )
        await tx.session.execute(delete(Attachment).where(Attachment.id.in_(files)))
        spaces = [f"chat-{row.id}-{agent_id}" for agent_id in row.agent_ids]
        await tx.session.delete(row)
        tx.live(user.id, "conversation", conversation_id=conversation_id)
    for file_id in files:
        path_for(services.settings, file_id).unlink(missing_ok=True)
    for name in spaces:
        await asyncio.to_thread(services.workspaces.remove, name)
    return Ok()


# --- Messages ---------------------------------------------------------------------------------


async def _messages_out(session: AsyncSession, rows: list[Message]) -> list[MessageOut]:
    ids = [m.id for m in rows]
    task_ids = [m.task_id for m in rows if m.task_id]
    files: dict[str, list[AttachmentOut]] = {}
    for item in await session.scalars(
        select(Attachment)
        .where(Attachment.message_id.in_(ids) | Attachment.task_id.in_(task_ids))
        .order_by(Attachment.created_at)
    ):
        files.setdefault(item.message_id or item.task_id or "", []).append(attachment_out(item))
    tasks = {t.id: t for t in await session.scalars(select(Task).where(Task.id.in_(task_ids)))}
    steps: dict[str, list[StepOut]] = {}
    for call in await session.scalars(
        select(ToolCall)
        .where(ToolCall.task_id.in_(task_ids))
        .order_by(ToolCall.created_at, ToolCall.position)
    ):
        steps.setdefault(call.task_id, []).append(StepOut.model_validate(call))
    thinking: dict[str, list[str]] = {}
    for task_id, text in await session.execute(
        select(RunMessage.task_id, RunMessage.thinking)
        .where(RunMessage.task_id.in_(task_ids), RunMessage.thinking != "")
        .order_by(RunMessage.seq)
    ):
        thinking.setdefault(task_id, []).append(text)
    result = []
    for row in rows:
        message = MessageOut(
            seq=row.seq,
            id=row.id,
            role="user" if row.role == "user" else "agent",
            agent_id=row.agent_id,
            task_id=row.task_id,
            content=row.content,
            status=row.status,
            created_at=row.created_at,
            attachments=files.get(row.id, []),
        )
        if row.task_id and (task := tasks.get(row.task_id)):
            message.task = TaskOut.model_validate(task)
            message.steps = steps.get(task.id, [])
            message.thinking = "\n\n".join(thinking.get(task.id, []))[-8000:]
            message.attachments += files.get(task.id, [])
        result.append(message)
    return result


@router.get("/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: str,
    user: CurrentUser,
    services: Svc,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> MessagePage:
    """The newest messages in reading order; pass ``before`` to go further back."""
    async with services.db.read() as session:
        await owned(session, Conversation, conversation_id, user, "This conversation")
        query = select(Message).where(Message.conversation_id == conversation_id)
        if before is not None:
            query = query.where(Message.seq < before)
        rows = list(await session.scalars(query.order_by(Message.seq.desc()).limit(limit + 1)))
        page = list(reversed(rows[:limit]))
        return MessagePage(messages=await _messages_out(session, page), has_more=len(rows) > limit)


@router.post("/conversations/{conversation_id}/messages", status_code=201)
async def send_message(
    conversation_id: str, body: MessageIn, user: CurrentUser, services: Svc
) -> MessagePage:
    """Send a message. Mentioned teammates answer; without a mention, the first one does."""
    if not body.content.strip() and not body.attachment_ids:
        raise ApiError(422, "Write a message or attach a file")
    async with services.tx() as tx:
        row = await owned(tx.session, Conversation, conversation_id, user, "This conversation")
        try:
            message, tasks = await post_message(tx, row, body.content, body.attachment_ids)
        except TaskStateError as exc:
            raise ApiError(409, str(exc)) from exc
        task_ids = [t.id for t in tasks]
    async with services.db.read() as session:
        rows = await session.scalars(
            select(Message)
            .where((Message.id == message.id) | Message.task_id.in_(task_ids))
            .order_by(Message.seq)
        )
        return MessagePage(messages=await _messages_out(session, list(rows)), has_more=False)


async def _reply_task(session: AsyncSession, message_id: str, user: User) -> Task:
    task = await session.scalar(
        select(Task)
        .join(Message, Message.task_id == Task.id)
        .where(Message.id == message_id, Task.user_id == user.id)
    )
    if task is None:
        raise not_found("This reply")
    return task


@router.post("/messages/{message_id}/stop")
async def stop_reply(message_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Interrupt a teammate that is answering."""
    async with services.tx() as tx:
        try:
            await cancel(tx, await _reply_task(tx.session, message_id, user))
        except TaskStateError as exc:
            raise ApiError(409, str(exc)) from exc
    return Ok()


@router.post("/messages/{message_id}/continue")
async def continue_reply(message_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Carry on with a reply that was stopped or failed."""
    async with services.tx() as tx:
        task = await _reply_task(tx.session, message_id, user)
        try:
            await resume(tx, task)
        except TaskStateError as exc:
            raise ApiError(409, str(exc)) from exc
        message = await tx.session.scalar(select(Message).where(Message.id == message_id))
        if message:
            message.status = "queued"
        tx.live(user.id, "message", conversation_id=task.conversation_id, message_id=message_id)
    return Ok()


# --- Attachments ------------------------------------------------------------------------------


@router.post("/attachments", status_code=201)
async def upload(file: UploadFile, user: CurrentUser, services: Svc) -> AttachmentOut:
    """Upload a file, then pass its id when sending a message or creating a task."""
    limit = services.settings.max_upload_mb * 1_000_000
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, f"Files can be at most {services.settings.max_upload_mb} MB")
    if not data:
        raise ApiError(422, "This file is empty")
    name = clean_filename(file.filename or "file")
    media_type, text = await asyncio.to_thread(extract_text, data, name)
    row = Attachment(
        user_id=user.id, filename=name, media_type=media_type, size=len(data), text=text
    )
    async with services.db.write() as session:
        session.add(row)
        await session.flush()
        await asyncio.to_thread(store_bytes, services.settings, row.id, data)
    return attachment_out(row)


@router.get("/attachments/{attachment_id}/download", response_class=FileResponse)
async def download(attachment_id: str, user: CurrentUser, services: Svc) -> FileResponse:
    async with services.db.read() as session:
        row = await owned(session, Attachment, attachment_id, user, "This file")
    path = path_for(services.settings, row.id)
    if not path.exists():
        raise not_found("This file")
    # Always a download with a neutral type: a file from outside must never run as a page here.
    return FileResponse(path, media_type="application/octet-stream", filename=row.filename)


@router.get("/attachments/{attachment_id}/text")
async def attachment_text(attachment_id: str, user: CurrentUser, services: Svc) -> dict[str, str]:
    """The readable text of a file, for previews."""
    async with services.db.read() as session:
        row = await owned(session, Attachment, attachment_id, user, "This file")
    return {"text": row.text, "media_type": row.media_type}


@router.delete("/attachments/{attachment_id}")
async def delete_attachment(attachment_id: str, user: CurrentUser, services: Svc) -> Ok:
    async with services.db.write() as session:
        row = await owned(session, Attachment, attachment_id, user, "This file")
        await session.delete(row)
    path_for(services.settings, attachment_id).unlink(missing_ok=True)
    return Ok()
