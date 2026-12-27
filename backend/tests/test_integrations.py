"""Connected apps: the requests they send, signing in, and what happens when things go wrong."""

from __future__ import annotations

import base64
import email
import json
import os
import ssl
import time
import uuid
from dataclasses import replace
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
import pytest
from sqlalchemy import update
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from openteammate.integrations.base import Client, IntegrationError
from openteammate.integrations.google import gmail
from openteammate.integrations.registry import PROVIDERS
from openteammate.models import Connection, utcnow
from openteammate.services import Services
from openteammate.triggers.engine import poll_sources

from .conftest import Api
from .fakes import Brain, LocalServer, call, finish

ISSUE = {
    "id": "i1",
    "identifier": "ENG-1",
    "title": "T",
    "url": "u",
    "state": {"name": "Todo"},
    "labels": {"nodes": []},
}
PAGE = "0123456789abcdef0123456789abcdef"

#: provider, action, arguments, answers in order, requests expected: (method, URL, body subset)
REQUESTS: list[tuple[str, str, dict[str, Any], list[Any], list[tuple[str, str, Any]]]] = [
    (
        "slack",
        "post_message",
        {"channel": "C012345", "text": "Hi"},
        [{"ok": True, "ts": "1.2", "channel": "C012345"}],
        [("POST", "https://slack.com/api/chat.postMessage", {"channel": "C012345", "text": "Hi"})],
    ),
    (
        "discord",
        "post_message",
        {"channel_id": "123456789012345678", "text": "Hi @everyone"},
        [{"id": "9", "channel_id": "1"}],
        [
            (
                "POST",
                "https://discord.com/api/v10/channels/123456789012345678/messages",
                {"content": "Hi @everyone", "allowed_mentions": {"parse": []}},
            )
        ],
    ),
    (
        "telegram",
        "send_message",
        {"chat_id": 5, "text": "Hi"},
        [{"ok": True, "result": {"message_id": 1}}],
        [("POST", "https://api.telegram.org/bott:0k/sendMessage", {"chat_id": 5, "text": "Hi"})],
    ),
    (
        "microsoft_teams",
        "post_message",
        {
            "team_id": "11111111-1111-1111-1111-111111111111",
            "channel_id": "19:abc@thread.tacv2",
            "text": "<b>Hi</b>",
        },
        [{"id": "1"}],
        [
            (
                "POST",
                "https://graph.microsoft.com/v1.0/teams/11111111-1111-1111-1111-111111111111/channels/19%3Aabc%40thread.tacv2/messages",
                {},
            )
        ],
    ),
    (
        "github",
        "create_pull_request",
        {"repo": "o/r", "title": "Fix it", "head": "fix", "base": "main"},
        [{"number": 3, "html_url": "u"}],
        [
            (
                "POST",
                "https://api.github.com/repos/o/r/pulls",
                {"head": "fix", "base": "main", "draft": True},
            )
        ],
    ),
    (
        "github",
        "read_path",
        {"repo": "o/r", "path": "src/a b.py", "ref": "dev"},
        [{"type": "file", "encoding": "base64", "content": base64.b64encode(b"x = 1").decode()}],
        [("GET", "https://api.github.com/repos/o/r/contents/src/a%20b.py?ref=dev", None)],
    ),
    (
        "github",
        "merge_pull_request",
        {"repo": "o/r", "number": 3},
        [{"merged": True}],
        [("PUT", "https://api.github.com/repos/o/r/pulls/3/merge", {"merge_method": "squash"})],
    ),
    (
        "gitlab",
        "comment",
        {"project": "g/p", "kind": "merge_requests", "iid": 4, "body": "Nice"},
        [{}],
        [
            (
                "POST",
                "https://gitlab.com/api/v4/projects/g%2Fp/merge_requests/4/notes",
                {"body": "Nice"},
            )
        ],
    ),
    (
        "jira",
        "move_issue",
        {"key": "ENG-1", "status": "done"},
        [{"transitions": [{"id": "31", "name": "Finish", "to": {"name": "Done"}}]}, {}],
        [
            ("GET", "https://acme.atlassian.net/rest/api/3/issue/ENG-1/transitions", None),
            (
                "POST",
                "https://acme.atlassian.net/rest/api/3/issue/ENG-1/transitions",
                {"transition": {"id": "31"}},
            ),
        ],
    ),
    (
        "linear",
        "create_issue",
        {"team": "eng", "title": "New thing"},
        [
            {"data": {"teams": {"nodes": [{"id": "t1"}]}}},
            {"data": {"issueCreate": {"issue": ISSUE}}},
        ],
        [
            ("POST", "https://api.linear.app/graphql", {"variables": {"k": "ENG"}}),
            (
                "POST",
                "https://api.linear.app/graphql",
                {"variables": {"i": {"teamId": "t1", "title": "New thing", "description": ""}}},
            ),
        ],
    ),
    (
        "notion",
        "create_page",
        {
            "parent_page_id": PAGE,
            "title": "Notes",
            "content": "\n".join(f"- {i}" for i in range(150)),
        },
        [{"id": "p1", "url": "u"}, {}],
        [
            ("POST", "https://api.notion.com/v1/pages", {"parent": {"page_id": PAGE}}),
            ("PATCH", "https://api.notion.com/v1/blocks/p1/children", {}),
        ],
    ),
    (
        "google_calendar",
        "create_event",
        {
            "title": "Lunch",
            "start": "2030-01-01T12:00:00+01:00",
            "end": "2030-01-01T13:00:00+01:00",
        },
        [{"id": "e1", "summary": "Lunch", "start": {"dateTime": "x"}, "end": {"dateTime": "y"}}],
        [
            (
                "POST",
                "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                {"summary": "Lunch"},
            )
        ],
    ),
    (
        "outlook",
        "send_message",
        {"to": ["a@example.com"], "subject": "Hi", "body": "Text"},
        [{"id": "d1"}, {}],
        [
            ("POST", "https://graph.microsoft.com/v1.0/me/messages", {"subject": "Hi"}),
            ("POST", "https://graph.microsoft.com/v1.0/me/messages/d1/send", None),
        ],
    ),
]


