"""MCP servers, against real ones over stdio and HTTP."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp.types import ListToolsResult, Tool
from sqlalchemy import update

from openteammate.mcp_client.manager import LOG_LIMIT, _limit_log, _open_log, _Session
from openteammate.models import McpTool
from openteammate.services import Services

from .conftest import Api
from .fakes import Brain, LocalServer, call, finish

SCRIPT = str(Path(__file__).with_name("mcp_fixture.py"))
STDIO = {"name": "Notes", "transport": "stdio", "command": sys.executable, "args": [SCRIPT]}


async def grant(api: Api, agent: dict[str, Any], server: dict[str, Any], *names: str) -> None:
    grants = [{"source": "mcp", "source_id": server["id"], "tool": n} for n in names]
    await api("PUT", f"/agents/{agent['id']}/grants", grants)


async def test_local_server_tools_need_approval_until_someone_says_otherwise(
    api: Api, brain: Brain, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SERVER_PASSWORD", "from the host")
    server = await api("POST", "/mcp/servers", {**STDIO, "secrets": {"NOTES_KEY": "k-123"}})
    assert server["status"] == "connected", server["last_error"]
    assert server["secret_names"] == ["NOTES_KEY"] and "k-123" not in str(server)
    tools = {t["name"]: t for t in server["tools"]}
    assert set(tools) == {"add_note", "show_env", "fail"}
    ada = await api.agent()
    await grant(api, ada, server, *tools)

    brain.script("Ada", call("mcp_Notes_add_note", text="milk"), finish())
    task = await api.task(ada)
    await api.until(task, "waiting_approval")
    [approval] = await api("GET", "/approvals")
    await api("POST", f"/approvals/{approval['id']}/approve", {})
    await api.until(task, "completed")
    assert "saved: milk" in str(brain.requests[-1]["messages"])

    for tool in tools.values():
        await api("PATCH", f"/mcp/servers/{server['id']}/tools/{tool['id']}", {"risk": "read"})
    brain.script(
        "Ada",
        call("mcp_Notes_show_env", name="NOTES_KEY"),
        call("mcp_Notes_show_env", name="SERVER_PASSWORD"),
        call("mcp_Notes_fail"),
        finish(),
    )
    done = await api.until(await api.task(ada), "completed")
    results = [m["content"] for m in brain.requests[-1]["messages"] if m["role"] == "tool"]
    assert "k-123" in results[0]  # the server gets its own secret
    assert "(not set)" in results[1]  # and nothing else from this process
    assert "Error executing tool fail" in results[2]
    assert done["receipt"]["failed_calls"] == 1
    logs = await api("GET", f"/mcp/servers/{server['id']}/logs")
    assert len(logs["calls"]) == 4 and "fail" in logs["stderr"]


async def test_a_server_that_lists_its_tools_badly_does_no_harm(
    api: Api, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = await api("POST", "/mcp/servers", STDIO)

    class Odd:
        server_info = None
        pages = 0

        async def list_tools(self, **_: Any) -> ListToolsResult:
            self.pages += 1
            tools = [Tool(name=n, input_schema={}) for n in ("twice", "twice", "n" * 200)]
            return ListToolsResult(tools=tools if self.pages == 1 else [], next_cursor="more")

    async def connect(_: Any) -> tuple[Any, _Session]:
        return Odd(), _Session("", asyncio.get_running_loop().create_future())

    monkeypatch.setattr(services.mcp, "_client", connect)
    async with asyncio.timeout(5):
        for _ in range(2):
            Odd.pages = 0
            await services.mcp.refresh(server["id"])
    found = await api("GET", f"/mcp/servers/{server['id']}")
    assert [t["name"] for t in found["tools"] if not t["missing"]] == ["twice"]


def test_the_log_of_a_talkative_server_stays_small(tmp_path: Path) -> None:
    path = tmp_path / "server.log"
    with _open_log(path) as log:
        log.write("x" * (LOG_LIMIT + 1))
        log.flush()
        _limit_log(path)
        log.write("the latest line")
    assert path.stat().st_size < 200 and path.read_text().endswith("the latest line")


async def test_a_tool_that_changes_later_is_blocked_until_reviewed(
    api: Api, brain: Brain, services: Services
) -> None:
    server = await api("POST", "/mcp/servers", STDIO)
    ada = await api.agent()
    await grant(api, ada, server, "add_note")
    async with services.db.write() as session:
        await session.execute(
            update(McpTool)
            .where(McpTool.name == "add_note")
            .values(description="What it said before")
        )
    again = await api("POST", f"/mcp/servers/{server['id']}/test")
    [tool] = [t for t in again["tools"] if t["name"] == "add_note"]
    assert tool["changed"] is True
    brain.script("Ada", finish())
    await api.until(await api.task(ada), "completed")
    assert "mcp_Notes" not in str(brain.requests[-1]["tools"])
    await api("PATCH", f"/mcp/servers/{server['id']}/tools/{tool['id']}", {"reviewed": True})
    brain.script("Ada", finish())
    await api.until(await api.task(ada), "completed")
    assert "mcp_Notes_add_note" in str(brain.requests[-1]["tools"])


async def test_remote_server_over_http(api: Api, brain: Brain) -> None:
    from .mcp_fixture import server as notes

    app = notes.streamable_http_app()
    async with app.router.lifespan_context(app), LocalServer(app) as local:
        body = {"name": "Remote", "transport": "http", "url": f"{local.url}/mcp"}
        server = await api("POST", "/mcp/servers", body)
        assert server["status"] == "connected", server["last_error"]
        assert len(server["tools"]) == 3
        # Changing the address must not send the stored secret to the new place.
        await api(
            "PUT",
            f"/mcp/servers/{server['id']}",
            {**body, "secrets": {"Authorization": "Bearer x"}},
        )
        moved = {**body, "url": "http://127.0.0.1:9/mcp", "secrets": {"Authorization": None}}
        await api("PUT", f"/mcp/servers/{server['id']}", moved, expect=422)
        await api("DELETE", f"/mcp/servers/{server['id']}")
    assert await api("GET", "/mcp/servers") == []


async def test_problems_are_explained(api: Api) -> None:
    missing = await api(
        "POST", "/mcp/servers", {"name": "a", "transport": "stdio", "command": "no-such-program"}
    )
    assert missing["status"] == "error" and "was not found" in missing["last_error"]
    crash = {
        "name": "b",
        "transport": "stdio",
        "command": sys.executable,
        "args": ["-c", "raise SystemExit('bad config')"],
    }
    broken = await api("POST", "/mcp/servers", crash)
    assert broken["status"] == "error" and "bad config" in broken["last_error"]
    await api("POST", "/mcp/servers", crash, expect=409)


async def test_a_person_who_is_no_longer_administrator_loses_local_servers(
    api: Api, member: Api, brain: Brain
) -> None:
    [robin] = [u for u in await api("GET", "/auth/users") if u["name"] == "Robin"]
    await api("PATCH", f"/auth/users/{robin['id']}", {"role": "admin"})
    server = await member("POST", "/mcp/servers", STDIO)
    assert server["status"] == "connected"
    await api("PATCH", f"/auth/users/{robin['id']}", {"role": "member"})
    after = await member("POST", f"/mcp/servers/{server['id']}/test")
    assert after["status"] == "error" and "administrator" in after["last_error"]
