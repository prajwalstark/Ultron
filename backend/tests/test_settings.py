"""Models, projects and memory, as a person manages them."""

from __future__ import annotations

import asyncio
import io
import subprocess
import zipfile
from pathlib import Path

from openteammate.services import Services

from .conftest import Api
from .fakes import Brain, call, finish, say

# --- Models -----------------------------------------------------------------------------------


async def test_a_model_test_says_whether_the_model_can_use_tools(api: Api, brain: Brain) -> None:
    [provider] = await api("GET", "/providers")
    test = f"/providers/{provider['id']}/test"
    brain.script("?", call("get_time", city="Paris"), say("It is noon."))
    assert (await api("POST", test, {"model": "fake:1b"}))["used_tool"] is True
    answer = await api("POST", test, {"model": "fake:1b"})
    assert answer["used_tool"] is False and answer["reply"] == "It is noon."
    problem = await api("POST", test, {"model": "fake:1b"}, expect=502)
    assert "script is empty" in problem["detail"]


async def test_a_model_download_reports_its_result(api: Api, brain: Brain) -> None:
    other = await api("POST", "/providers", {"name": "B", "kind": "ollama", "base_url": brain.url})
    pulls = f"/providers/{other['id']}/pulls"

    async def result(model: str) -> dict[str, object]:
        assert (await api("POST", pulls, {"model": model}, expect=202))["done"] is False
        async with asyncio.timeout(5):
            while True:
                found = next(p for p in await api("GET", pulls) if p["model"] == model)
                if found["done"]:
                    return dict(found)
                await asyncio.sleep(0.02)

    failed = await result("missing")
    assert "no such model" in str(failed["error"])
    done = await result("new:1b")
    assert done["error"] == "" and done["completed"] == done["total"] == 100
    models = await api("GET", f"/providers/{other['id']}/models")
    assert "new:1b" in [m["name"] for m in models["models"]]
    rows = {p["name"]: p for p in await api("GET", "/providers")}
    assert rows["B"]["default_model"] == "new:1b", "the first download becomes the model in use"
    assert rows["Fake"]["default_model"] == "fake:1b"


async def test_models_that_run_on_this_machine_are_found(
    api: Api, brain: Brain, services: Services
) -> None:
    services.settings.ollama_url = brain.url
    [found] = [d for d in await api("POST", "/providers/detect") if d["base_url"] == brain.url]
    assert found["models"] == ["fake:1b"] and found["already_added"] is True


async def test_removing_the_default_provider_leaves_another_default(api: Api, brain: Brain) -> None:
    [first] = await api("GET", "/providers")
    second = await api("POST", "/providers", {"name": "B", "kind": "ollama", "base_url": brain.url})
    assert first["is_default"] and not second["is_default"]
    await api("DELETE", f"/providers/{first['id']}")
    [left] = await api("GET", "/providers")
    assert left["name"] == "B" and left["is_default"]


# --- Projects ---------------------------------------------------------------------------------


def _git(where: Path, *args: str) -> str:
    who = ["-c", "user.name=Kim", "-c", "user.email=kim@example.com"]
    done = subprocess.run(
        ["git", "-C", str(where), *who, *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


async def test_code_work_ends_on_its_own_branch(api: Api, brain: Brain, tmp_path: Path) -> None:
    source, origin = tmp_path / "source", tmp_path / "origin.git"
    source.mkdir()
    _git(source, "init", "--quiet", "--initial-branch", "trunk")
    (source / "readme.md").write_text("old\n")
    _git(source, "add", ".")
    _git(source, "commit", "--quiet", "-m", "start")
    _git(tmp_path, "clone", "--quiet", "--bare", str(source), str(origin))
    before = _git(origin, "rev-parse", "trunk")

    project = await api("POST", "/projects", {"name": "Site", "repo_url": f"file://{origin}"})
    checked = await api("POST", f"/projects/{project['id']}/test")
    assert checked["default_branch"] == "trunk"

    ada = await api.agent(toolsets=["files", "git"], permission_level="assisted")
    brain.script(
        "Ada",
        call("read_file", path="readme.md"),
        call("write_file", path="readme.md", content="new\n"),
        call("git_commit", message="Update the readme"),
        call("git_push"),
        finish("Pushed."),
    )
    task = await api.task(ada, project_id=project["id"])
    await api.until(task, "waiting_approval")
    assert _git(origin, "branch", "--format", "%(refname:short)") == "trunk", "nothing pushed yet"
    diff = await api("GET", f"/tasks/{task['id']}/diff")
    assert "-old" in diff["diff"] and "+new" in diff["diff"]
    [approval] = await api("GET", "/approvals")
    assert approval["tool"] == "git_push"
    await api("POST", f"/approvals/{approval['id']}/approve", {})
    await api.until(task, "completed")

    [branch] = [
        b
        for b in _git(origin, "branch", "--format", "%(refname:short)").splitlines()
        if b != "trunk"
    ]
    assert branch.startswith("openteammate/")
    assert _git(origin, "show", f"{branch}:readme.md") == "new"
    assert _git(origin, "rev-parse", "trunk") == before


async def test_repository_addresses_are_checked(api: Api) -> None:
    for url in ("ssh://git@example.com/x", "https://kim:pw@example.com/x", "ext::sh -c id", "--x"):
        problem = await api("POST", "/projects", {"name": "x", "repo_url": url}, expect=422)
        assert problem["errors"]["repo_url"]
    await api("POST", "/projects", {"name": "x", "default_branch": "--upload-pack=x"}, expect=422)
    empty = await api("POST", "/projects", {"name": "Notes only"})
    await api("POST", f"/projects/{empty['id']}/test", expect=409)


# --- Memory -----------------------------------------------------------------------------------


async def test_memory_can_be_read_changed_exported_and_cleared(api: Api) -> None:
    ada = await api.agent()
    path = f"/memory/MEMORY.md/{ada['id']}"
    fresh = await api("GET", path)
    saved = await api(
        "PUT", path, {"content": "# Memory\n- likes tea\n", "version": fresh["version"]}
    )
    assert saved["version"] != fresh["version"]
    late = await api("PUT", path, {"content": "mine", "version": fresh["version"]}, expect=409)
    assert "changed" in late["detail"]
    assert "likes tea" in (await api("GET", path))["content"]

    export = await api.http.get("/api/memory/export")
    with zipfile.ZipFile(io.BytesIO(export.content)) as archive:
        [name] = [n for n in archive.namelist() if n.startswith("Ada") and "MEMORY" in n]
        assert b"likes tea" in archive.read(name)

    assert (await api("DELETE", path))["content"] == fresh["content"]


async def test_a_teammate_uses_what_it_remembered(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    brain.script(
        "Ada",
        call("remember", note="Kim prefers short emails", about="user"),
        finish("Noted."),
        finish("Done."),
    )
    await api.until(await api.task(ada), "completed")
    await api.until(await api.task(ada), "completed")
    assert "Kim prefers short emails" in brain.requests[-1]["messages"][0]["content"]


async def test_the_same_name_at_the_same_moment_is_not_a_server_error(api: Api) -> None:
    body = {"name": "shop", "description": "Look something up", "url": "https://example.com/"}
    async with asyncio.TaskGroup() as group:
        tools = [group.create_task(api.http.post("/api/rest-tools", json=body)) for _ in range(6)]
        ada = {"name": "Ada", "role": "Engineer"}
        agents = [group.create_task(api.http.post("/api/agents", json=ada)) for _ in range(6)]
    assert sorted({r.result().status_code for r in tools}) == [201, 409]
    assert {r.result().status_code for r in agents} <= {201, 409}