def client_for(key: str, answers: list[Any], seen: list[httpx.Request]) -> Client:
    provider = PROVIDERS[key]

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = answers.pop(0)
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    config = {
        "url": {"jira": "https://acme.atlassian.net", "gitlab": "https://gitlab.com"}.get(key, ""),
        "email": "kim@example.com",
    }
    secret = {"token": "t:0k"}
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handle),
        base_url=provider.base_url(config),
        headers=provider.headers(secret),
    )
    row = Connection(
        id="c", user_id="u", provider=key, auth_method="token", secret="", account="", config=config
    )
    return Client(row, secret, http)


@pytest.mark.parametrize("case", REQUESTS, ids=lambda c: f"{c[0]}-{c[1]}")
async def test_actions_send_the_documented_request(case: Any) -> None:
    key, name, arguments, answers, expected = case
    action = PROVIDERS[key].actions[name]
    seen: list[httpx.Request] = []
    await action.handler(
        client_for(key, list(answers), seen), action.args.model_validate(arguments)
    )
    assert [(r.method, str(r.url)) for r in seen] == [(m, u) for m, u, _ in expected]
    for request, (_, _, body) in zip(seen, expected, strict=True):
        sent = json.loads(request.content) if request.content else {}
        for field, value in (body or {}).items():
            assert sent[field] == value
    if action.describe:
        assert action.describe(action.args.model_validate(arguments).model_dump())


def test_every_app_is_complete() -> None:
    assert len(PROVIDERS) >= 12
    for provider in PROVIDERS.values():
        assert provider._identify, provider.key
        assert all(m.guide and all(m.guide) for m in provider.auth), provider.key
        risks = {a.risk for a in provider.actions.values()}
        assert "read" in risks and len(risks) > 1, provider.key
        for action in provider.actions.values():
            assert action.describe or action.risk in ("read", "write"), action.name


