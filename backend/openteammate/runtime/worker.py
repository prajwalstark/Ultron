"""Background worker: claims tasks, keeps their leases alive, recovers after crashes, and drives
the scheduler and pollers. Several workers can share one database."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from functools import partial

from sqlalchemy import delete, select, text, update

from ..bus import CONTROL, WORK
from ..logs import task_id_var
from ..models import (
    ACTIVE_USERS,
    Agent,
    AuthSession,
    CallStatus,
    OAuthState,
    Task,
    TaskStatus,
    ToolCall,
    new_id,
    utcnow,
)
from ..services import Services, Tx
from ..triggers import engine as triggers
from .chat import summarize_if_long
from .engine import LeaseLostError, TaskRun
from .tasks import backoff, enqueue, settle, wake_parent

logger = logging.getLogger(__name__)

MAX_CRASHES = 3
CLAIM_LOCK = 7_300_115


class Worker:
    def __init__(self, services: Services) -> None:
        self.services = services
        self.running: dict[str, asyncio.Task[None]] = {}
        self._loops: list[asyncio.Task[None]] = []
        self._stopping = False

    async def start(self) -> None:
        settings = self.services.settings
        self._loops = [
            asyncio.create_task(self._dispatch(), name="dispatch"),
            asyncio.create_task(self._listen_control(), name="control"),
            asyncio.create_task(
                self._every(settings.lease_seconds / 3, self._recover), name="recover"
            ),
            asyncio.create_task(
                self._every(
                    settings.scheduler_interval_seconds, lambda: triggers.run_due(self.services)
                ),
                name="scheduler",
            ),
            asyncio.create_task(
                self._every(5, lambda: triggers.poll_sources(self.services)), name="poller"
            ),
            asyncio.create_task(self._every(3600, self._housekeeping), name="housekeeping"),
        ]
        logger.info("worker started", extra={"concurrency": settings.worker_concurrency})

    async def stop(self) -> None:
        """Hand running tasks back to the queue so the next start continues them at once."""
        self._stopping = True
        for loop in self._loops:
            loop.cancel()
        runs = list(self.running.values())
        for run in runs:
            run.cancel()
        await asyncio.gather(*self._loops, *runs, return_exceptions=True)
        logger.info("worker stopped", extra={"returned_tasks": len(runs)})

    async def _every(self, seconds: float, job: Callable[[], Awaitable[object]]) -> None:
        while True:
            try:
                await job()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("background job failed")
            await asyncio.sleep(seconds)

    async def _listen_control(self) -> None:
        async with self.services.bus.subscribe(CONTROL) as queue:
            while True:
                event = await queue.get()
                run = self.running.get(str(event.get("cancel")))
                if run:
                    run.cancel()

    # --- Claiming -----------------------------------------------------------------------------

    async def _dispatch(self) -> None:
        async with self.services.bus.subscribe(WORK) as wake:
            while True:
                try:
                    while len(self.running) < self.services.settings.worker_concurrency:
                        claimed = await self.claim()
                        if claimed is None:
                            break
                        task, lease = claimed
                        run = asyncio.create_task(self._run(task, lease), name=f"task-{task.id}")
                        self.running[task.id] = run
                        run.add_done_callback(partial(self._done, task.id))
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("could not claim a task")
                try:
                    await asyncio.wait_for(wake.get(), timeout=2)
                    while not wake.empty():
                        wake.get_nowait()
                except TimeoutError:
                    pass

    def _done(self, task_id: str, _run: asyncio.Task[None]) -> None:
        self.running.pop(task_id, None)
        if not self._stopping:
            self._loops.append(
                asyncio.create_task(self.services.bus.publish(WORK, {"type": "work"}))
            )
            self._loops = [t for t in self._loops if not t.done()]

    async def claim(self) -> tuple[Task, str] | None:
        """Take a lease on the next runnable task. Claims are serialized, so the per-agent and
        per-conversation limits below hold even with several workers."""
        async with self.services.db.write() as session:
            if not self.services.db.is_sqlite:
                await session.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": CLAIM_LOCK})
            candidates = list(
                await session.scalars(
                    select(Task)
                    .where(
                        Task.status == TaskStatus.QUEUED,
                        Task.run_after <= utcnow(),
                        Task.user_id.in_(ACTIVE_USERS),
                    )
                    .order_by(Task.priority.desc(), Task.run_after, Task.created_at)
                    .limit(100)
                )
            )
            if not candidates:
                return None
            busy = list(
                await session.scalars(select(Task).where(Task.status == TaskStatus.RUNNING))
            )
            load = Counter(t.agent_id for t in busy)
            talking = {(t.conversation_id, t.agent_id) for t in busy if t.kind == "chat"}
            agents = {
                a.id: a
                for a in await session.scalars(
                    select(Agent).where(
                        Agent.id.in_({t.agent_id for t in candidates if t.agent_id})
                    )
                )
            }
            for task in candidates:
                agent = agents.get(task.agent_id or "")
                if agent and (agent.paused or load[agent.id] >= agent.max_parallel):
                    continue
                if task.kind == "chat" and (task.conversation_id, task.agent_id) in talking:
                    continue  # one reply at a time per conversation
                lease = new_id()
                task.status = TaskStatus.RUNNING
                task.status_reason = ""
                task.lease_token = lease
                task.lease_expires_at = self._expiry()
                task.last_activity_at = utcnow()
                return task, lease
        return None

    def _expiry(self) -> datetime:
        return utcnow() + timedelta(seconds=self.services.settings.lease_seconds)

    # --- Running ------------------------------------------------------------------------------

    async def _run(self, task: Task, lease: str) -> None:
        task_id_var.set(task.id)
        started = time.monotonic()
        heartbeat = asyncio.create_task(self._heartbeat(task.id, lease))
        try:
            await TaskRun(self.services, task, lease).execute()
            heartbeat.cancel()  # the lease ended with the run; it must not cut the summary short
            if task.kind == "chat" and task.conversation_id:
                await summarize_if_long(self.services, task.conversation_id, task)
        except LeaseLostError:
            logger.info("run dropped: the lease moved or the task was stopped")
        except asyncio.CancelledError:
            await asyncio.shield(self._give_back(task.id, lease))
        except Exception as exc:
            logger.exception("run crashed")
            await self._crashed(task.id, lease, exc)
        finally:
            heartbeat.cancel()
            logger.info("run ended", extra={"seconds": round(time.monotonic() - started, 1)})

    async def _heartbeat(self, task_id: str, lease: str) -> None:
        while True:
            await asyncio.sleep(self.services.settings.lease_seconds / 3)
            try:
                async with self.services.db.write() as session:
                    result = await session.execute(
                        update(Task)
                        .where(Task.id == task_id, Task.lease_token == lease)
                        .values(lease_expires_at=self._expiry())
                    )
                if result.rowcount == 0:  # type: ignore[attr-defined]
                    if run := self.running.get(task_id):
                        run.cancel()
                    return
            except Exception:
                logger.warning("heartbeat failed; trying again", exc_info=True)

    async def _give_back(self, task_id: str, lease: str) -> None:
        async with self.services.tx() as tx:
            task = await tx.session.get(Task, task_id)
            if task and task.lease_token == lease:
                await enqueue(tx, task)

    async def _crashed(self, task_id: str, lease: str, exc: Exception) -> None:
        async with self.services.tx() as tx:
            task = await tx.session.get(Task, task_id)
            if task and task.lease_token == lease:
                await self._after_crash(
                    tx, task, f"An internal error interrupted the work ({type(exc).__name__})."
                )

    async def _after_crash(self, tx: Tx, task: Task, why: str) -> None:
        task.crashes += 1
        if task.crashes >= MAX_CRASHES:
            await settle(
                tx, task, TaskStatus.FAILED, reason=f"{why} It happened {task.crashes} times."
            )
            return
        tx.record(
            task.user_id,
            "task.recovered",
            f"Continuing after an interruption: {task.title}",
            task_id=task.id,
            agent_id=task.agent_id,
            reason=why,
        )
        await enqueue(tx, task, delay=backoff(task.crashes) if task.crashes > 1 else timedelta(0))

    # --- Upkeep -------------------------------------------------------------------------------

    async def _recover(self) -> None:
        """Requeue tasks whose worker died, and wake parents whose subtasks have all ended."""
        async with self.services.tx() as tx:
            for task in await tx.session.scalars(
                select(Task).where(
                    Task.status == TaskStatus.RUNNING, Task.lease_expires_at < utcnow()
                )
            ):
                await self._after_crash(tx, task, "The worker stopped unexpectedly.")
            for parent_id in list(
                await tx.session.scalars(
                    select(Task.id).where(Task.status == TaskStatus.WAITING_SUBTASKS)
                )
            ):
                tx.then(partial(wake_parent, parent_id=parent_id))

    async def _housekeeping(self) -> None:
        now = utcnow()
        async with self.services.db.write() as session:
            await session.execute(delete(AuthSession).where(AuthSession.expires_at < now))
            await session.execute(delete(OAuthState).where(OAuthState.expires_at < now))
        for name in self.services.workspaces.stale(self.services.settings.workspace_retention_days):
            kind, _, rest = name.partition("-")
            async with self.services.db.read() as session:
                if kind == "task":
                    task = await session.get(Task, rest)
                    if task and task.finished_at is None:
                        continue
                waiting = await session.scalar(
                    select(ToolCall.id)
                    .join(Task, Task.id == ToolCall.task_id)
                    .where(
                        Task.conversation_id == rest.split("-")[0],
                        ToolCall.status == CallStatus.AWAITING_APPROVAL,
                    )
                    .limit(1)
                )
            if not waiting:
                logger.info("removing an old workspace", extra={"workspace": name})
                await asyncio.to_thread(self.services.workspaces.remove, name)
