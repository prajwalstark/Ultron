"""The agent loop: planning, tools, honest completion, failures and limits."""

from __future__ import annotations

import asyncio
from typing import Any

from .conftest import Api
from .fakes import Brain, Reply, Shop, call, calls, finish, give_tools, say


async def test_task_uses_tools_and_finishes_with_a_receipt(api: Api, brain: Brain) -> None:
    ada = await api.agent(toolsets=["files"])
    brain.script(
        "Ada",
        call("update_plan", steps=[{"title": "Write the file", "status": "in_progress"}]),
        calls(
            ("write_file", {"path": "notes.md", "content": "hello\n"}),
            ("update_plan", {"steps": [{"title": "Write the file", "status": "done"}]}),
        ),
        finish("Wrote notes.md."),
    )
    done = await api.until(await api.task(ada, "Write a file"), "completed")
    assert done["result"] == "Wrote notes.md."
    assert done["progress"] == 100
    assert done["receipt"]["files_changed"] == ["notes.md"]
    assert done["steps_used"] == 3
    timeline = await api("GET", f"/tasks/{done['id']}/timeline")
    assert [i["tool"]["name"] for i in timeline if i["kind"] == "tool"] == [
        "update_plan",
        "write_file",
        "update_plan",
        "finish_task",
    ]
    files = await api("GET", f"/tasks/{done['id']}/files")
    assert files == [{"path": "notes.md", "size": 6}]
    download = await api.http.get(f"/api/tasks/{done['id']}/files/download?path=notes.md")
    assert download.content == b"hello\n"
    assert download.headers["content-disposition"].startswith("attachment")


async def test_workspace_downloads_cannot_leave_the_workspace(
    api: Api, brain: Brain, services: Any
) -> None:
    ada = await api.agent(toolsets=["files"])
    brain.script("Ada", call("write_file", path="a/b.txt", content="x"), finish())
    done = await api.until(await api.task(ada), "completed")
    root = services.workspaces.path(f"task-{done['id']}")
    assert root.is_dir()
    (root / "link").symlink_to("/etc/passwd")
    (root / "folder").symlink_to("/etc")
    assert await api("GET", f"/tasks/{done['id']}/files") == [{"path": "a/b.txt", "size": 1}]
    for path in ("link", "folder/passwd", "../../secret.key", "/etc/passwd", "a", "nope"):
        response = await api.http.get(
            f"/api/tasks/{done['id']}/files/download", params={"path": path}
        )
        assert response.status_code == 404, path