async def test_service_errors_become_clear_messages() -> None:
    action = PROVIDERS["slack"].actions["post_message"]
    arguments = action.args.model_validate({"channel": "C012345", "text": "x"})
    with pytest.raises(IntegrationError, match="Invite the app"):
        await action.handler(
            client_for("slack", [{"ok": False, "error": "not_in_channel"}], []), arguments
        )
    with pytest.raises(IntegrationError) as refused:
        await action.handler(
            client_for("slack", [{"ok": False, "error": "token_revoked"}], []), arguments
        )
    assert refused.value.auth
    telegram = PROVIDERS["telegram"].actions["send_message"]
    broken = httpx.Response(500, text="failure at /bott:0k/sendMessage")
    with pytest.raises(IntegrationError) as leak:
        await telegram.handler(
            client_for("telegram", [broken], []),
            telegram.args.model_validate({"chat_id": 1, "text": "x"}),
        )
    assert "t:0k" not in str(leak.value)


async def test_short_rate_limits_are_waited_out() -> None:
    action = PROVIDERS["github"].actions["comment"]
    limited = httpx.Response(429, headers={"Retry-After": "0.01"})
    seen: list[httpx.Request] = []
    client = client_for("github", [limited, {"id": 1}], seen)
    await action.handler(
        client, action.args.model_validate({"repo": "o/r", "number": 1, "body": "x"})
    )
    assert len(seen) == 2


# --- Signing in with OAuth, against a fake Google ----------------------------------------------


class Google:
    def __init__(self) -> None:
        self.url = ""
        self.tokens: list[dict[str, str]] = []
        self.sent: list[bytes] = []
        self.valid = "access-1"

    def app(self) -> Starlette:
        async def token(request: Request) -> JSONResponse:
            form = dict(parse_qsl((await request.body()).decode()))
            self.tokens.append(form)
            if form["grant_type"] == "refresh_token" and form["refresh_token"] != "refresh-1":
                return JSONResponse({"error": "invalid_grant"}, 400)
            self.valid = f"access-{len(self.tokens)}"
            body = {"access_token": self.valid, "expires_in": 3600}
            return JSONResponse(body | ({"refresh_token": "refresh-1"} if "code" in form else {}))

        async def api(request: Request) -> JSONResponse:
            if request.headers["authorization"] != f"Bearer {self.valid}":
                return JSONResponse({}, 401)
            if request.url.path.endswith("/profile"):
                return JSONResponse({"emailAddress": "kim@gmail.example"})
            self.sent.append(base64.urlsafe_b64decode((await request.json())["raw"]))
            return JSONResponse({"id": "m1", "threadId": "t1"})

        return Starlette(
            routes=[
                Route("/token", token, methods=["POST"]),
                Route("/{path:path}", api, methods=["GET", "POST"]),
            ]
        )


