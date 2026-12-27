"""What happens when a worker dies in the middle of something."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import update

from openteammate.models import Task, TaskStatus, utcnow
from openteammate.runtime.tasks import TaskStateError, cancel, settle
from openteammate.services import Services

from .conftest import Api
from .fakes import Brain, Reply, Shop, call, finish, give_tools


@pytest.fixture
def options() -> dict[str, Any]:
    return {"lease_seconds": 5}


async def lose_worker(services: Services, task: dict[str, Any]) -> None:
    """What the database looks like after a worker was killed and its lease ran out."""
    async with services.db.write() as session:
        await session.execute(
            update(Task)
            .where(Task.id == task["id"])
            .values(lease_token="gone", lease_expires_at=utcnow() - timedelta(seconds=1))
        )


async def test_an_action_with_unknown_outcome_is_not_repeated(
    api: Api,
    brain: Brain,
    shop: Shop,
    services: Services,
) -> None:
    ada = await api.agent(permission_level="autonomous")
    await give_tools(api, shop, ada, pre=True)
    shop.gate.clear()
    brain.script("Ada", call("api_send_order", item="tea"), finish("Checked by hand."))
    task = await api.task(ada)
    async with asyncio.timeout(5):
        while not shop.seen:
            await asyncio.sleep(0.01)
    await lose_worker(services, task)
    done = await api.until(task, "completed")
    shop.gate.set()
    assert len(shop.seen) == 1
    assert "may or may not have taken effect" in str(brain.requests[-1]["messages"])
    assert any(a["status"] == "interrupted" for a in done["receipt"]["actions"])


async def test_an_interrupted_read_is_simply_repeated(
    api: Api,
    brain: Brain,
    shop: Shop,
    services: Services,
) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    shop.gate.clear()
    brain.script("Ada", call("api_look_up", item="tea"), finish())
    task = await api.task(ada)
    async with asyncio.timeout(5):
        while not shop.seen:
            await asyncio.sleep(0.01)
    await lose_worker(services, task)
    async with asyncio.timeout(5):
        while len(shop.seen) < 2:
            await asyncio.sleep(0.01)
    shop.gate.set()
    await api.until(task, "completed")
    assert len(brain.requests) == 2  # the model was not asked again


async def test_a_task_that_keeps_killing_its_worker_is_given_up(
    api: Api, brain: Brain, services: Services
) -> None:
    ada = await api.agent()
    brain.script("Ada", *[Reply(delay=60)] * 5)
    task = await api.task(ada)
    async with services.db.write() as session:
        await session.execute(update(Task).where(Task.id == task["id"]).values(crashes=2))
    await api.until(task, "running")
    await lose_worker(services, task)
    failed = await api.until(task, "failed")
    assert "3 times" in failed["status_reason"]


async def test_a_stop_that_comes_too_late_does_not_hide_the_result(
    api: Api, services: Services
) -> None:
    if services.db.is_sqlite:
        pytest.skip("SQLite has one writer at a time")
    ada = await api.agent()
    await api("PATCH", f"/agents/{ada['id']}", {"paused": True})
    task_id = (await api.task(ada))["id"]
    async with services.tx() as late:
        seen = await late.session.get_one(Task, task_id)
        async with services.tx() as tx:
            await settle(
                tx, await tx.session.get_one(Task, task_id), TaskStatus.COMPLETED, result="Done."
            )
        with pytest.raises(TaskStateError):
            await cancel(late, seen)
    done = await api("GET", f"/tasks/{task_id}")
    assert (done["status"], done["result"]) == ("completed", "Done.")
