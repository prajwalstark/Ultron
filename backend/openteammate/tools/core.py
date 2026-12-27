"""Tools every teammate has: planning, reporting, memory, documents and working with others."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    SETTLED,
    Agent,
    Attachment,
    Automation,
    CallStatus,
    Conversation,
    Message,
    Risk,
    Task,
    TaskStatus,
    ToolCall,
)
from ..runtime.policy import effective_level
from .base import ToolArgs, ToolContext, ToolError, ToolOutput, clip, tool

# --- Planning and reporting -------------------------------------------------------------------


class PlanStep(ToolArgs):
    title: str = Field(min_length=1, max_length=200)
    status: Literal["pending", "in_progress", "done", "skipped"] = "pending"


class UpdatePlan(ToolArgs):
    steps: list[PlanStep] = Field(
        min_length=1, max_length=20, description="The whole plan, in order"
    )


@tool(
    "update_plan",
    "Write or update your step-by-step plan. Send every step each time, with its current status. "
    "The user follows your progress here.",
    risk=Risk.INTERNAL,
    toolset="core",
    repeatable=True,
)
async def update_plan(ctx: ToolContext, args: UpdatePlan) -> str:
    steps = [step.model_dump() for step in args.steps]
    closed = sum(step["status"] in ("done", "skipped") for step in steps)
    async with ctx.services.tx() as tx:
        task = await tx.session.get_one(Task, ctx.task.id)
        task.plan = steps
        task.progress = min(95, round(100 * closed / len(steps)))
        tx.live(
            task.user_id,
            "task",
            task_id=task.id,
            status=task.status,
            conversation_id=task.conversation_id,
        )
    ctx.task.plan = steps
    return f"Plan saved: {closed} of {len(steps)} steps closed."


class FinishTask(ToolArgs):
    outcome: Literal["completed", "blocked", "failed"] = Field(
        description="completed only if the work is really done; blocked if something is missing"
    )
    report: str = Field(
        min_length=1,
        max_length=40_000,
        description="Markdown report: what you did, what you found, and what is left",
    )


@tool(
    "finish_task",
    "End the task and hand your report to the user.",
    risk=Risk.INTERNAL,
    toolset="task",
    repeatable=True,
)
async def finish_task(ctx: ToolContext, args: FinishTask) -> ToolOutput:
    if args.outcome == "completed":
        problem = await unfinished_business(ctx)
        if problem:
            raise ToolError(problem)
    return ToolOutput(args.report, finish=args.outcome)


async def unfinished_business(ctx: ToolContext) -> str:
    """Reasons this task cannot honestly be called complete, taken from the record of the run."""
    still_open = [
        s["title"] for s in ctx.task.plan if s.get("status") in ("pending", "in_progress")
    ]
    if still_open:
        listed = "; ".join(still_open[:5])
        return (
            f"The plan still has {len(still_open)} open step(s): {listed}. Do them, or call update_plan "
            "to mark them done or skipped, or finish with outcome 'blocked'."
        )
    async with ctx.services.db.read() as session:
        calls = await session.scalars(
            select(ToolCall)
            .where(ToolCall.task_id == ctx.task.id, ToolCall.name == "run_command")
            .order_by(ToolCall.created_at.desc(), ToolCall.position.desc())
        )
        for call in calls:
            if call.data.get("test"):
                if call.status == CallStatus.FAILED:
                    return (
                        "The last test run failed. Fix the problem and run the tests again, or finish "
                        "with outcome 'blocked' and say plainly that tests fail."
                    )
                break
        return await _failed_actions(session, ctx.task.id)


#: Starts the question below, and is how a later attempt knows it was asked already.
_ASKED = "These actions never worked"


async def _failed_actions(session: AsyncSession, task_id: str) -> str:
    """Ask once about actions that failed and were not made good later.

    Only once, because the teammate may have reached the goal another way. The receipt shows what
    failed either way.
    """
    rows = await session.scalars(
        select(ToolCall)
        .where(ToolCall.task_id == task_id)
        .order_by(ToolCall.created_at, ToolCall.position)
    )
    failed: dict[str, None] = {}
    for row in rows:
        if row.name == "finish_task" and row.result.startswith(_ASKED):
            return ""
        # Calls of tools that do not exist have no risk.
        if row.risk not in ("", Risk.WRITE, Risk.SEND, Risk.DESTRUCTIVE):
            continue
        if row.status == CallStatus.SUCCEEDED:
            failed = {name: None for name in failed if not row.name.endswith(name)}
        elif row.status in (CallStatus.FAILED, CallStatus.DENIED):
            failed[row.name] = None
    if not failed:
        return ""
    return (
        f"{_ASKED}: {', '.join(failed)}. If the user asked for them, do them now or finish with "
        "outcome 'blocked'. If the work is complete without them, call finish_task again and say in "
        "the report what did not work."
    )


class AskUser(ToolArgs):
    question: str = Field(min_length=3, max_length=2000)


@tool(
    "ask_user",
    "Ask the user a question and wait for the answer. Use it only when you cannot continue without it.",
    risk=Risk.INTERNAL,
    toolset="task",
    repeatable=True,
)
async def ask_user(ctx: ToolContext, args: AskUser) -> ToolOutput:
    return ToolOutput(args.question, {"question": args.question}, wait_for="user")


# --- Memory -----------------------------------------------------------------------------------


class Remember(ToolArgs):
    note: str = Field(min_length=3, max_length=600, description="One fact, in one sentence")
    about: Literal["user", "project", "agent"] = Field(
        default="agent",
        description="user: preferences; project: this project; agent: your own lessons",
    )


@tool(
    "remember",
    "Save a lasting fact for future conversations. Never save passwords, keys or other sensitive details.",
    risk=Risk.INTERNAL,
    toolset="core",
    describe=lambda a: f"Remember: {a['note']}",
)
async def remember(ctx: ToolContext, args: Remember) -> str:
    owner = _memory_owner(ctx, args.about)
    try:
        ctx.services.memory.add_note(args.about, owner, args.note, external=ctx.task.saw_untrusted)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    await ctx.services.bus.to_user(ctx.user.id, {"type": "memory"})
    return "Saved to memory."


class Forget(ToolArgs):
    text: str = Field(min_length=3, max_length=300, description="Words from the note to remove")
    about: Literal["user", "project", "agent"] = "agent"


@tool("forget", "Remove a note from memory.", risk=Risk.INTERNAL, toolset="core")
async def forget(ctx: ToolContext, args: Forget) -> str:
    try:
        removed = ctx.services.memory.remove_note(
            args.about, _memory_owner(ctx, args.about), args.text
        )
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    await ctx.services.bus.to_user(ctx.user.id, {"type": "memory"})
    return f"Removed {removed} note(s)." if removed else "No note matches that."


def _memory_owner(ctx: ToolContext, about: str) -> str:
    if about == "user":
        return ctx.user.id
    if about == "project":
        if not ctx.task.project_id:
            raise ToolError(
                "This work is not attached to a project; save the note about 'agent' instead"
            )
        return ctx.task.project_id
    return ctx.agent.id


class SearchHistory(ToolArgs):
    query: str = Field(min_length=2, max_length=200)


@tool(
    "search_history",
    "Search your earlier conversations and finished tasks.",
    risk=Risk.READ,
    toolset="core",
)
async def search_history(ctx: ToolContext, args: SearchHistory) -> str:
    escaped = args.query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = f"%{escaped}%"
    async with ctx.services.db.read() as session:
        tasks = await session.scalars(
            select(Task)
            .where(
                Task.user_id == ctx.user.id,
                Task.agent_id == ctx.agent.id,
                Task.kind != "chat",
                Task.id != ctx.task.id,
                or_(Task.title.ilike(like, escape="\\"), Task.result.ilike(like, escape="\\")),
            )
            .order_by(Task.created_at.desc())
            .limit(6)
        )
        rows = await session.execute(
            select(Message, Conversation.title)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.user_id == ctx.user.id, Message.content.ilike(like, escape="\\"))
            .order_by(Message.seq.desc())
            .limit(40)
        )
        found = [
            f"Task {t.created_at:%Y-%m-%d} [{t.status}] {t.title}: {t.result[:300]}" for t in tasks
        ]
        conversations = {
            c.id
            for c in await session.scalars(
                select(Conversation).where(Conversation.user_id == ctx.user.id)
            )
            if ctx.agent.id in c.agent_ids
        }
        found += [
            f"Message {m.created_at:%Y-%m-%d} in '{title or 'chat'}': {m.content[:300]}"
            for m, title in rows
            if m.conversation_id in conversations and m.task_id != ctx.task.id
        ][:8]
    return "\n".join(found) if found else "Nothing found."


# --- Documents --------------------------------------------------------------------------------


class ReadAttachment(ToolArgs):
    filename: str = Field(max_length=255)
    start: int = Field(default=0, ge=0, description="Character position to start from")


@tool(
    "read_attachment",
    "Read the text of a file the user attached or an agent saved.",
    risk=Risk.READ,
    toolset="core",
    untrusted=True,
)
async def read_attachment(ctx: ToolContext, args: ReadAttachment) -> str:
    async with ctx.services.db.read() as session:
        scope = [
            Attachment.task_id.in_([ctx.task.id, ctx.task.root_id or "", ctx.task.parent_id or ""])
        ]
        if ctx.task.conversation_id:
            ids = select(Message.id).where(Message.conversation_id == ctx.task.conversation_id)
            scope.append(Attachment.message_id.in_(ids))
        item = await session.scalar(
            select(Attachment)
            .where(
                Attachment.user_id == ctx.user.id, Attachment.filename == args.filename, or_(*scope)
            )
            .order_by(Attachment.created_at.desc())
            .limit(1)
        )
    if item is None:
        raise ToolError("There is no attachment with that name here")
    if not item.text:
        raise ToolError("That file has no readable text")
    part = item.text[args.start : args.start + 16_000]
    left = len(item.text) - args.start - len(part)
    return part + (
        f"\n[{left:,} more characters; continue from start={args.start + len(part)}]"
        if left > 0
        else ""
    )


class SaveReport(ToolArgs):
    filename: str = Field(max_length=120, description="For example weekly-report.md")
    content: str = Field(min_length=1, max_length=500_000)

    @field_validator("filename")
    @classmethod
    def _plain(cls, value: str) -> str:
        value = value.strip().replace("\\", "/").rsplit("/", 1)[-1]
        if not value or value.startswith("."):
            raise ValueError("give a plain file name")
        return value if value.lower().endswith((".md", ".txt", ".csv", ".json")) else value + ".md"


@tool(
    "save_report",
    "Save a document the user can open and download.",
    risk=Risk.WORKSPACE,
    toolset="core",
    describe=lambda a: f"Save {a['filename']}",
)
async def save_report(ctx: ToolContext, args: SaveReport) -> ToolOutput:
    from ..runtime.files import store_bytes

    kinds = {"md": "text/markdown", "csv": "text/csv", "json": "application/json"}
    media_type = kinds.get(args.filename.rsplit(".", 1)[-1].lower(), "text/plain")
    async with ctx.services.tx() as tx:
        previous = await tx.session.scalar(
            select(Attachment).where(
                Attachment.task_id == ctx.task.id, Attachment.filename == args.filename
            )
        )
        if previous:
            await tx.session.delete(previous)
        item = Attachment(
            user_id=ctx.user.id,
            task_id=ctx.task.id,
            filename=args.filename,
            media_type=media_type,
            size=len(args.content.encode()),
            text=args.content,
        )
        tx.session.add(item)
        await tx.session.flush()
        store_bytes(ctx.services.settings, item.id, args.content.encode())
        tx.live(ctx.user.id, "task", task_id=ctx.task.id, conversation_id=ctx.task.conversation_id)
    return ToolOutput(
        f"Saved {args.filename}.", {"attachment_id": item.id, "filename": args.filename}
    )


# --- Working with others ----------------------------------------------------------------------


class Assignment(ToolArgs):
    teammate: str = Field(description="Handle of the teammate, for example researcher")
    task: str = Field(
        min_length=5, max_length=8000, description="Complete instructions; they see nothing else"
    )
    title: str = Field(default="", max_length=120)


class Delegate(ToolArgs):
    assignments: list[Assignment] = Field(min_length=1, max_length=5)


@tool(
    "delegate_tasks",
    "Give work to teammates. They work in parallel, and you get all their results back together. "
    "Then check the results and combine them yourself.",
    risk=Risk.INTERNAL,
    toolset="teamwork",
    describe=lambda a: (
        "Delegate to " + ", ".join("@" + x["teammate"].lstrip("@") for x in a["assignments"])
    ),
)
async def delegate_tasks(ctx: ToolContext, args: Delegate) -> ToolOutput:
    from ..runtime.tasks import MAX_DEPTH, MAX_SUBTASKS_PER_TREE, create_task, subtasks_in_tree

    if ctx.task.depth >= MAX_DEPTH:
        raise ToolError("Delegated work cannot be delegated further. Do this part yourself.")
    async with ctx.services.tx() as tx:
        used = await subtasks_in_tree(tx, ctx.task)
        if used + len(args.assignments) > MAX_SUBTASKS_PER_TREE:
            raise ToolError(
                f"This task has used {used} of {MAX_SUBTASKS_PER_TREE} subtasks; do the rest yourself."
            )
        busy = {ctx.agent.id}
        ancestor = ctx.task.parent_id
        while ancestor:
            row = await tx.session.get_one(Task, ancestor)
            if row.agent_id:
                busy.add(row.agent_id)
            ancestor = row.parent_id
        parent = await tx.session.get_one(Task, ctx.task.id)
        ids = []
        for item in args.assignments:
            agent = await _find_agent(tx.session, ctx.user.id, item.teammate)
            if agent.id in busy:
                raise ToolError(
                    f"@{agent.handle} is already responsible for this work; choose someone else"
                )
            if agent.paused:
                raise ToolError(f"@{agent.handle} is paused")
            child = await create_task(
                tx,
                user_id=ctx.user.id,
                agent=agent,
                title=item.title,
                description=item.task,
                kind="subtask",
                parent=parent,
                actor="agent",
                project_id=ctx.task.project_id,
                conversation_id=ctx.task.conversation_id,
            )
            ids.append(child.id)
        # Saved with the subtasks, so a crash right here cannot start them twice.
        call = await tx.session.get_one(ToolCall, ctx.call_id)
        call.status = CallStatus.WAITING
        call.data = {"subtasks": ids}
    return ToolOutput("", {"subtasks": ids}, wait_for="subtasks")


async def _find_agent(session: AsyncSession, user_id: str, handle: str) -> Agent:
    wanted = handle.strip().lstrip("@").casefold()
    agents = list(
        await session.scalars(
            select(Agent).where(Agent.user_id == user_id, Agent.archived_at.is_(None))
        )
    )
    for agent in agents:
        if wanted in (agent.handle.casefold(), agent.name.casefold()):
            return agent
    raise ToolError(
        f"There is no teammate '{handle}'. Teammates: {', '.join(a.handle for a in agents)}"
    )


class ListTasks(ToolArgs):
    status: Literal["open", "completed", "failed", "all"] = "open"


@tool("list_tasks", "List the user's tasks across all teammates.", risk=Risk.READ, toolset="tasks")
async def list_tasks(ctx: ToolContext, args: ListTasks) -> str:
    query = select(Task).where(
        Task.user_id == ctx.user.id, Task.kind == "task", Task.id != ctx.task.id
    )
    if args.status == "open":
        query = query.where(Task.status.not_in(SETTLED))
    elif args.status != "all":
        query = query.where(Task.status == args.status)
    async with ctx.services.db.read() as session:
        tasks = list(await session.scalars(query.order_by(Task.last_activity_at.desc()).limit(40)))
        names = {
            a.id: a.name
            for a in await session.scalars(select(Agent).where(Agent.user_id == ctx.user.id))
        }
    lines = [
        f"- [{t.status}] {t.title} ({names.get(t.agent_id or '', 'unassigned')}, {t.progress}%, "
        f"last activity {t.last_activity_at:%Y-%m-%d %H:%M} UTC) {t.status_reason[:160]}"
        for t in tasks
    ]
    return "\n".join(lines) if lines else "No tasks match."


class CreateTask(ToolArgs):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=8000)
    teammate: str = Field(
        default="", description="Handle of the teammate to assign; empty leaves it unassigned"
    )
    start: bool = Field(default=False, description="Start now, or leave it for the user to start")


@tool(
    "create_task",
    "Add a task to the user's task list. You do not get its result back.",
    risk=Risk.WRITE,
    toolset="tasks",
    describe=lambda a: f"Create the task: {a['title']}",
)
async def create_task_tool(ctx: ToolContext, args: CreateTask) -> ToolOutput:
    from ..runtime.tasks import create_task

    async with ctx.services.tx() as tx:
        made = await tx.session.scalar(
            select(func.count())
            .select_from(ToolCall)
            .where(
                ToolCall.task_id == ctx.task.id,
                ToolCall.name == "create_task",
                ToolCall.status == CallStatus.SUCCEEDED,
            )
        )
        if (made or 0) >= 10:
            raise ToolError("This run has already created 10 tasks")
        agent = await _find_agent(tx.session, ctx.user.id, args.teammate) if args.teammate else None
        level = effective_level(ctx.agent.permission_level, ctx.task.permission_ceiling)
        task = await create_task(
            tx,
            user_id=ctx.user.id,
            agent=agent,
            title=args.title,
            description=args.description,
            actor="agent",
            start=args.start,
            permission_ceiling=level,
            trigger_chain=ctx.task.trigger_chain,
        )
    return ToolOutput(f"Created the task '{task.title}' ({task.status}).", {"task_id": task.id})


class CreateReminder(ToolArgs):
    message: str = Field(
        min_length=3, max_length=2000, description="What to do or say at that time"
    )
    when: datetime = Field(description="Local date and time, for example 2030-01-31T09:00")


@tool(
    "create_reminder",
    "Schedule yourself to do something once, at a later time.",
    risk=Risk.WRITE,
    toolset="tasks",
    describe=lambda a: f"At {a['when']}: {a['message']}",
)
async def create_reminder(ctx: ToolContext, args: CreateReminder) -> ToolOutput:
    when = args.when if args.when.tzinfo else args.when.replace(tzinfo=ZoneInfo(ctx.user.timezone))
    when = when.astimezone(UTC)
    now = datetime.now(UTC)
    if when <= now:
        raise ToolError(
            f"That time has passed. It is now {now.astimezone(ZoneInfo(ctx.user.timezone)):%Y-%m-%d %H:%M}."
        )
    if when > now + timedelta(days=366 * 2):
        raise ToolError("Reminders can be at most two years ahead")
    async with ctx.services.tx() as tx:
        automation = Automation(
            user_id=ctx.user.id,
            agent_id=ctx.agent.id,
            name=f"Reminder: {args.message[:100]}",
            kind="schedule",
            config={"mode": "once", "at": when.isoformat()},
            prompt=args.message,
            next_run_at=when,
        )
        tx.session.add(automation)
        await tx.session.flush()
        tx.record(
            ctx.user.id,
            "automation.created",
            f"Scheduled: {automation.name}",
            actor="agent",
            agent_id=ctx.agent.id,
            task_id=ctx.task.id,
            automation_id=automation.id,
        )
        tx.live(ctx.user.id, "automation")
    local = when.astimezone(ZoneInfo(ctx.user.timezone))
    return ToolOutput(f"Scheduled for {local:%A %d %B %Y at %H:%M} ({ctx.user.timezone}).")


async def subtask_report(ctx: ToolContext, ids: list[str]) -> tuple[str, bool]:
    """Combine finished subtasks into one result. Returns the text and whether any failed."""
    from .base import fence

    async with ctx.services.db.read() as session:
        rows = list(await session.scalars(select(Task).where(Task.id.in_(ids))))
        names = {
            a.id: a.name
            for a in await session.scalars(select(Agent).where(Agent.user_id == ctx.user.id))
        }
    order = {task_id: i for i, task_id in enumerate(ids)}
    rows.sort(key=lambda t: order[t.id])
    parts = []
    budget = max(16_000 // max(len(rows), 1), 2500)
    for task in rows:
        name = names.get(task.agent_id or "", "teammate")
        body = task.result or task.status_reason or "(no report)"
        parts.append(
            f"## {name}: {task.title}\nStatus: {task.status}\n{fence(clip(body, budget), name)}"
        )
    failed = [t for t in rows if t.status != TaskStatus.COMPLETED]
    if failed:
        parts.append(
            f"{len(failed)} of {len(rows)} subtasks did not complete. Cover the gap yourself, delegate it "
            "again, or say clearly in your report what is missing."
        )
    return "\n\n".join(parts), bool(failed)
