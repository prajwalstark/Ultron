"""Signing in, sessions, tokens, request forgery, and keeping people's data apart."""

from __future__ import annotations

from typing import Any

import pytest

from openteammate.services import Services

from .conftest import ORIGIN, OWNER, Api
from .fakes import Brain, finish


async def test_setup_works_once_and_then_requires_signing_in(anonymous: Api) -> None:
    state = await anonymous("GET", "/auth/state")
    assert state["setup_required"] and not state["setup_code_required"]
    await anonymous("GET", "/agents", expect=401)
    await anonymous("POST", "/auth/setup", OWNER)
    assert (await anonymous("GET", "/auth/state"))["user"]["role"] == "admin"
    await anonymous("POST", "/auth/setup", {**OWNER, "email": "x@example.com"}, expect=409)


@pytest.mark.parametrize("options", [{"public_url": "https://team.example.com"}])
async def test_public_servers_need_the_setup_code_and_use_secure_cookies(app: Any) -> None:
    api = Api(app, base="https://team.example.com")
    assert (await api("GET", "/auth/state"))["setup_code_required"]
    await api("POST", "/auth/setup", OWNER, expect=403)
    await api("POST", "/auth/setup", {**OWNER, "setup_code": app.state.setup_code})
    [cookie] = [c for c in api.http.cookies.jar if c.name == "openteammate_session"]
    assert cookie.secure
    assert cookie.has_nonstandard_attr("HttpOnly")
    page = await api.http.get("/api/auth/state")
    assert "max-age" in page.headers["strict-transport-security"]
    await api.http.aclose()


async def test_wrong_passwords_are_refused_and_slowed_down(api: Api, app: Any) -> None:
    other = Api(app)
    for _ in range(8):
        reply = await other(
            "POST", "/auth/login", {"email": OWNER["email"], "password": "nope"}, expect=401
        )
    unknown = await other(
        "POST", "/auth/login", {"email": "a@b.co", "password": "nope"}, expect=401
    )
    assert unknown["detail"] == reply["detail"]  # does not reveal which accounts exist
    await other(
        "POST", "/auth/login", {"email": OWNER["email"], "password": OWNER["password"]}, expect=429
    )
    await other.http.aclose()


async def test_changing_the_password_ends_other_sessions(api: Api, app: Any) -> None:
    other = Api(app)
    await other("POST", "/auth/login", {"email": OWNER["email"], "password": OWNER["password"]})
    await other("GET", "/agents")
    new = "a completely new password"
    await api(
        "POST", "/auth/password", {"current_password": "wrong", "new_password": new}, expect=400
    )
    await api(
        "POST", "/auth/password", {"current_password": OWNER["password"], "new_password": new}
    )
    await other("GET", "/agents", expect=401)
    await api("GET", "/agents")
    await other.http.aclose()


async def test_requests_from_other_sites_are_refused(api: Api) -> None:
    body = {"name": "Eve"}
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}):
        response = await api.http.post("/api/agents", json=body, headers=headers)
        assert response.status_code == 403
    del api.http.headers["X-OpenTeammate"]
    assert (await api.http.post("/api/agents", json=body)).status_code == 403


async def test_tokens_are_limited_to_work_and_expire_with_revocation(api: Api) -> None:
    token = await api("POST", "/auth/tokens", {"label": "script", "days": 1})
    cookie = api.http.cookies
    api.http.cookies = {}  # type: ignore[assignment]
    bearer = {"Authorization": f"Bearer {token['token']}"}
    for name in ("X-OpenTeammate", "Origin"):
        api.http.headers.pop(name)
    get = await api.http.get("/api/agents", headers=bearer)
    assert get.status_code == 200
    assert (
        await api.http.post("/api/agents", json={"name": "Z"}, headers=bearer)
    ).status_code == 403
    assert (
        await api.http.post("/api/auth/tokens", json={"label": "z"}, headers=bearer)
    ).status_code == 403
    # A session cookie is not a bearer token, and the other way round.
    raw = cookie["openteammate_session"]
    assert (
        await api.http.get("/api/agents", headers={"Authorization": f"Bearer {raw}"})
    ).status_code == 401
    swapped = {"Cookie": f"openteammate_session={token['token']}"}
    assert (await api.http.get("/api/agents", headers=swapped)).status_code == 401
    api.http.headers.update({"X-OpenTeammate": "1", "Origin": ORIGIN})
    api.http.cookies = cookie
    await api("DELETE", f"/auth/sessions/{token['id']}")
    api.http.cookies = {}  # type: ignore[assignment]
    assert (await api.http.get("/api/agents", headers=bearer)).status_code == 401


