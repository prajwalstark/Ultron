"""The application's long-lived objects, and the transaction helper that ties a database change
to the live updates it causes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from . import bus as bus_module
from .bus import Bus, create_bus
from .config import Settings
from .db import Database
from .llm.registry import LLMRegistry
from .memory import MemoryStore
from .models import Event, Notification
from .sandbox.backends import create_sandbox
from .security.vault import Vault
from .workspaces import WorkspaceManager

if TYPE_CHECKING:
    from .mcp_client.manager import McpManager


@dataclass
class Tx:
    """A write transaction. Live updates queue up and go out only after the commit succeeds."""

    session: AsyncSession
    outbox: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    next_steps: list[Callable[[Tx], Awaitable[None]]] = field(default_factory=list)

    def live(self, user_id: str, kind: str, **data: Any) -> None:
        self.outbox.append((f"user:{user_id}", {"type": kind, **data}))

    def then(self, step: Callable[[Tx], Awaitable[None]]) -> None:
        """Run a step in a transaction of its own after this one is saved.

        The step is lost when the process dies in between, so something has to repeat it later.
        """
        self.next_steps.append(step)

    def wake_workers(self) -> None:
        self.outbox.append((bus_module.WORK, {"type": "work"}))

    def control(self, **data: Any) -> None:
        self.outbox.append((bus_module.CONTROL, data))

    def record(
        self,
        user_id: str,
        kind: str,
        message: str,
        *,
        actor: str = "system",
        task_id: str | None = None,
        agent_id: str | None = None,
        **data: Any,
    ) -> None:
        """Append to the audit trail and tell open browsers about it."""
        self.session.add(
            Event(
                user_id=user_id,
                type=kind,
                message=message,
                actor=actor,
                task_id=task_id,
                agent_id=agent_id,
                data=data,
            )
        )
        self.live(user_id, "event", event=kind, task_id=task_id, agent_id=agent_id)

    def notify(self, user_id: str, kind: str, title: str, body: str = "", link: str = "") -> None:
        self.session.add(
            Notification(user_id=user_id, kind=kind, title=title[:300], body=body[:2000], link=link)
        )
        self.live(
            user_id, "notification", category=kind, title=title[:300], body=body[:300], link=link
        )


@dataclass
class Services:
    settings: Settings
    db: Database
    bus: Bus
    vault: Vault
    memory: MemoryStore
    llm: LLMRegistry
    workspaces: WorkspaceManager
    mcp: McpManager

    @classmethod
    async def create(cls, settings: Settings) -> Services:
        from .mcp_client.manager import McpManager

        settings.ensure_dirs()
        vault = Vault.open(settings.data_dir, settings.secret_key)
        db = Database(settings.database_url)
        await db.migrate()
        bus = create_bus(settings.redis_url)
        await bus.start()
        workspaces = WorkspaceManager(settings)
        workspaces.sandbox = await create_sandbox(settings)
        return cls(
            settings=settings,
            db=db,
            bus=bus,
            vault=vault,
            memory=MemoryStore(settings.memory_dir),
            llm=LLMRegistry(vault, settings.llm_timeout_seconds),
            workspaces=workspaces,
            mcp=McpManager(db, vault, settings.data_dir / "mcp-logs"),
        )

    async def close(self) -> None:
        await self.mcp.close()
        await self.llm.aclose()
        await self.bus.stop()
        await self.db.close()

    @asynccontextmanager
    async def tx(self) -> AsyncIterator[Tx]:
        async with self.db.write() as session:
            tx = Tx(session)
            yield tx
        for topic, event in tx.outbox:
            await self.bus.publish(topic, event)
        for step in tx.next_steps:
            async with self.tx() as later:
                await step(later)
