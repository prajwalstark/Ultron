"""Turns events into tasks.

Every firing first inserts a ``trigger_events`` row whose (automation, dedupe key) pair is unique,
in the same transaction as the task. A redelivered webhook, a poll that overlaps a webhook, or two
workers handling one schedule therefore produce exactly one task.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from ..models import (
    ACTIVE_USERS,
    Agent,
    Automation,
    Connection,
    Task,
    TaskStatus,
    TriggerEvent,
    utcnow,
)
from ..services import Services, Tx
from ..tools.base import clip, fence
from .schedule import ScheduleError, next_run

logger = logging.getLogger(__name__)

MAX_CHAIN = 3
#: Tasks started by one check of an inbox or repository.
MAX_EVENTS = 25
#: A schedule missed while the server was off runs once, unless it is older than this.
CATCH_UP = timedelta(hours=12)


async def fire(
    tx: Tx,
    automation: Automation,
    dedupe_key: str,
    *,
    summary: str,
    payload: Any = None,
    trusted: bool = False,
    chain: list[str] | None = None,
) -> Task | None:
    """Start the automation's task, unless this event was already handled."""
    from ..runtime.tasks import create_task

    event = TriggerEvent(
        automation_id=automation.id, dedupe_key=dedupe_key[:300], summary=summary[:500]
    )
    try:
        async with tx.session.begin_nested():
            tx.session.add(event)
    except IntegrityError:
        return None
    description = automation.prompt
    if payload is not None:
        body = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, indent=2, ensure_ascii=False)
        )
        body = clip(body, 12_000)
        description += f"\n\nWhat triggered this: {summary[:300]}\n"
        description += body if trusted else fence(body, automation.kind)
    agent = await tx.session.get(Agent, automation.agent_id) if automation.agent_id else None
    task = await create_task(
        tx,
        user_id=automation.user_id,
        agent=agent,
        title=automation.name,
        description=description,
        actor="system",
        start=agent is not None,
        fire_triggers=automation.kind != "internal",
        automation_id=automation.id,
        project_id=automation.project_id,
        trigger_chain=[*(chain or []), automation.id],
        saw_untrusted=payload is not None and not trusted,
    )
    if agent is None:
        task.status = TaskStatus.NEEDS_ATTENTION
        task.status_reason = (
            "The teammate for this automation no longer exists. Assign another one."
        )
    event.task_id = task.id
    automation.last_run_at = utcnow()
    automation.run_count += 1
    automation.last_error = ""
    tx.record(
        automation.user_id,
        "automation.fired",
        f"{automation.name}: {summary[:300]}",
        task_id=task.id,
        agent_id=automation.agent_id,
        automation_id=automation.id,
    )
    tx.live(automation.user_id, "automation", automation_id=automation.id)
    return task


# --- Schedules --------------------------------------------------------------------------------


async def run_due(services: Services) -> int:
    """Fire every schedule whose time has come. Returns how many fired."""
    async with services.db.read() as session:
        ids = list(
            await session.scalars(
                select(Automation.id)
                .where(
                    Automation.enabled.is_(True),
                    Automation.kind == "schedule",
                    Automation.user_id.in_(ACTIVE_USERS),
                    Automation.next_run_at <= utcnow(),
                )
                .order_by(Automation.next_run_at)
                .limit(50)
            )
        )
    fired = 0
    for automation_id in ids:
        async with services.tx() as tx:
            automation = await tx.session.get(
                Automation, automation_id, with_for_update=not services.db.is_sqlite
            )
            now = utcnow()
            if not automation or not automation.enabled or not automation.next_run_at:
                continue
            if automation.next_run_at > now:
                continue  # another worker was faster
            planned = automation.next_run_at
            try:
                # Counting from now, not from the missed time, runs a backlog only once.
                automation.next_run_at = next_run(automation.config, now)
            except ScheduleError as exc:
                automation.next_run_at = None
                automation.enabled = False
                automation.last_error = str(exc)
                continue
            if automation.config.get("mode") == "once":
                automation.enabled = False
                automation.next_run_at = None
            elif now - planned > CATCH_UP:
                automation.last_error = (
                    f"Skipped the run planned for {planned:%Y-%m-%d %H:%M} UTC; the server was off."
                )
                continue
            if await fire(
                tx, automation, f"schedule:{planned.isoformat()}", summary="Scheduled run"
            ):
                fired += 1
    return fired