async def test_nobody_can_reach_another_persons_data(
    api: Api, member: Api, brain: Brain, services: Services
) -> None:
    """Every kind of row, through every way to name it. Others' rows look like they do not exist."""
    ada = await api.agent()
    brain.script("Ada", finish("Private result"))
    task = await api.task(ada, "Private work")
    await api.until(task, "completed")
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    project = await api("POST", "/projects", {"name": "Secret"})
    rest = await api(
        "POST",
        "/rest-tools",
        {
            "name": "tool",
            "description": "A test tool",
            "url": "https://example.com/x",
            "risk": "read",
        },
    )
    hook = await api(
        "POST",
        "/automations",
        {"name": "H", "kind": "webhook", "prompt": "go", "agent_id": ada["id"]},
    )
    [provider] = await api("GET", "/providers")
    [mine] = [s for s in await api("GET", "/auth/sessions") if s["current"]]
    owner_id = (await api("GET", "/auth/state"))["user"]["id"]

    hidden = [
        ("GET", f"/agents/{ada['id']}", None), ("PATCH", f"/agents/{ada['id']}", {"paused": True}),
        ("DELETE", f"/agents/{ada['id']}", None), ("GET", f"/agents/{ada['id']}/grants", None),
        ("PUT", f"/agents/{ada['id']}/grants", []),
        ("GET", f"/tasks/{task['id']}", None), ("GET", f"/tasks/{task['id']}/timeline", None),
        ("GET", f"/tasks/{task['id']}/diff", None), ("GET", f"/tasks/{task['id']}/files", None),
        ("GET", f"/tasks/{task['id']}/files/download?path=x", None),
        ("POST", f"/tasks/{task['id']}/cancel", None), ("POST", f"/tasks/{task['id']}/resume", {}),
        ("PATCH", f"/tasks/{task['id']}", {"title": "x"}), ("DELETE", f"/tasks/{task['id']}", None),
        ("POST", f"/tasks/{task['id']}/complete", None),
        ("GET", f"/conversations/{talk['id']}", None), ("GET", f"/conversations/{talk['id']}/messages", None),
        ("POST", f"/conversations/{talk['id']}/messages", {"content": "hi"}),
        ("PATCH", f"/conversations/{talk['id']}", {"title": "x"}), ("DELETE", f"/conversations/{talk['id']}", None),
        ("PUT", f"/projects/{project['id']}", {"name": "x"}), ("DELETE", f"/projects/{project['id']}", None),
        ("POST", f"/projects/{project['id']}/test", None),
        ("DELETE", f"/rest-tools/{rest['id']}", None), ("POST", f"/rest-tools/{rest['id']}/test", {}),
        ("PATCH", f"/automations/{hook['id']}", {"name": "x"}), ("DELETE", f"/automations/{hook['id']}", None),
        ("POST", f"/automations/{hook['id']}/run", None), ("POST", f"/automations/{hook['id']}/secret", None),
        ("GET", f"/automations/{hook['id']}/runs", None),
        ("DELETE", f"/providers/{provider['id']}", None),
        ("POST", f"/providers/{provider['id']}/pulls", {"model": "x"}),
        ("DELETE", f"/auth/sessions/{mine['id']}", None),
        ("GET", f"/memory/SOUL.md/{ada['id']}", None), ("PUT", f"/memory/MEMORY.md/{ada['id']}", {"content": "x"}),
        ("GET", f"/memory/PROJECT.md/{project['id']}", None), ("GET", f"/memory/USER.md/{owner_id}", None),
        ("DELETE", f"/memory/USER.md/{owner_id}", None),
        # Naming someone else's row inside your own.
        ("POST", "/conversations", {"agent_ids": [ada["id"]]}),
        ("POST", "/tasks", {"agent_id": ada["id"], "description": "x"}),
        ("POST", "/automations", {"name": "x", "kind": "webhook", "prompt": "x", "agent_id": ada["id"]}),
    ]  # fmt: skip
    for method, path, body in hidden:
        await member(method, path, body, expect=404)

    for path in (
        "/agents",
        "/conversations",
        "/projects",
        "/rest-tools",
        "/automations",
        "/mcp/servers",
        "/activity",
        "/notifications",
        "/approvals",
    ):
        rows = await member("GET", path)
        assert (
            "Private" not in str(rows) and ada["id"] not in str(rows) and "Secret" not in str(rows)
        ), path
    assert (await member("GET", "/tasks"))["counts"]["all"] == 0
    assert (await member("GET", "/overview"))["agents"] == []
    # The shared model is visible, but its owner's settings cannot be changed.
    [shared] = await member("GET", "/providers")
    assert shared["mine"] is False
    assert (await api("GET", f"/agents/{ada['id']}"))["paused"] is False


