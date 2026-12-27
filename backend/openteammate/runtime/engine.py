"""Runs one task: ask the model, carry out its tool calls, repeat until it is finished.

The run holds no state of its own. The transcript (``run_messages``) and the tool calls live in the
database, and each step is committed before the next starts, so a run can stop at any point
(approval, subtasks, a question, a crash, a restart) and continue later on any worker.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..llm.base import (
    ChatOptions,
    ChatResult,
    LLMError,
    LLMMessage,
    ToolCallRequest,
    ToolDefinition,
)
from ..llm.registry import provider_for
from ..models import (
    CALL_DONE,
    Agent,
    Approval,
    Attachment,
    CallStatus,
    Conversation,
    Message,
    ModelProvider,
    Project,
    RunMessage,
    Task,
    TaskStatus,
    ToolCall,
    User,
    new_id,
    utcnow,
)
from ..services import Services, Tx
from ..text import clean, clean_json
from ..tools.base import ToolContext, ToolError, ToolOutput, ToolSpec, clip, fence
from ..tools.core import subtask_report, unfinished_business
from ..tools.toolbox import Toolbox, build_toolbox
from ..workspaces import WorkspaceError
from .policy import Decision, decide, effective_level, reason
from .projects import branch_name, repo_for, workspace_id
from .prompt import Notes, chat_history, fit, system_prompt
from .tasks import backoff, enqueue, next_seq, open_tasks, settle, touch

logger = logging.getLogger(__name__)

MAX_NUDGES = 2
LLM_ATTEMPTS = 3
REPEAT_LIMIT = 3


class LeaseLostError(Exception):
    """Another worker took over, or the task was stopped. Drop everything without writing."""


class StopRunError(Exception):
    """End this run in a given status."""

    def __init__(self, status: TaskStatus, why: str) -> None:
        super().__init__(why)
        self.status = status
        self.why = why


class TaskRun:
    def __init__(self, services: Services, task: Task, lease: str) -> None:
        self.services = services
        self.task = task
        self.lease = lease
        self.started = time.monotonic()
        self.agent: Agent
        self.user: User
        self.provider: ModelProvider
        self.model = ""
        self.toolbox: Toolbox
        self.project: Project | None = None
        self.conversation: Conversation | None = None
        self.teammates: list[Agent] = []
        self.history: list[LLMMessage] = []
        self.message_id: str | None = None

    # --- Persistence helpers ------------------------------------------------------------------

    async def _own(self, tx: Tx) -> Task:
        """Load the task for writing, or stop if this worker no longer holds the lease."""
        task = await tx.session.get(
            Task, self.task.id, with_for_update=not self.services.db.is_sqlite
        )
        if task is None or task.lease_token != self.lease:
            raise LeaseLostError
        self.task = task
        return task

    async def _append(
        self,
        tx: Tx,
        role: str,
        content: str,
        *,
        thinking: str = "",
        calls: list[ToolCall] | None = None,
        call_id: str | None = None,
    ) -> None:
        tx.session.add(
            RunMessage(
                task_id=self.task.id,
                seq=await next_seq(tx, self.task.id),
                role=role,
                content=content,
                thinking=thinking,
                tool_calls=[c.id for c in calls or []],
                tool_call_id=call_id,
            )
        )
        await tx.session.flush()

    # --- Main loop ----------------------------------------------------------------------------

    async def execute(self) -> None:
        try:
            await self._load()
            await self._begin()
            while True:
                await self._take_note()
                if not await self._finish_open_calls():
                    return  # suspended or finished
                self._check_limits()  # after the open calls, so the last step is never lost
                if await self._think():
                    return
        except StopRunError as stop:
            await self._stop(stop.status, stop.why)
        except LLMError as exc:
            await self._model_failed(exc)
        except WorkspaceError as exc:
            await self._stop(TaskStatus.NEEDS_ATTENTION, f"Could not prepare the workspace. {exc}")

    async def _load(self) -> None:
        async with self.services.db.read() as session:
            agent = await session.get(Agent, self.task.agent_id) if self.task.agent_id else None
            user = await session.get(User, self.task.user_id)
            if agent is None or user is None:
                raise StopRunError(
                    TaskStatus.NEEDS_ATTENTION, "This task has no teammate. Assign one to continue."
                )
            self.agent, self.user = agent, user
            provider = await provider_for(session, agent)
            if provider is None:
                raise StopRunError(
                    TaskStatus.NEEDS_ATTENTION,
                    "No model is set up yet. Add one in Settings > Models.",
                )
            self.provider = provider
            self.model = agent.model or provider.default_model
            if self.task.project_id:
                self.project = await session.get(Project, self.task.project_id)
            if self.task.conversation_id:
                self.conversation = await session.get(Conversation, self.task.conversation_id)
            self.teammates = list(
                await session.scalars(
                    select(Agent)
                    .where(Agent.user_id == user.id, Agent.archived_at.is_(None))
                    .order_by(Agent.created_at)
                )
            )
            if self.task.kind == "chat":
                await self._load_history(session)
        if not self.model:
            await self._pick_model()
        self.level = effective_level(self.agent.permission_level, self.task.permission_ceiling)
        self.toolbox = await build_toolbox(self.services, self.agent, self.task, self.level)

    async def _pick_model(self) -> None:
        """No model chosen: use the first installed one that supports tools."""
        models = await self.services.llm.get(self.provider).client.list_models()
        if not models:
            raise StopRunError(
                TaskStatus.NEEDS_ATTENTION,
                f"{self.provider.name} has no models installed. Download one in Settings > Models.",
            )
        self.model = next((m.name for m in models if m.tools), models[0].name)

    async def _load_history(self, session: AsyncSession) -> None:
        if self.conversation is None:
            raise StopRunError(TaskStatus.CANCELLED, "The conversation no longer exists.")
        reply = await session.scalar(
            select(Message).where(Message.task_id == self.task.id, Message.role == "agent")
        )
        if reply is None:
            raise StopRunError(TaskStatus.CANCELLED, "The conversation no longer exists.")
        self.message_id = reply.id
        # The message that started this run is the last user message before the reply placeholder.
        request_seq = await session.scalar(
            select(Message.seq)
            .where(
                Message.conversation_id == self.conversation.id,
                Message.role == "user",
                Message.seq < reply.seq,
            )
            .order_by(Message.seq.desc())
            .limit(1)
        )
        rows = await session.scalars(
            select(Message)
            .where(
                Message.conversation_id == self.conversation.id,
                Message.seq < (request_seq or reply.seq),
                Message.seq > self.conversation.summary_seq,
            )
            .order_by(Message.seq.desc())
            .limit(60)
        )
        names = {a.id: a.name for a in self.teammates}
        self.history = chat_history(list(reversed(list(rows))), self.agent, names)

    async def _begin(self) -> None:
        async with self.services.tx() as tx:
            task = await self._own(tx)
            first = task.started_at is None
            if first:
                task.started_at = utcnow()
                if self.project and self.project.repo_url:
                    task.branch = branch_name(task)
                if task.kind != "chat":
                    tx.record(
                        task.user_id,
                        "task.started",
                        f"{self.agent.name} started: {task.title}",
                        actor="agent",
                        task_id=task.id,
                        agent_id=self.agent.id,
                        model=self.model,
                    )
            has_messages = await tx.session.scalar(
                select(RunMessage.id).where(RunMessage.task_id == task.id).limit(1)
            )
            if not has_messages:
                await self._append(tx, "user", await self._request(tx, task))
            # Calls that were running when a worker died. Reads are repeated; for anything with side
            # effects the outcome is unknown, and doing it twice could be worse than not at all.
            for call in await tx.session.scalars(
                select(ToolCall).where(
                    ToolCall.task_id == task.id, ToolCall.status == CallStatus.RUNNING
                )
            ):
                spec = self.toolbox.tools.get(call.name)
                if spec and spec.repeatable:
                    call.status = CallStatus.REQUESTED
                else:
                    call.status = CallStatus.INTERRUPTED
                    call.finished_at = utcnow()
                    call.result = (
                        "The system restarted while this was running, so it may or may not have taken "
                        "effect. Check the current state before you try it again."
                    )
            if self.message_id:
                await tx.session.execute(
                    update(Message).where(Message.id == self.message_id).values(status="working")
                )
                tx.live(
                    task.user_id,
                    "message",
                    conversation_id=task.conversation_id,
                    message_id=self.message_id,
                )
            touch(tx, task)

    async def _request(self, tx: Tx, task: Task) -> str:
        """The opening message: the request itself plus any attached files."""
        text = task.description or task.title
        if task.kind != "chat" and task.title and task.title not in text:
            text = f"{task.title}\n\n{text}"
        query = select(Attachment).where(Attachment.user_id == task.user_id)
        if task.kind == "chat":
            source = await tx.session.scalar(
                select(Message.id)
                .where(
                    Message.conversation_id == task.conversation_id,
                    Message.role == "user",
                    Message.task_id.is_(None),
                )
                .where(
                    Message.seq
                    < select(Message.seq).where(Message.id == self.message_id).scalar_subquery()
                )
                .order_by(Message.seq.desc())
                .limit(1)
            )
            query = query.where(Attachment.message_id == source)
        else:
            query = query.where(Attachment.task_id == task.id)
        room = max(self.agent.context_tokens, 2000)  # characters; about a third of the window
        for item in await tx.session.scalars(query.order_by(Attachment.created_at)):
            if not item.text:
                text += f"\n\n[Attached file {item.filename} ({item.media_type}); its text cannot be read]"
                continue
            shown = item.text[:room]
            room = max(room - len(shown), 0)
            task.saw_untrusted = True
            text += f"\n\nAttached file {item.filename}:\n{fence(shown, item.filename)}"
            if len(shown) < len(item.text):
                text += (
                    f"\n[Shortened. Read the rest with read_attachment, starting at {len(shown)}.]"
                )
        return text

    async def _take_note(self) -> None:
        """Pick up a follow-up message from the user."""
        async with self.services.tx() as tx:
            task = await self._own(tx)
            if task.pending_note:
                open_call = await tx.session.scalar(
                    select(ToolCall.id)
                    .where(ToolCall.task_id == task.id, ToolCall.status.not_in(CALL_DONE))
                    .limit(1)
                )
                if not open_call:
                    await self._record_results(tx)
                    await self._append(tx, "user", task.pending_note)
                    task.pending_note = ""

    def _check_limits(self) -> None:
        if self.task.steps_used >= self.agent.max_steps:
            raise StopRunError(
                TaskStatus.NEEDS_ATTENTION,
                f"Reached the limit of {self.agent.max_steps} steps. Continue to allow another round.",
            )
        if self._seconds() > self.agent.max_minutes * 60:
            raise StopRunError(
                TaskStatus.NEEDS_ATTENTION,
                f"Reached the time limit of {self.agent.max_minutes} minutes. Continue to allow more time.",
            )

    def _seconds(self) -> float:
        return self.task.seconds_used + time.monotonic() - self.started

    # --- Model turn ---------------------------------------------------------------------------

    async def _transcript(self) -> list[LLMMessage]:
        async with self.services.db.read() as session:
            rows = list(
                await session.scalars(
                    select(RunMessage)
                    .where(RunMessage.task_id == self.task.id)
                    .order_by(RunMessage.seq)
                )
            )
            calls = {
                c.id: c
                for c in await session.scalars(
                    select(ToolCall).where(ToolCall.task_id == self.task.id)
                )
            }
        result = []
        for row in rows:
            if row.role == "assistant":
                requests = [
                    ToolCallRequest(calls[i].name, calls[i].arguments, id=i)
                    for i in row.tool_calls
                    if i in calls
                ]
                result.append(LLMMessage("assistant", row.content, requests))
            elif row.role == "tool":
                name = calls[row.tool_call_id].name if row.tool_call_id in calls else "tool"
                result.append(
                    LLMMessage(
                        "tool", row.content, tool_call_id=row.tool_call_id or "", tool_name=name
                    )
                )
            else:
                result.append(LLMMessage("user", row.content))
        return result

    def _notes(self) -> Notes:
        memory = self.services.memory
        return Notes(
            soul=memory.read("SOUL.md", self.agent.id),
            memory=memory.read("MEMORY.md", self.agent.id),
            user=memory.read("USER.md", self.user.id),
            project=memory.read("PROJECT.md", self.project.id) if self.project else "",
        )

    async def _think(self) -> bool:
        """One model turn. Returns True when the run is over."""
        notes = await asyncio.to_thread(self._notes)
        definitions = [
            ToolDefinition(t.name, t.description, t.parameters) for t in self.toolbox.tools.values()
        ]
        system = system_prompt(
            agent=self.agent,
            user=self.user,
            task=self.task,
            level=self.level,
            notes=notes,
            teammates=self.teammates,
            project=self.project,
            conversation=self.conversation,
            tool_names=set(self.toolbox.tools),
            now=utcnow(),
        )
        reserve = max(512, min(self.agent.context_tokens // 4, 8192))
        summary = self.conversation.summary if self.conversation else ""
        messages = fit(
            system,
            self.history,
            await self._transcript(),
            definitions,
            context_tokens=self.agent.context_tokens,
            reserve=reserve,
            background=f"[Summary of the earlier conversation]\n{summary}" if summary else "",
        )
        options = ChatOptions(
            self.agent.temperature, self.agent.context_tokens, reserve, thinking=self.agent.thinking
        )
        result = await self._call_model(messages, definitions, options)

        async with self.services.tx() as tx:
            task = await self._own(tx)
            task.steps_used += 1
            task.tokens_in += result.tokens_in
            task.tokens_out += result.tokens_out
            rows = [
                ToolCall(
                    id=new_id(),
                    task_id=task.id,
                    position=i,
                    name=c.name[:160],
                    arguments=c.arguments,
                    parse_error=c.parse_error,
                    created_at=utcnow(),
                )
                for i, c in enumerate(result.tool_calls[:16])
            ]
            tx.session.add_all(rows)
            await self._append(
                tx, "assistant", result.text, thinking=result.thinking[:20_000], calls=rows
            )
            touch(tx, task)
        if result.tool_calls:
            return False
        return await self._ended_with_text(result)

    async def _call_model(
        self, messages: list[LLMMessage], tools: list[ToolDefinition], options: ChatOptions
    ) -> ChatResult:
        handle = self.services.llm.get(self.provider)
        for attempt in range(1, LLM_ATTEMPTS + 1):
            stream = _Stream(self)
            try:
                async with handle.slots:
                    result = await handle.client.chat(
                        self.model, messages, tools, options, stream.add
                    )
                result.text, result.thinking = clean(result.text), clean(result.thinking)
                for call in result.tool_calls:
                    call.name, call.arguments = clean(call.name), clean_json(call.arguments)
                return result
            except LLMError as exc:
                if not exc.transient or attempt == LLM_ATTEMPTS:
                    raise
                logger.warning(
                    "model call failed; retrying", extra={"attempt": attempt, "error": str(exc)}
                )
                await asyncio.sleep(min(2**attempt, 20) * random.uniform(0.5, 1))
            finally:
                await stream.close()
        raise AssertionError("unreachable")

    async def _ended_with_text(self, result: ChatResult) -> bool:
        """The model stopped calling tools. Decide whether that really is the end."""
        text = result.text.strip()
        nudge = ""
        if not text:
            nudge = "Your reply was empty. Continue the work, or give your answer."
        elif result.truncated:
            nudge = "Your reply was cut off. Continue from where it stopped, more briefly."
        elif self.task.kind != "chat":
            context = ToolContext(self.services, self.user, self.agent, self.task)
            problem = await unfinished_business(context)
            nudge = (
                problem
                or "If the work is done, call finish_task with your report. Otherwise continue."
            )
        if not nudge:
            await self._complete(text)
            return True
        async with self.services.tx() as tx:
            task = await self._own(tx)
            if task.nudges < MAX_NUDGES:
                task.nudges += 1
                await self._append(tx, "user", f"[Automatic reminder] {nudge}")
                return False
        if self.task.kind == "chat" and text:
            await self._complete(text)
            return True
        await self._stop(
            TaskStatus.NEEDS_ATTENTION,
            "The teammate stopped without confirming that the work is finished. Check the result, "
            "then continue or mark it as done.",
            result=text,
        )
        return True

    # --- Tool calls ---------------------------------------------------------------------------

    async def _finish_open_calls(self) -> bool:
        """Work through the tool calls of the last turn. Returns False when the run paused or ended."""
        while True:
            async with self.services.db.read() as session:
                calls = list(
                    await session.scalars(
                        select(ToolCall)
                        .where(ToolCall.task_id == self.task.id, ToolCall.status.not_in(CALL_DONE))
                        .order_by(ToolCall.created_at, ToolCall.position)
                    )
                )
            if not calls:
                async with self.services.tx() as tx:
                    await self._own(tx)
                    await self._record_results(tx)
                return True
            state = await self._advance(calls[0], calls[1:])
            if state != "continue":
                return False

    async def _record_results(self, tx: Tx) -> None:
        """Append finished calls to the transcript, in the order the model asked for them."""
        recorded = set(
            await tx.session.scalars(
                select(RunMessage.tool_call_id).where(
                    RunMessage.task_id == self.task.id, RunMessage.tool_call_id.is_not(None)
                )
            )
        )
        for call in await tx.session.scalars(
            select(ToolCall)
            .where(ToolCall.task_id == self.task.id, ToolCall.status.in_(CALL_DONE))
            .order_by(ToolCall.created_at, ToolCall.position)
        ):
            if call.id not in recorded:
                await self._append(tx, "tool", call.result, call_id=call.id)

    async def _advance(self, call: ToolCall, later: list[ToolCall]) -> str:
        """Move one call forward. Returns "continue", "paused" or "ended"."""
        if call.status == CallStatus.WAITING:
            return await self._check_waiting(call)
        if call.status == CallStatus.AWAITING_APPROVAL:
            return await self._check_approval(call)

        spec = self.toolbox.tools.get(call.name)
        if spec is None:
            offered = ", ".join(sorted(self.toolbox.tools))
            await self._close(
                call, CallStatus.FAILED, f"There is no tool '{call.name}'. Available: {offered}"
            )
            return "continue"
        if call.parse_error:
            await self._close(
                call, CallStatus.FAILED, f"The call was malformed: {call.parse_error}", spec
            )
            return "continue"
        try:
            arguments = spec.validate(call.arguments)
        except ToolError as exc:
            await self._close(call, CallStatus.FAILED, str(exc), spec)
            return "continue"
        if await self._is_stuck(call):
            await self._close(
                call,
                CallStatus.FAILED,
                "You have made this exact call several times with the same result. Try something different.",
                spec,
            )
            return "continue"

        decision = decide(
            self.level, spec.risk, pre_authorized=call.name in self.toolbox.pre_authorized
        )
        if decision is Decision.DENY:
            await self._close(
                call, CallStatus.DENIED, "You do not have permission to do this.", spec
            )
            return "continue"
        if decision is Decision.ASK:
            await self._ask_approval([call, *later])
            return "paused"
        return await self._run_tool(call, spec, arguments)

    async def _is_stuck(self, call: ToolCall) -> bool:
        async with self.services.db.read() as session:
            previous = list(
                await session.scalars(
                    select(ToolCall)
                    .where(ToolCall.task_id == self.task.id, ToolCall.status.in_(CALL_DONE))
                    .order_by(ToolCall.created_at.desc(), ToolCall.position.desc())
                    .limit(REPEAT_LIMIT)
                )
            )
        same = [p for p in previous if p.name == call.name and p.arguments == call.arguments]
        return len(same) == REPEAT_LIMIT and len({p.result for p in same}) <= 2

    async def _close(
        self,
        call: ToolCall,
        status: CallStatus,
        result: str,
        spec: ToolSpec | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        async with self.services.tx() as tx:
            task = await self._own(tx)
            row = await tx.session.get_one(ToolCall, call.id)
            row.status = status
            row.result = result
            row.finished_at = utcnow()
            if spec:
                row.source, row.source_id, row.risk = spec.source, spec.source_id, spec.risk.value
                row.summary = row.summary or spec.summarize(row.arguments)
            else:
                row.summary = f"{call.name} (unknown tool)"
            if data:
                row.data = {**row.data, **data}
            touch(tx, task)
            tx.live(task.user_id, "tool", task_id=task.id, conversation_id=task.conversation_id)

    async def _run_tool(self, call: ToolCall, spec: ToolSpec, arguments: object) -> str:
        async with self.services.tx() as tx:
            task = await self._own(tx)
            row = await tx.session.get_one(ToolCall, call.id)
            row.status = CallStatus.RUNNING
            row.started_at = utcnow()
            row.source, row.source_id, row.risk = spec.source, spec.source_id, spec.risk.value
            row.summary = spec.summarize(row.arguments)
            touch(tx, task)
            tx.live(task.user_id, "tool", task_id=task.id, conversation_id=task.conversation_id)

        context = ToolContext(
            self.services,
            self.user,
            self.agent,
            self.task,
            call_id=call.id,
            _workspace=self._workspace,
        )
        try:
            output = await spec.handler(context, arguments)
            if isinstance(output, str):
                output = ToolOutput(output)
        except ToolError as exc:
            await self._close(call, CallStatus.FAILED, clip(str(exc)), spec)
            await self._audit(spec, call, ok=False)
            return "continue"
        except (asyncio.CancelledError, LeaseLostError, WorkspaceError):
            raise
        except Exception:
            logger.exception("tool crashed", extra={"tool": spec.name})
            await self._close(
                call,
                CallStatus.FAILED,
                "The tool failed unexpectedly. The details are in the server log.",
                spec,
            )
            await self._audit(spec, call, ok=False)
            return "continue"

        if output.wait_for == "subtasks":
            return await self._pause(TaskStatus.WAITING_SUBTASKS, "Waiting for teammates.")
        if output.wait_for == "user":
            async with self.services.tx() as tx:
                task = await self._own(tx)
                row = await tx.session.get_one(ToolCall, call.id)
                row.status = CallStatus.WAITING
                row.data = output.data
                await self._spend(task)
                await settle(tx, task, TaskStatus.NEEDS_ATTENTION, reason=output.text)
            return "paused"

        text = clip(output.text)
        if spec.untrusted:
            text = fence(text, str(output.data.get("url") or spec.label or spec.name))
            async with self.services.tx() as tx:
                (await self._own(tx)).saw_untrusted = True
        status = CallStatus.FAILED if output.is_error else CallStatus.SUCCEEDED
        await self._close(call, status, text, spec, output.data)
        await self._audit(spec, call, ok=not output.is_error)
        if output.finish:
            return await self._finish(output)
        return "continue"

    async def _audit(self, spec: ToolSpec, call: ToolCall, *, ok: bool) -> None:
        """Actions beyond the workspace go into the audit trail, successful or not."""
        if spec.risk.value not in ("write", "send", "destructive"):
            return
        async with self.services.tx() as tx:
            summary = spec.summarize(call.arguments)
            tx.record(
                self.task.user_id,
                "action.done" if ok else "action.failed",
                f"{self.agent.name}: {summary}",
                actor="agent",
                task_id=self.task.id,
                agent_id=self.agent.id,
                tool=spec.label,
                source=spec.source,
                risk=spec.risk.value,
                tool_call_id=call.id,
            )

    async def _workspace(self) -> Path:
        repo = None
        if self.project:
            async with self.services.db.read() as session:
                repo = await repo_for(self.services, session, self.project)
        return await self.services.workspaces.prepare(
            workspace_id(self.task), repo, self.task.branch or branch_name(self.task)
        )

    # --- Approvals ----------------------------------------------------------------------------

    async def _ask_approval(self, calls: list[ToolCall]) -> None:
        """Create approvals for every call in this turn that needs one, so they can be reviewed
        together, and pause. Calls still run strictly in order."""
        async with self.services.tx() as tx:
            task = await self._own(tx)
            asked = []
            for call in calls:
                spec = self.toolbox.tools.get(call.name)
                if spec is None or call.parse_error or call.status != CallStatus.REQUESTED:
                    continue
                pre = call.name in self.toolbox.pre_authorized
                if decide(self.level, spec.risk, pre_authorized=pre) is not Decision.ASK:
                    continue
                try:
                    spec.validate(call.arguments)
                except ToolError:
                    continue
                row = await tx.session.get_one(ToolCall, call.id)
                row.status = CallStatus.AWAITING_APPROVAL
                row.source, row.source_id, row.risk = spec.source, spec.source_id, spec.risk.value
                row.summary = spec.summarize(row.arguments)
                why = reason(spec.risk)
                if task.saw_untrusted:
                    why += " This task has read outside content, so check the details closely."
                approval = Approval(
                    user_id=task.user_id,
                    task_id=task.id,
                    agent_id=self.agent.id,
                    tool_call_id=call.id,
                    tool=spec.label or spec.name,
                    summary=row.summary,
                    risk=spec.risk.value,
                    reason=why,
                    arguments=row.arguments,
                    parameters=spec.parameters,
                )
                tx.session.add(approval)
                asked.append(row.summary)
            await self._spend(task)
            task.status = TaskStatus.WAITING_APPROVAL
            task.status_reason = (
                asked[0] if len(asked) == 1 else f"{len(asked)} actions need your approval."
            )
            task.lease_token = None
            task.lease_expires_at = None
            tx.record(
                task.user_id,
                "approval.requested",
                f"{self.agent.name} asks to: {'; '.join(asked)}",
                actor="agent",
                task_id=task.id,
                agent_id=self.agent.id,
            )
            tx.notify(
                task.user_id,
                "approval",
                f"{self.agent.name} needs your approval",
                asked[0],
                "/approvals",
            )
            tx.live(task.user_id, "approval", task_id=task.id)
            touch(tx, task)
            if self.message_id:
                await tx.session.execute(
                    update(Message).where(Message.id == self.message_id).values(status="waiting")
                )
                tx.live(
                    task.user_id,
                    "message",
                    conversation_id=task.conversation_id,
                    message_id=self.message_id,
                )
            from ..triggers.engine import fire_internal

            await fire_internal(tx, "approval.requested", task)

    async def _check_approval(self, call: ToolCall) -> str:
        async with self.services.db.read() as session:
            approval = await session.scalar(
                select(Approval).where(Approval.tool_call_id == call.id)
            )
        if approval is None or approval.status == "pending":
            return await self._pause(
                TaskStatus.WAITING_APPROVAL, self.task.status_reason or "Waiting for approval."
            )
        spec = self.toolbox.tools.get(call.name)
        if approval.status == "rejected":
            note = f' They said: "{approval.note}"' if approval.note else ""
            text = (
                f"The user rejected this action.{note} Do not try it again unless they ask for it."
            )
            await self._close(call, CallStatus.REJECTED, text, spec)
            return "continue"
        if approval.status != "approved" or spec is None:
            await self._close(call, CallStatus.FAILED, "This tool is no longer available.", spec)
            return "continue"
        # The level or the tool may have changed since the user was asked.
        if decide(self.level, spec.risk) is Decision.DENY:
            await self._close(
                call, CallStatus.DENIED, "You no longer have permission to do this.", spec
            )
            return "continue"
        async with self.services.tx() as tx:
            await self._own(tx)
            row = await tx.session.get_one(ToolCall, call.id)
            row.arguments = approval.arguments
        call.arguments = approval.arguments
        try:
            arguments = spec.validate(approval.arguments)
        except ToolError as exc:
            await self._close(call, CallStatus.FAILED, str(exc), spec)
            return "continue"
        return await self._run_tool(call, spec, arguments)

    async def _check_waiting(self, call: ToolCall) -> str:
        spec = self.toolbox.tools.get(call.name)
        if "subtasks" in call.data:
            ids = call.data["subtasks"]
            async with self.services.tx() as tx:
                still_open = await open_tasks(tx, ids)
            if still_open:
                return await self._pause(TaskStatus.WAITING_SUBTASKS, "Waiting for teammates.")
            text, failed = await subtask_report(
                ToolContext(self.services, self.user, self.agent, self.task), ids
            )
            await self._close(call, CallStatus.SUCCEEDED, text, spec, {"some_failed": failed})
            return "continue"
        if "answer" in call.data:
            await self._close(
                call, CallStatus.SUCCEEDED, f"The user answered: {call.data['answer']}", spec
            )
            return "continue"
        return await self._pause(TaskStatus.NEEDS_ATTENTION, self.task.status_reason)

    async def _pause(self, status: TaskStatus, why: str) -> str:
        """Give up the lease while waiting for something outside this run."""
        async with self.services.tx() as tx:
            task = await self._own(tx)
            await self._spend(task)
            waiting = list(
                await tx.session.scalars(
                    select(ToolCall).where(
                        ToolCall.task_id == task.id, ToolCall.status == CallStatus.WAITING
                    )
                )
            )
            children = [c for call in waiting for c in call.data.get("subtasks", [])]
            if (
                status is TaskStatus.WAITING_SUBTASKS
                and children
                and await open_tasks(tx, children) == 0
            ):
                await enqueue(tx, task)  # they finished while this transaction was starting
                return "paused"
            if status is TaskStatus.WAITING_APPROVAL:
                pending = await tx.session.scalar(
                    select(Approval.id)
                    .where(Approval.task_id == task.id, Approval.status == "pending")
                    .limit(1)
                )
                if pending is None:
                    await enqueue(tx, task)
                    return "paused"
            task.status = status
            task.status_reason = why
            task.lease_token = None
            task.lease_expires_at = None
            touch(tx, task)
        return "paused"

    # --- Endings ------------------------------------------------------------------------------

    async def _spend(self, task: Task) -> None:
        task.seconds_used = self._seconds()
        self.started = time.monotonic()

    async def _finish(self, output: ToolOutput) -> str:
        if output.finish == "completed":
            await self._complete(output.text)
        elif output.finish == "failed" or self.task.parent_id:
            why = (
                "The teammate could not do this."
                if output.finish == "failed"
                else "The teammate was blocked."
            )
            await self._stop(TaskStatus.FAILED, why, result=output.text)
        else:
            await self._stop(
                TaskStatus.NEEDS_ATTENTION,
                "The teammate is blocked. See the report.",
                result=output.text,
            )
        return "ended"

    async def _complete(self, result: str) -> None:
        async with self.services.tx() as tx:
            task = await self._own(tx)
            await self._record_results(tx)
            await self._spend(task)
            await settle(tx, task, TaskStatus.COMPLETED, result=result)

    async def _stop(self, status: TaskStatus, why: str, *, result: str = "") -> None:
        if status is TaskStatus.NEEDS_ATTENTION and self.task.parent_id:
            status = TaskStatus.FAILED  # the delegating agent decides what to do about it
        async with self.services.tx() as tx:
            task = await self._own(tx)
            await self._spend(task)
            await settle(tx, task, status, reason=why, result=result)

    async def _model_failed(self, exc: LLMError) -> None:
        async with self.services.tx() as tx:
            task = await self._own(tx)
            await self._spend(task)
            if not exc.transient:
                status = TaskStatus.FAILED if task.parent_id else TaskStatus.NEEDS_ATTENTION
                await settle(tx, task, status, reason=str(exc))
                return
            task.attempt += 1
            # People are watching a chat, so it fails fast; background work waits and retries.
            if task.kind == "chat" or task.attempt >= task.max_attempts:
                await settle(tx, task, TaskStatus.FAILED, reason=str(exc))
                return
            delay = backoff(task.attempt)
            await enqueue(
                tx,
                task,
                delay=delay,
                reason=f"{exc} Trying again in {int(delay.total_seconds())}s.",
            )
            tx.record(
                task.user_id,
                "task.retry",
                f"Will retry: {task.title}",
                task_id=task.id,
                agent_id=task.agent_id,
                attempt=task.attempt,
                error=str(exc),
            )


class _Stream:
    """Forwards model output to the browser in small batches and saves partial chat replies."""

    INTERVAL = 0.06
    SAVE_EVERY = 1.5

    def __init__(self, run: TaskRun) -> None:
        self.run = run
        self.pending: dict[str, str] = {"text": "", "thinking": ""}
        self.text = ""
        self.sent = 0
        self.last_send = 0.0
        self.last_save = time.monotonic()

    async def add(self, kind: str, chunk: str) -> None:
        chunk = clean(chunk)
        self.pending[kind] += chunk
        if kind == "text":
            self.text += chunk
        now = time.monotonic()
        if now - self.last_send >= self.INTERVAL:
            await self._send()
            self.last_send = now
        if self.run.message_id and now - self.last_save >= self.SAVE_EVERY:
            self.last_save = now
            await self._save(self.text)

    async def _send(self) -> None:
        run = self.run
        for kind, chunk in self.pending.items():
            if not chunk:
                continue
            event: dict[str, Any] = {
                "type": "delta",
                "kind": kind,
                "text": chunk,
                "task_id": run.task.id,
                "message_id": run.message_id,
                "conversation_id": run.task.conversation_id,
            }
            if kind == "text":
                event["offset"] = self.sent
                self.sent += len(chunk)
            await run.services.bus.to_user(run.task.user_id, event)
            self.pending[kind] = ""

    async def _save(self, text: str) -> None:
        run = self.run
        async with run.services.tx() as tx:
            task = await tx.session.get(
                Task, run.task.id, with_for_update=not run.services.db.is_sqlite
            )
            if task is None:
                return
            stopped = task.status == TaskStatus.CANCELLED
            if task.lease_token != run.lease and not stopped:
                return  # another worker writes this reply now
            await tx.session.execute(
                update(Message).where(Message.id == run.message_id).values(content=text)
            )
            if stopped:  # the browser has loaded the reply already, without the last words
                tx.live(
                    task.user_id,
                    "message",
                    conversation_id=task.conversation_id,
                    message_id=run.message_id,
                )

    async def close(self) -> None:
        """Send and save what is left, also when the run is stopped in the middle of this."""
        rest = asyncio.create_task(self._finish())
        try:
            await asyncio.shield(rest)
        except asyncio.CancelledError:
            await rest
            raise

    async def _finish(self) -> None:
        await self._send()
        if self.run.message_id and self.text:
            await self._save(self.text)
