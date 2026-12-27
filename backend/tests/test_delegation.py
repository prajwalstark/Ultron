"""Teammates giving work to each other, with limits."""

from __future__ import annotations

import asyncio
from typing import Any

from openteammate.models import CallStatus, Task, TaskStatus, ToolCall
from openteammate.runtime.tasks import settle
from openteammate.services import Services

from .conftest import Api
from .fakes import Brain, Reply, Shop, call, finish, give_tools


def delegate(*items: tuple[str, str]) -> Reply:
    return call("delegate_tasks", assignments=[{"teammate": t, "task": d} for t, d in items])


async def test_subtasks_run_and_their_results_come_back_together(api: Api, brain: Brain) -> None:
    ada = await api.agent("Ada", can_delegate=True)
    bo, cy = await api.agent("Bo"), await api.agent("Cy")
    brain.script(
        "Ada",
        delegate(("bo", "Find the population"), ("@cy", "Find the area")),
        finish("Density is 5."),
    )
    brain.script("Bo", finish("It is 50."))
    brain.script("Cy", finish("No data found.", "failed"))
    done = await api.until(await api.task(ada, "Work out the density"), "completed")
    assert done["result"] == "Density is 5."
    results = brain.requests[-1]["messages"][-1]["content"]
    assert "It is 50." in results and "No data found." in results
    children = {c["agent_id"]: c["status"] for c in done["subtasks"]}
    assert set(children) == {bo["id"], cy["id"]}
    # A teammate only sees what it was given.
    [asked] = [r for r in brain.requests if r["messages"][0]["content"].startswith("You are Bo")]
    assert "Work out the density" not in asked["messages"][-1]["content"]


async def test_delegation_cannot_go_in_circles_or_too_deep(api: Api, brain: Brain) -> None:
    for name in ("Ada", "Bo", "Cy"):
        await api.agent(name, can_delegate=True)
    ada = next(a for a in await api("GET", "/agents") if a["name"] == "Ada")
    brain.script(
        "Ada",
        delegate(("ada", "Do my own work")),
        delegate(("bo", "Do the first part")),
        finish("ok"),
    )
    brain.script(
        "Bo",
        delegate(("ada", "Take it back please")),
        delegate(("cy", "Do the second part")),
        finish("ok"),
    )
    brain.script("Cy", delegate(("bo", "Another circle here")), finish("ok"))
    await api.until(await api.task(ada), "completed")
    text = str([r["messages"] for r in brain.requests])
    assert text.count("already responsible for this work") >= 2
    listed = (await api("GET", "/tasks"))["counts"]
    assert listed["all"] == 1  # subtasks belong to their parent, not the main list
    assert all("ran out" not in str(r) for r in brain.requests)


async def test_two_subtasks_that_end_at_the_same_moment_wake_their_parent(
    api: Api, services: Services
) -> None:
    ada = await api.agent()
    await api("PATCH", f"/agents/{ada['id']}", {"paused": True})
    parent, *children = [(await api.task(ada, name))["id"] for name in ("Parent", "One", "Two")]
    async with services.tx() as tx:
        waiting = await tx.session.get_one(Task, parent)
        waiting.status = TaskStatus.WAITING_SUBTASKS
        tx.session.add(
            ToolCall(
                task_id=parent,
                name="delegate_tasks",
                status=CallStatus.WAITING,
                data={"subtasks": children},
            )
        )
        for child in children:
            (await tx.session.get_one(Task, child)).parent_id = parent
    both = asyncio.Barrier(2)

    async def end(child: str) -> None:
        async with services.tx() as tx:
            await settle(tx, await tx.session.get_one(Task, child), TaskStatus.COMPLETED)
            await tx.session.flush()
            if not services.db.is_sqlite:  # which has one writer at a time
                await both.wait()

    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        for child in children:
            group.create_task(end(child))
    assert (await api("GET", f"/tasks/{parent}"))["status"] == "queued"


async def test_delegating_cannot_be_used_to_gain_permissions(
    api: Api,
    brain: Brain,
    shop: Shop,
) -> None:
    ada = await api.agent("Ada", can_delegate=True, permission_level="read_only")
    bo = await api.agent("Bo", permission_level="autonomous")
    await give_tools(api, shop, bo, pre=True)
    brain.script("Ada", delegate(("bo", "Send the order now")), finish("Could not.", "blocked"))
    brain.script(
        "Bo",
        call("api_send_order", item="tea"),
        finish("Not allowed.", "blocked"),
        finish("x", "failed"),
    )
    task = await api.task(ada)
    detail: dict[str, Any] = {}
    async with asyncio.timeout(8):
        while not detail.get("subtasks") or detail["subtasks"][0]["status"] in (
            "queued",
            "running",
        ):
            detail = await api("GET", f"/tasks/{task['id']}")
            await asyncio.sleep(0.02)
    assert shop.seen == []
    [asked] = [r for r in brain.requests if r["messages"][0]["content"].startswith("You are Bo")][
        :1
    ]
    assert "api_send_order" not in str(asked["tools"])


async def test_stopping_the_parent_stops_everyone(api: Api, brain: Brain) -> None:
    ada = await api.agent("Ada", can_delegate=True)
    await api.agent("Bo")
    brain.script("Ada", delegate(("bo", "Something very slow")))
    brain.script("Bo", Reply(delay=30))
    task = await api.task(ada)
    detail = await api.until(task, "waiting_subtasks")
    child = detail["subtasks"][0]
    await api.until(child, "running")
    await api("POST", f"/tasks/{task['id']}/cancel")
    await api.until(child, "cancelled")
    await api.until(task, "cancelled")