async def test_members_cannot_use_administrator_powers(api: Api, member: Api, brain: Brain) -> None:
    refused = [
        ("GET", "/auth/users", None),
        ("POST", "/auth/users", {**OWNER, "email": "n@example.com"}),
        ("PUT", "/integrations/github/oauth-app", {"client_id": "a", "client_secret": "b"}),
        ("POST", "/providers/detect", None),
        ("POST", "/mcp/servers", {"name": "x", "transport": "stdio", "command": "id"}),
        (
            "POST",
            "/providers",
            {"name": "x", "kind": "ollama", "base_url": "https://example.com", "shared": True},
        ),
    ]
    for method, path, body in refused:
        await member(method, path, body, expect=403)
    for url in (
        "http://127.0.0.1:1",
        "http://localhost:1",
        "http://169.254.169.254/x",
        "http://10.0.0.1",
    ):
        await member(
            "POST", "/mcp/servers", {"name": "x", "transport": "http", "url": url}, expect=422
        )
    await member("POST", "/projects", {"name": "x", "repo_url": "file:///etc"}, expect=422)
    await member(
        "POST", "/projects", {"name": "x", "repo_url": "https://127.0.0.1/x.git"}, expect=422
    )
    # Their own model provider cannot reach the server's network either.
    own = await member("POST", "/providers", {"name": "x", "kind": "ollama", "base_url": brain.url})
    models = await member("GET", f"/providers/{own['id']}/models")
    assert models["models"] == [] and models["error"]


async def test_deactivating_someone_signs_them_out_and_stops_their_work(
    api: Api, member: Api, brain: Brain
) -> None:
    rob = await member.agent("Rob")
    await member("PATCH", f"/agents/{rob['id']}", {"paused": True})
    task = await member.task(rob)
    [person] = [u for u in await api("GET", "/auth/users") if u["name"] == "Robin"]
    await api("PATCH", f"/auth/users/{person['id']}", {"is_active": False})
    await member("GET", "/agents", expect=401)
    await member(
        "POST",
        "/auth/login",
        {"email": "robin@example.com", "password": "another long password"},
        expect=401,
    )
    await api("PATCH", f"/auth/users/{person['id']}", {"is_active": True})
    await member(
        "POST", "/auth/login", {"email": "robin@example.com", "password": "another long password"}
    )
    brain.script("Rob", finish())
    await member("PATCH", f"/agents/{rob['id']}", {"paused": False})
    await member.until(task, "completed")


async def test_errors_have_one_shape_and_responses_carry_security_headers(api: Api) -> None:
    response = await api.http.post("/api/agents", json={"name": "", "colour": "red"})
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    assert set(response.json()["errors"]) == {"name", "colour"}
    missing = await api.http.get("/api/nothing/here")
    assert missing.status_code == 404 and missing.json()["detail"]
    assert "script-src 'self'" in missing.headers["content-security-policy"]
    assert missing.headers["cache-control"] == "no-store"
    big = await api.http.post("/api/agents", content=b"x" * 3_100_000)
    assert big.status_code == 413
