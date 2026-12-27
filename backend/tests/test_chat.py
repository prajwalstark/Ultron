"""Conversations: answers, mentions, attachments, streaming and interruption."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from openteammate.models import Task
from openteammate.runtime.engine import TaskRun, _Stream
from openteammate.services import Services

from .conftest import Api
from .fakes import Brain, Reply, call, say


async def answer(
    api: Api, conversation: dict[str, Any], *, status: str = "complete"
) -> dict[str, Any]:
    async with asyncio.timeout(8):
        while True:
            page = await api("GET", f"/conversations/{conversation['id']}/messages")
            last: dict[str, Any] = page["messages"][-1]
            if last["status"] == status:
                return last
            await asyncio.sleep(0.02)


async def send(
    api: Api, conversation: dict[str, Any], content: str, **extra: Any
) -> dict[str, Any]:
    result: dict[str, Any] = await api(
        "POST", f"/conversations/{conversation['id']}/messages", {"content": content, **extra}
    )
    return result


async def test_answers_with_tool_activity_and_remembers_the_conversation(
    api: Api, brain: Brain
) -> None:
    ada = await api.agent(toolsets=["files"])
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    brain.script(
        "Ada", call("write_file", path="x.txt", content="1"), say("Saved it.", thinking="Hmm.")
    )
    await send(api, talk, "Save a file please")
    reply = await answer(api, talk)
    assert reply["content"] == "Saved it."
    assert [s["name"] for s in reply["steps"]] == ["write_file"]
    assert reply["thinking"] == "Hmm."
    brain.script("Ada", say("You asked for a file."))
    await send(api, talk, "What did I ask?")
    await answer(api, talk)
    contents = [m["content"] for m in brain.requests[-1]["messages"]]
    assert contents[-3:] == ["Save a file please", "Saved it.", "What did I ask?"]
    [listed] = await api("GET", "/conversations")
    assert listed["title"] == "Save a file please"
    assert listed["last_message"] == "You asked for a file."
    assert [c["id"] for c in await api("GET", "/conversations?q=asked for")] == [talk["id"]]


async def test_mentions_choose_who_answers_and_can_add_people(api: Api, brain: Brain) -> None:
    ada, bo, cy = await api.agent("Ada"), await api.agent("Bo Li"), await api.agent("Cy")
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"], bo["id"]]})
    assert talk["kind"] == "group"
    brain.script("Bo Li", say("Bo here."))
    page = await send(api, talk, "Hello @bo-li")
    assert [m["agent_id"] for m in page["messages"]] == [None, bo["id"]]
    await answer(api, talk)
    brain.script("Ada", say("Ada here."))
    brain.script("Bo Li", say("Bo again."))
    page = await send(api, talk, "@all hello")
    assert len(page["messages"]) == 3
    brain.script("Cy", say("Cy here."))
    await send(api, talk, "@Cy welcome, mail me at a@cy")
    await answer(api, talk)
    assert (await api("GET", f"/conversations/{talk['id']}"))["agent_ids"] == [
        ada["id"],
        bo["id"],
        cy["id"],
    ]
    system = next(r for r in brain.requests if r["messages"][0]["content"].startswith("You are Cy"))
    assert "[Bo Li]: Bo here." in str(system["messages"])


async def test_attachments_are_read_as_outside_content(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    upload = await api.http.post(
        "/api/attachments", files={"file": ("../../evil name.csv", b"a,b\n1,2", "text/html")}
    )
    assert upload.status_code == 201
    item = upload.json()
    assert item["filename"] == "evil name.csv" and item["readable"]
    brain.script("Ada", say("Two columns."))
    await send(api, talk, "Look", attachment_ids=[item["id"]])
    reply = await answer(api, talk)
    request = brain.requests[-1]["messages"][-1]["content"]
    assert "<outside-content" in request and "a,b" in request
    assert reply["task"]["saw_untrusted"]
    download = await api.http.get(f"/api/attachments/{item['id']}/download")
    assert download.content == b"a,b\n1,2"
    assert download.headers["content-type"] == "application/octet-stream"
    assert "attachment" in download.headers["content-disposition"]


async def test_stop_keeps_the_partial_answer_and_continue_resumes(
    api: Api, brain: Brain, services: Services
) -> None:
    ada = await api.agent()
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    user = (await api("GET", "/auth/state"))["user"]["id"]
    brain.script("Ada", Reply(text="one two three four five six", drip=0.25))
    async with services.bus.subscribe(f"user:{user}") as events:
        await send(api, talk, "Count")
        text = ""
        async with asyncio.timeout(5):
            while "two" not in text:
                event = await events.get()
                if event["type"] == "delta":
                    assert event["offset"] == len(text)
                    text += event["text"]
    page = await api("GET", f"/conversations/{talk['id']}/messages")
    message = page["messages"][-1]
    assert message["status"] == "working"
    await api("POST", f"/messages/{message['id']}/stop")
    stopped = await answer(api, talk, status="stopped")
    async with asyncio.timeout(5):
        while not stopped["content"]:  # stopping takes effect before the last words are saved
            await asyncio.sleep(0.02)
            stopped = await answer(api, talk, status="stopped")
    assert "one" in stopped["content"] and "six" not in stopped["content"]
    brain.script("Ada", say("Six."))
    await api("POST", f"/messages/{message['id']}/continue")
    assert (await answer(api, talk))["content"] == "Six."


async def test_the_browser_hears_about_words_that_are_saved_after_a_stop(
    api: Api, brain: Brain, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    save = _Stream._save

    async def slowly(stream: _Stream, text: str) -> None:
        await asyncio.sleep(0.3)
        await save(stream, text)

    monkeypatch.setattr(_Stream, "_save", slowly)
    ada = await api.agent()
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    user = (await api("GET", "/auth/state"))["user"]["id"]
    brain.script("Ada", Reply(text="one two three four five six", drip=0.25))
    async with services.bus.subscribe(f"user:{user}") as events, asyncio.timeout(8):
        await send(api, talk, "Count")
        while (await events.get())["type"] != "delta":
            pass
        [_, message] = (await api("GET", f"/conversations/{talk['id']}/messages"))["messages"]
        await api("POST", f"/messages/{message['id']}/stop")
        # A browser loads the message when it is told to, and not at any other time.
        while "one" not in message["content"]:
            if (await events.get())["type"] == "message":
                page = await api("GET", f"/conversations/{talk['id']}/messages")
                message = page["messages"][-1]
    assert message["status"] == "stopped"


async def test_stopping_an_answer_that_is_being_saved_does_not_lose_it(
    api: Api, brain: Brain, monkeypatch: pytest.MonkeyPatch
) -> None:
    save, saving = _Stream._save, asyncio.Event()

    async def slowly(stream: _Stream, text: str) -> None:
        saving.set()
        await asyncio.sleep(0.3)
        await save(stream, text)

    monkeypatch.setattr(_Stream, "_save", slowly)
    ada = await api.agent()
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    brain.script("Ada", say("All the words."))
    await send(api, talk, "Hello")
    async with asyncio.timeout(5):
        await saving.wait()
        [_, reply] = (await api("GET", f"/conversations/{talk['id']}/messages"))["messages"]
        await api("POST", f"/messages/{reply['id']}/stop")
        while (await answer(api, talk, status="stopped"))["content"] != "All the words.":
            await asyncio.sleep(0.02)


async def test_a_worker_that_lost_its_task_does_not_change_the_reply(
    api: Api, brain: Brain, services: Services
) -> None:
    ada = await api.agent()
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    brain.script("Ada", say("The right answer."))
    await send(api, talk, "Hello")
    reply = await answer(api, talk)
    async with services.db.read() as session:
        task = await session.get_one(Task, reply["task"]["id"])
    late = TaskRun(services, task, "a lease from before")
    late.message_id = reply["id"]
    await _Stream(late)._save("Old words")
    assert (await answer(api, talk))["content"] == "The right answer."


async def test_characters_that_cannot_be_stored_are_replaced(api: Api, brain: Brain) -> None:
    ada = await api.agent()
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    brain.script("Ada", say("Nul \0 and half \ud83d and whole \ud83d\ude00."))
    await send(api, talk, "What is \0?")
    assert (await answer(api, talk))[
        "content"
    ] == "Nul \ufffd and half \ufffd and whole \U0001f600."
    page = await api("GET", f"/conversations/{talk['id']}/messages")
    assert page["messages"][0]["content"] == "What is \ufffd?"
    assert (await api("GET", "/tasks?q=%00"))["tasks"] == []


async def test_a_model_problem_is_explained_in_the_chat_and_can_be_continued(
    api: Api, brain: Brain
) -> None:
    ada = await api.agent()
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    brain.script("Ada", Reply(status=404))
    await send(api, talk, "Hello")
    # "waiting", not "failed": the person can fix the model and continue the same reply.
    reply = await answer(api, talk, status="waiting")
    assert reply["task"]["status"] == "needs_attention"
    assert "not installed" in reply["task"]["status_reason"]
    brain.script("Ada", say("Hello Kim."))
    await api("POST", f"/messages/{reply['id']}/continue")
    assert (await answer(api, talk))["content"] == "Hello Kim."


async def test_deleting_a_conversation_removes_its_files(
    api: Api, brain: Brain, services: Services
) -> None:
    ada = await api.agent(toolsets=["files"])
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    item = (await api.http.post("/api/attachments", files={"file": ("a.txt", b"hi")})).json()
    brain.script("Ada", call("write_file", path="x", content="1"), say("ok"))
    await send(api, talk, "hi", attachment_ids=[item["id"]])
    await answer(api, talk)
    space = services.workspaces.path(f"chat-{talk['id']}-{ada['id']}")
    assert space.exists()
    await api("DELETE", f"/conversations/{talk['id']}")
    assert not space.exists()
    assert not list(services.settings.uploads_dir.rglob(item["id"]))
    await api("GET", f"/conversations/{talk['id']}", expect=404)


async def test_long_conversations_are_summarised(api: Api, brain: Brain) -> None:
    ada = await api.agent(context_tokens=4096)
    talk = await api("POST", "/conversations", {"agent_ids": [ada["id"]]})
    brain.script("Ada", Reply(status=404))  # one broken reply must not prevent summaries for ever
    await send(api, talk, "hello?")
    await answer(api, talk, status="waiting")
    brain.script("?", *[say("They asked numbered questions.")] * 4)
    for i in range(8):
        brain.script("Ada", say(f"answer {i} " + "word " * 100))
        await send(api, talk, f"question {i} " + "word " * 100)
        await answer(api, talk)
        await asyncio.sleep(0.05)
    brain.script("Ada", say("done"))
    await send(api, talk, "last")
    await answer(api, talk)
    [final] = [r["messages"] for r in brain.requests if r["messages"][-1]["content"] == "last"]
    assert "They asked numbered questions." in final[1]["content"]
    assert "question 0" not in str(final)
    assert "answer 7" in str(final)
