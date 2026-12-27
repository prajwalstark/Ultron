"""Nothing with outside effects happens without the right permission."""

from __future__ import annotations

import asyncio
import json

import pytest

from .conftest import Api
from .fakes import Brain, Shop, call, calls, finish, give_tools


async def test_assisted_teammate_waits_for_approval_and_then_acts_once(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_send_order", item="tea", count=2), finish("Ordered tea."))
    task = await api.task(ada)
    waiting = await api.until(task, "waiting_approval")
    assert shop.seen == []
    [approval] = await api("GET", "/approvals")
    assert approval["arguments"] == {"item": "tea", "count": 2}
    assert approval["task_id"] == task["id"]
    assert waiting["approvals"][0]["status"] == "pending"
    await api("POST", f"/approvals/{approval['id']}/approve", {})
    done = await api.until(task, "completed")
    assert shop.seen == [("POST", "/send_order/tea", {"count": 2}, "s3cret-value")]
    assert done["receipt"]["actions"][0]["status"] == "succeeded"
    second = await api("POST", f"/approvals/{approval['id']}/approve", {}, expect=409)
    assert "already approved" in second["detail"]
    assert len(shop.seen) == 1


async def test_edited_arguments_are_checked_and_used(api: Api, brain: Brain, shop: Shop) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_send_order", item="tea", count=200), finish("Ordered."))
    task = await api.task(ada)
    await api.until(task, "waiting_approval")
    [approval] = await api("GET", "/approvals")
    url = f"/approvals/{approval['id']}/approve"
    await api("POST", url, {"arguments": {"item": "tea", "count": "many"}}, expect=422)
    await api("POST", url, {"arguments": {"item": "tea", "url": "http://evil"}}, expect=422)
    await api("POST", url, {"arguments": {"item": "tea", "count": 1}})
    await api.until(task, "completed")
    assert shop.seen[0][2] == {"count": 1}
    [decided] = await api("GET", "/approvals?status=decided")
    assert decided["edited"] is True


async def test_rejection_reaches_the_model_and_nothing_is_sent(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_send_order", item="tea"), finish("Did not order.", "blocked"))
    task = await api.task(ada)
    await api.until(task, "waiting_approval")
    [approval] = await api("GET", "/approvals")
    await api("POST", f"/approvals/{approval['id']}/reject", {"note": "Too expensive"})
    await api.until(task, "needs_attention")
    assert shop.seen == []
    assert "Too expensive" in str(brain.requests[-1]["messages"])


@pytest.mark.parametrize(
    ("level", "pre", "tool", "pauses"),
    [
        ("assisted", False, "look_up", False),
        ("assisted", False, "save_note", True),
        ("assisted", True, "send_order", True),
        ("autonomous", False, "save_note", False),
        ("autonomous", False, "send_order", True),
        ("autonomous", True, "send_order", False),
        ("autonomous", True, "remove_order", True),
    ],
)
async def test_permission_levels(
    api: Api, brain: Brain, shop: Shop, level: str, pre: bool, tool: str, pauses: bool
) -> None:
    ada = await api.agent(permission_level=level)
    await give_tools(api, shop, ada, pre=pre)
    brain.script("Ada", call(f"api_{tool}", item="x"), finish())
    status = "waiting_approval" if pauses else "completed"
    await api.until(await api.task(ada), status)
    assert len(shop.seen) == (0 if pauses else 1)


async def test_read_only_teammate_never_sees_changing_tools(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent(permission_level="read_only", toolsets=["files", "shell"])
    await give_tools(api, shop, ada, pre=True)
    brain.script(
        "Ada",
        call("api_send_order", item="x"),
        call("run_command", command="ls"),
        finish("Sent."),  # questioned, because nothing was sent
        finish("I may only read, so nothing was sent."),
    )
    await api.until(await api.task(ada), "completed")
    offered = {t["function"]["name"] for t in brain.requests[0]["tools"]}
    assert "api_look_up" in offered
    assert not offered & {
        "api_save_note",
        "api_send_order",
        "api_remove_order",
        "write_file",
        "run_command",
    }
    assert shop.seen == []


async def test_several_requests_in_one_turn_are_reviewed_together_and_run_in_order(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script(
        "Ada",
        calls(
            ("api_save_note", {"item": "1"}),
            ("api_look_up", {"item": "2"}),
            ("api_send_order", {"item": "3"}),
        ),
        finish(),
    )
    task = await api.task(ada)
    await api.until(task, "waiting_approval")
    first, second = await api("GET", "/approvals")
    await api("POST", f"/approvals/{second['id']}/approve", {})
    await asyncio.sleep(0.3)
    assert shop.seen == []  # the first one is still undecided
    await api("POST", f"/approvals/{first['id']}/approve", {})
    await api.until(task, "completed")
    assert [s[1] for s in shop.seen] == ["/save_note/1", "/look_up/2", "/send_order/3"]


async def test_outside_content_is_fenced_and_flagged(api: Api, brain: Brain, shop: Shop) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_look_up", item="x"), call("api_send_order", item="y"), finish())
    task = await api.task(ada)
    detail = await api.until(task, "waiting_approval")
    assert detail["saw_untrusted"] is True
    result = brain.requests[1]["messages"][-1]["content"]
    assert result.startswith("<outside-content")
    [approval] = await api("GET", "/approvals")
    assert "outside content" in approval["reason"]


async def test_credentials_never_reach_the_model_or_the_browser(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_look_up", item="x"), finish())
    task = await api.task(ada)
    await api.until(task, "completed")
    assert shop.seen[0][3] == "s3cret-value"
    everything = [brain.requests]
    for path in (
        "/rest-tools",
        "/tools",
        "/integrations",
        "/activity",
        f"/tasks/{task['id']}/timeline",
        "/mcp/servers",
        "/providers",
    ):
        everything.append(await api("GET", path))
    assert "s3cret-value" not in json.dumps(everything)


async def test_removing_a_tool_while_waiting_blocks_the_action(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_send_order", item="tea"), finish("Could not.", "blocked"))
    task = await api.task(ada)
    await api.until(task, "waiting_approval")
    [approval] = await api("GET", "/approvals")
    await api("PUT", f"/agents/{ada['id']}/grants", [])
    await api("POST", f"/approvals/{approval['id']}/approve", {})
    await api.until(task, "needs_attention")
    assert shop.seen == []


async def test_stopping_a_task_withdraws_its_requests(api: Api, brain: Brain, shop: Shop) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_send_order", item="tea"), finish())
    task = await api.task(ada)
    await api.until(task, "waiting_approval")
    [approval] = await api("GET", "/approvals")
    await api("POST", f"/tasks/{task['id']}/cancel")
    assert await api("GET", "/approvals") == []
    await api("POST", f"/approvals/{approval['id']}/approve", {}, expect=409)
    await api("POST", f"/tasks/{task['id']}/resume", {})
    await api.until(task, "waiting_approval")
    [again] = await api("GET", "/approvals")
    assert again["id"] != approval["id"]
    assert shop.seen == []


async def test_api_tokens_cannot_approve(api: Api, brain: Brain, shop: Shop) -> None:
    ada = await api.agent()
    await give_tools(api, shop, ada)
    brain.script("Ada", call("api_send_order", item="tea"), finish())
    await api.until(await api.task(ada), "waiting_approval")
    [approval] = await api("GET", "/approvals")
    token = (await api("POST", "/auth/tokens", {"label": "ci"}))["token"]
    api.http.cookies.clear()
    api.http.headers["Authorization"] = f"Bearer {token}"
    refused = await api("POST", f"/approvals/{approval['id']}/approve", {}, expect=403)
    assert "token" in refused["detail"]
    assert shop.seen == []