@pytest.fixture
async def google(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = Google()
    async with LocalServer(fake.app()) as server:
        fake.url = server.url
        method = gmail.auth[0]
        assert method.oauth
        oauth = replace(method.oauth, token_url=f"{server.url}/token")
        monkeypatch.setattr(gmail, "auth", (replace(method, oauth=oauth),))
        monkeypatch.setattr(gmail, "_base_url", server.url)
        yield fake


async def sign_in(api: Api) -> dict[str, Any]:
    await api("PUT", "/integrations/gmail/oauth-app", {"client_id": "id-1", "client_secret": "shh"})
    start = await api("POST", "/integrations/gmail/oauth/start")
    query = {k: v[0] for k, v in parse_qs(urlsplit(start["url"]).query).items()}
    assert query["client_id"] == "id-1" and query["code_challenge_method"] == "S256"
    assert "shh" not in start["url"]
    back = await api.http.get(
        "/api/integrations/oauth/callback", params={"state": query["state"], "code": "abc"}
    )
    assert back.status_code == 303 and "connected=gmail" in back.headers["location"], back.headers
    again = await api.http.get(
        "/api/integrations/oauth/callback", params={"state": query["state"], "code": "abc"}
    )
    assert "error=" in again.headers["location"]  # a link works once
    [entry] = [i for i in await api("GET", "/integrations") if i["key"] == "gmail"]
    found: dict[str, Any] = entry["connections"][0]
    return found


async def test_sign_in_then_send_an_approved_email(api: Api, brain: Brain, google: Google) -> None:
    connection = await sign_in(api)
    assert connection["account"] == "kim@gmail.example"
    assert "access-1" not in str(await api("GET", "/integrations"))
    ada = await api.agent()
    grant = {"source": "integration", "source_id": connection["id"], "tool": "send_message"}
    await api("PUT", f"/agents/{ada['id']}/grants", [grant])
    google.valid = "revoked-early"  # the stored token stops working before it expires
    brain.script(
        "Ada",
        call("gmail_send_message", to=["sam@example.com"], subject="Héllo", body="Dear Sam"),
        finish(),
    )
    task = await api.task(ada)
    await api.until(task, "waiting_approval")
    [approval] = await api("GET", "/approvals")
    assert "sam@example.com" in approval["summary"]
    assert google.sent == []
    await api("POST", f"/approvals/{approval['id']}/approve", {})
    done = await api.until(task, "completed")
    [raw] = google.sent
    message = email.message_from_bytes(raw, policy=email.policy.default)
    assert message["to"] == "sam@example.com" and message["subject"] == "Héllo"
    assert google.tokens[-1]["grant_type"] == "refresh_token"
    assert done["receipt"]["actions"][0]["status"] == "succeeded"


async def test_an_expired_sign_in_asks_the_person_to_reconnect(
    api: Api, google: Google, services: Services
) -> None:
    connection = await sign_in(api)
    async with services.db.write() as session:
        row = await session.get_one(Connection, connection["id"])
        secret = {"access_token": "old", "refresh_token": "revoked"}
        row.secret = services.vault.encrypt(secret, f"connection:{row.id}")
        row.expires_at = utcnow() - timedelta(hours=1)
    tested = await api("POST", f"/connections/{connection['id']}/test")
    assert tested["status"] == "error"
    assert any("needs to be reconnected" in n["title"] for n in await api("GET", "/notifications"))


async def test_a_sign_in_link_belongs_to_the_person_who_started_it(
    api: Api, member: Api, google: Google
) -> None:
    await api("PUT", "/integrations/gmail/oauth-app", {"client_id": "id-1", "client_secret": "shh"})
    start = await api("POST", "/integrations/gmail/oauth/start")
    state = parse_qs(urlsplit(start["url"]).query)["state"][0]
    stolen = await member.http.get(
        "/api/integrations/oauth/callback", params={"state": state, "code": "abc"}
    )
    assert "error=" in stolen.headers["location"]
    assert google.tokens == []


async def test_disconnecting_removes_credentials_tools_and_automations(
    api: Api, google: Google, brain: Brain
) -> None:
    connection = await sign_in(api)
    ada = await api.agent()
    grant = {"source": "integration", "source_id": connection["id"], "tool": "send_message"}
    await api("PUT", f"/agents/{ada['id']}/grants", [grant])
    config = {"connection_id": connection["id"], "from": "boss@example.com"}
    await api(
        "POST",
        "/automations",
        {
            "name": "Boss",
            "kind": "email",
            "prompt": "Summarize",
            "agent_id": ada["id"],
            "config": config,
        },
    )
    await api("DELETE", f"/connections/{connection['id']}")
    assert await api("GET", f"/agents/{ada['id']}/grants") == []
    [row] = await api("GET", "/automations")
    assert row["enabled"] is False and "disconnected" in row["last_error"]
    brain.script("Ada", finish())
    await api.until(await api.task(ada), "completed")
    assert "gmail" not in str(brain.requests[-1]["tools"])


async def test_unverified_credentials_are_never_saved(api: Api, member: Api) -> None:
    fields = {"url": "https://127.0.0.1:1", "email": "a@b.co", "token": "x"}
    reply = await member(
        "POST", "/integrations/jira/connect", {"method": "token", "fields": fields}, expect=422
    )
    assert "Private and reserved" in reply["detail"] or "Could not reach" in reply["detail"]
    empty = await api(
        "POST", "/integrations/slack/connect", {"method": "token", "fields": {}}, expect=422
    )
    assert "token" in empty["errors"]
    assert all(not i["connections"] for i in await member("GET", "/integrations"))


# --- A real mail server ------------------------------------------------------------------------


@pytest.mark.skipif(
    not os.environ.get("OPENTEAMMATE_TEST_MAIL"), reason="needs the GreenMail container"
)
async def test_mailbox_against_a_real_server(
    api: Api, brain: Brain, services: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run with `docker run -p 465:3465 -p 993:3993 greenmail/standalone` and OPENTEAMMATE_TEST_MAIL=1."""

    def trusting(**_: Any) -> ssl.SSLContext:  # the test server signs its own certificate
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        return context

    monkeypatch.setattr(ssl, "create_default_context", trusting)
    address = f"kim-{uuid.uuid4().hex[:8]}@example.com"
    fields = {
        "username": address,
        "password": "pw",
        "imap_host": "127.0.0.1",
        "smtp_host": "127.0.0.1",
    }
    connection = await api(
        "POST", "/integrations/email/connect", {"method": "password", "fields": fields}
    )
    ada = await api.agent(permission_level="autonomous", toolsets=[])
    tools = ("search_messages", "read_message", "send_message", "create_draft", "flag_message")
    grants = [
        {"source": "integration", "source_id": connection["id"], "tool": t, "pre_authorized": True}
        for t in tools
    ]
    await api("PUT", f"/agents/{ada['id']}/grants", grants)
    config = {"connection_id": connection["id"], "subject": "invoice"}
    row = await api(
        "POST",
        "/automations",
        {
            "name": "Invoices",
            "kind": "email",
            "prompt": "File it",
            "agent_id": ada["id"],
            "config": config,
        },
    )
    await poll_sources(services)

    brain.script(
        "Ada",
        call("email_send_message", to=[address], subject="Lunch", body="Hungry?"),
        call("email_send_message", to=[address], subject="Your invoice 7", body="Pay 10 EUR"),
        call("email_create_draft", to=[address], subject="Later", body="..."),
        call("email_search_messages", text="invoice"),
        call("email_read_message", uid="2"),
        call("email_flag_message", uid="2", read=True),
        call("email_search_messages", unread_only=True),
        finish(),
    )
    done = await api.until(await api.task(ada), "completed", timeout=20)
    failed = [
        m["content"]
        for m in brain.requests[-1]["messages"]
        if m["role"] == "tool" and "refused" in m["content"].lower()
    ]
    assert done["receipt"]["failed_calls"] == 0, failed or brain.requests[-1]["messages"][2:]
    results = [m["content"] for m in brain.requests[-1]["messages"] if m["role"] == "tool"]
    assert "Your invoice 7" in results[3] and "Lunch" not in results[3]
    assert "Pay 10 EUR" in results[4]
    assert "Lunch" in results[6] and "invoice" not in results[6]

    async with services.db.write() as session:
        from openteammate.models import Automation

        await session.execute(
            update(Automation).values(next_run_at=utcnow() - timedelta(seconds=1))
        )
    brain.script("Ada", finish("Filed."))
    started = time.monotonic()
    await poll_sources(services)
    assert time.monotonic() - started < 10
    [run] = await api("GET", f"/automations/{row['id']}/runs")
    assert "Your invoice 7" in run["summary"]
    await api.until(run["task_id"], "completed")