async def test_completion_is_questioned_once_when_an_outside_action_never_worked(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent(permission_level="autonomous")
    await give_tools(api, shop, ada)
    shop.status = 500
    brain.script(
        "Ada",
        call("api_save_note", item="hi"),
        finish("The note is saved."),
        finish("The note could not be saved."),
    )
    done = await api.until(await api.task(ada), "completed")
    assert done["result"] == "The note could not be saved."
    assert "api_save_note" in brain.requests[2]["messages"][-1]["content"]
    assert done["receipt"]["actions"][0]["status"] == "failed"


async def test_completion_is_accepted_when_a_failed_action_worked_later(
    api: Api, brain: Brain, shop: Shop
) -> None:
    ada = await api.agent(permission_level="autonomous")
    await give_tools(api, shop, ada)
    brain.script(
        "Ada",
        call("save_note", item="hi"),  # not the tool's real name
        call("api_save_note", item="hi"),
        finish("The note is saved."),
    )
    done = await api.until(await api.task(ada), "completed")
    assert done["result"] == "The note is saved."


async def test_completion_is_refused_while_plan_steps_are_open(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    brain.script(
        "Ada",
        call("update_plan", steps=[{"title": "First", "status": "done"}, {"title": "Second"}]),
        finish("Everything is done!"),
        call(
            "update_plan",
            steps=[{"title": "First", "status": "done"}, {"title": "Second", "status": "done"}],
        ),
        finish("Now it is."),
    )
    done = await api.until(await api.task(ada), "completed")
    assert done["result"] == "Now it is."
    refused = brain.requests[2]["messages"][-1]["content"]
    assert "Second" in refused


async def test_a_model_that_only_talks_does_not_count_as_finished(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    brain.script("Ada", say("I have finished."), say("Really, it is done."), say("Done."))
    stopped = await api.until(await api.task(ada), "needs_attention")
    assert "without confirming" in stopped["status_reason"]
    assert stopped["result"] == "Done."


async def test_blocked_outcome_needs_attention_and_can_be_resumed(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    brain.script("Ada", finish("I need the address.", "blocked"), finish("Sent to Oslo."))
    task = await api.task(ada)
    await api.until(task, "needs_attention")
    await api("POST", f"/tasks/{task['id']}/resume", {"message": "It is Oslo"})
    done = await api.until(task, "completed")
    assert done["result"] == "Sent to Oslo."
    assert "It is Oslo" in str(brain.requests[-1]["messages"])


async def test_question_waits_for_the_answer(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    brain.script("Ada", call("ask_user", question="Which city?"), finish("Booked Rome."))
    task = await api.task(ada)
    waiting = await api.until(task, "needs_attention")
    assert waiting["question"] == "Which city?"
    await api("POST", f"/tasks/{task['id']}/resume", {"message": "Rome"})
    await api.until(task, "completed")
    assert "The user answered: Rome" in str(brain.requests[-1]["messages"])


async def test_unknown_tools_and_bad_arguments_go_back_to_the_model(api: Api, brain: Brain) -> None:
    ada = await api.agent(toolsets=["files"])
    brain.script(
        "Ada",
        call("launch_rocket"),
        call("read_file", start_line="soon"),
        finish("Launched."),  # questioned, because the launch never worked
        finish("Gave up on the rocket."),
    )
    done = await api.until(await api.task(ada), "completed")
    sent = brain.requests[2]["messages"]
    assert "There is no tool 'launch_rocket'" in str(sent)
    assert "path" in sent[-1]["content"]
    assert done["receipt"]["failed_calls"] == 3
    assert done["result"] == "Gave up on the rocket."


async def test_repeating_the_same_call_is_stopped(api: Api, brain: Brain) -> None:
    ada = await api.agent(toolsets=["files"])
    brain.script("Ada", *[call("read_file", path="missing.txt")] * 4, finish("Not there."))
    await api.until(await api.task(ada), "completed")
    assert "several times" in brain.requests[-1]["messages"][-1]["content"]


async def test_step_limit_pauses_and_continue_allows_another_round(api: Api, brain: Brain) -> None:
    ada = await api.agent(toolsets=["files"], max_steps=2)
    brain.script(
        "Ada", *[call("list_files", path=".", depth=i + 1) for i in range(3)], finish("Listed.")
    )
    task = await api.task(ada)
    stopped = await api.until(task, "needs_attention")
    assert "limit of 2 steps" in stopped["status_reason"]
    await api("POST", f"/tasks/{task['id']}/resume", {})
    await api.until(task, "completed")


async def test_server_errors_are_retried_and_configuration_errors_are_not(
    api: Api, brain: Brain
) -> None:
    ada = await api.agent()
    brain.script("Ada", Reply(status=503), finish("Second try worked."))
    done = await api.until(await api.task(ada), "completed")
    assert done["result"] == "Second try worked."
    brain.script("Ada", Reply(status=404))
    failed = await api.until(await api.task(ada), "needs_attention")
    assert "not installed" in failed["status_reason"]


async def test_cancel_stops_a_running_model_call(api: Api, brain: Brain, services: Any) -> None:
    ada = await api.agent()
    brain.script("Ada", Reply(text="slow", delay=30))
    task = await api.task(ada)
    await api.until(task, "running")
    await api("POST", f"/tasks/{task['id']}/cancel")
    stopped = await api.until(task, "cancelled")
    assert stopped["finished_at"]
    again = await api("POST", f"/tasks/{task['id']}/cancel", expect=409)
    assert "already" in again["detail"].lower() or "finished" in again["detail"].lower()


async def test_agents_respect_their_parallel_limit(api: Api, brain: Brain) -> None:
    ada = await api.agent(max_parallel=1)
    brain.script("Ada", Reply(calls=finish("One").calls, delay=0.3), finish("Two"))
    first, second = await api.task(ada), await api.task(ada)
    await api.until(first, "running")
    assert (await api("GET", f"/tasks/{second['id']}"))["status"] == "queued"
    await api.until(first, "completed")
    await api.until(second, "completed")


async def test_paused_teammates_do_not_start_work(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    await api("PATCH", f"/agents/{ada['id']}", {"paused": True})
    task = await api.task(ada)
    await asyncio.sleep(0.2)
    assert (await api("GET", f"/tasks/{task['id']}"))["status"] == "queued"
    brain.script("Ada", finish())
    await api("PATCH", f"/agents/{ada['id']}", {"paused": False})
    await api.until(task, "completed")


async def test_openai_compatible_servers_work_the_same(api: Api, brain: Brain) -> None:
    provider = await api(
        "POST",
        "/providers",
        {
            "name": "Local",
            "kind": "openai_compatible",
            "base_url": f"{brain.url}/v1",
            "api_key": "k",
            "default_model": "fake:1b",
        },
    )
    ada = await api.agent(toolsets=["files"], provider_id=provider["id"])
    brain.script("Ada", call("write_file", path="a.txt", content="x"), finish("Wrote a.txt"))
    done = await api.until(await api.task(ada), "completed")
    assert done["receipt"]["files_changed"] == ["a.txt"]
    assert done["tokens_in"] == 20


async def test_models_without_tool_support_use_the_text_protocol(api: Api, brain: Brain) -> None:
    brain.capabilities = ["completion"]
    ada = await api.agent()
    brain.script(
        "Ada",
        say(
            '```tool\n{"name": "finish_task", "arguments": {"outcome": "completed", "report": "Text works."}}\n```'
        ),
    )
    done = await api.until(await api.task(ada), "completed")
    assert done["result"] == "Text works."
    assert "tools" not in brain.requests[-1]