# --- Internal events --------------------------------------------------------------------------


async def fire_internal(tx: Tx, kind: str, task: Task) -> None:
    """React to something that happened inside OpenTeammate."""
    if len(task.trigger_chain) >= MAX_CHAIN:
        return
    automations = await tx.session.scalars(
        select(Automation).where(
            Automation.user_id == task.user_id,
            Automation.enabled.is_(True),
            Automation.kind == "internal",
        )
    )
    for automation in list(automations):
        config = automation.config
        if config.get("event") != kind or automation.id in task.trigger_chain:
            continue
        if config.get("agent_id") and config["agent_id"] != task.agent_id:
            continue
        payload = {
            "event": kind,
            "task": task.title,
            "status": task.status,
            "reason": task.status_reason,
            "result": task.result[:6000],
        }
        when = (task.finished_at or task.last_activity_at).isoformat()
        await fire(
            tx,
            automation,
            f"{kind}:{task.id}:{when}",
            summary=f"{kind.replace('.', ' ')}: {task.title}",
            payload=payload,
            chain=task.trigger_chain,
        )


# --- Polled sources ---------------------------------------------------------------------------


async def poll_sources(services: Services) -> None:
    """Check email accounts and GitHub repositories for automations that are due a check."""
    now = utcnow()
    async with services.db.read() as session:
        rows = await session.scalars(
            select(Automation).where(
                Automation.enabled.is_(True),
                Automation.kind.in_(("email", "github")),
                Automation.user_id.in_(ACTIVE_USERS),
                Automation.next_run_at <= now,
            )
        )
        automations = [a for a in rows if a.config.get("connection_id")]
    if not automations:
        return
    limit = asyncio.Semaphore(4)

    async def one(automation: Automation) -> None:
        async with limit:
            await _poll(services, automation)

    await asyncio.gather(*(one(a) for a in automations))


async def _poll(services: Services, automation: Automation) -> None:
    from ..integrations.base import IntegrationError
    from ..integrations.registry import PROVIDERS, open_connection

    interval = timedelta(seconds=services.settings.poll_interval_seconds)
    async with services.db.write() as session:
        claimed = await session.execute(
            update(Automation)
            .where(Automation.id == automation.id, Automation.next_run_at == automation.next_run_at)
            .values(next_run_at=utcnow() + interval)
        )
    if claimed.rowcount == 0:  # type: ignore[attr-defined]
        return  # another worker has it
    error = ""
    events: list[dict[str, Any]] = []
    state = automation.state
    try:
        async with services.db.read() as session:
            connection = await session.get(Connection, automation.config["connection_id"])
        if connection is None or connection.user_id != automation.user_id:
            raise IntegrationError("The connected account was removed. Choose another one.")
        provider = PROVIDERS[connection.provider]
        async with open_connection(services, connection) as client:
            events, state = await provider.poll(client, automation.config, automation.state)
    except IntegrationError as exc:
        error = str(exc)
    except Exception:
        logger.exception("polling failed", extra={"automation_id": automation.id})
        error = "Checking for new events failed. The details are in the server log."

    async with services.tx() as tx:
        row = await tx.session.get(Automation, automation.id)
        if row is None or not row.enabled:
            return
        if error:
            if row.last_error != error:
                tx.record(
                    row.user_id, "automation.error", f"{row.name}: {error}", automation_id=row.id
                )
                tx.live(row.user_id, "automation", automation_id=row.id)
            row.last_error = error
            row.next_run_at = utcnow() + interval * 5
            return
        row.last_error = ""
        row.state = state
        skipped = len(events) - MAX_EVENTS
        for event in events[:MAX_EVENTS]:
            await fire(tx, row, event["key"], summary=event["summary"], payload=event["payload"])
        if skipped > 0:
            row.last_error = f"{skipped} events were skipped because too many came at once."
            logger.warning("events skipped", extra={"automation_id": row.id, "count": skipped})


def first_poll_at() -> datetime:
    return utcnow()
