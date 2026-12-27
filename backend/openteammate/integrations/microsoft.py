"""Outlook mail and calendar, and Microsoft Teams, through Microsoft Graph."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from pydantic import Field

from ..models import Risk
from ..tools.base import ToolArgs
from ..tools.web import html_to_text
from .base import AuthMethod, Client, OAuth2, PollResult, Provider, pick, shorten
from .google import Compose, matches_email

GRAPH = "https://graph.microsoft.com/v1.0"


def _oauth(*scopes: str) -> AuthMethod:
    return AuthMethod(
        "oauth2",
        "Sign in with Microsoft",
        guide=(
            "In the Microsoft Entra admin center, open App registrations and choose New registration.",
            "Pick the account types you need, and add the redirect address shown here as a Web platform.",
            f"Under API permissions, add these delegated Microsoft Graph permissions: {', '.join(scopes)}.",
            "Under Certificates & secrets, create a client secret. Copy its value and the application "
            "(client) ID into the form.",
        ),
        oauth=OAuth2(
            authorize_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
            token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",  # noqa: S106
            scopes=("offline_access", "User.Read", *scopes),
            console_url="https://entra.microsoft.com/",
        ),
    )


outlook = Provider(
    "outlook",
    "Outlook",
    category="Email",
    blurb="Outlook mail and calendar.",
    base_url=GRAPH,
    auth=(_oauth("Mail.ReadWrite", "Mail.Send", "Calendars.ReadWrite"),),
)


async def _me(c: Client) -> str:
    me = await c.get("/me")
    return str(me.get("mail") or me["userPrincipalName"])


outlook.identify(_me)


def _mail(m: dict[str, Any]) -> dict[str, Any]:
    sender = (m.get("from") or {}).get("emailAddress", {})
    return {
        "id": m["id"],
        "from": f"{sender.get('name', '')} <{sender.get('address', '')}>",
        "subject": m.get("subject") or "",
        "date": m.get("receivedDateTime", ""),
        "unread": not m.get("isRead", True),
        "important": m.get("importance") == "high",
        "snippet": shorten(m.get("bodyPreview"), 300),
    }


FIELDS = "id,from,subject,receivedDateTime,isRead,importance,bodyPreview"


class SearchMail(ToolArgs):
    query: str = Field(
        default="", max_length=200, description="Words to search for; empty lists the newest"
    )
    unread_only: bool = False
    limit: int = Field(default=10, ge=1, le=25)


@outlook.action("search_messages", "Search or list email in the inbox.", Risk.READ)
async def _search(c: Client, a: SearchMail) -> Any:
    params: dict[str, Any] = {"$top": a.limit, "$select": FIELDS}
    if a.query:
        params["$search"] = '"' + a.query.replace('"', " ") + '"'
    else:
        params["$orderby"] = "receivedDateTime desc"
        if a.unread_only:
            params["$filter"] = "isRead eq false"
    found = await c.get("/me/mailFolders/inbox/messages", **params)
    mails = [_mail(m) for m in found["value"]]
    return [m for m in mails if m["unread"] or not a.unread_only] or "No messages match."


class MessageId(ToolArgs):
    message_id: str = Field(pattern=r"^[A-Za-z0-9_=+-]{1,500}$")


@outlook.action("read_message", "Read one email in full.", Risk.READ)
async def _read(c: Client, a: MessageId) -> Any:
    m = await c.get(f"/me/messages/{quote(a.message_id)}")
    body = m.get("body") or {}
    text = (
        html_to_text(body.get("content", ""))[1]
        if body.get("contentType") == "html"
        else body.get("content")
    )
    return {**_mail(m), "body": shorten(text, 15_000)}


def _message(a: Compose) -> dict[str, Any]:
    return {
        "subject": a.subject,
        "body": {"contentType": "Text", "content": a.body},
        "toRecipients": [{"emailAddress": {"address": x}} for x in a.to],
        "ccRecipients": [{"emailAddress": {"address": x}} for x in a.cc],
    }


def _to(a: dict[str, Any]) -> str:
    return f'to {", ".join(a["to"])}: "{a["subject"]}"'


async def _draft(c: Client, a: Compose) -> str:
    if a.reply_to_message_id:
        reply = MessageId(message_id=a.reply_to_message_id).message_id
        draft = await c.post(f"/me/messages/{quote(reply)}/createReply", {})
        await c.patch(f"/me/messages/{quote(draft['id'])}", _message(a))
        return str(draft["id"])
    return str((await c.post("/me/messages", _message(a)))["id"])


@outlook.action(
    "create_draft",
    "Save an email as a draft without sending it.",
    Risk.WRITE,
    lambda a: f"save a draft {_to(a)}",
)
async def _create_draft(c: Client, a: Compose) -> Any:
    return {"draft_id": await _draft(c, a), "status": "Draft saved. It was not sent."}


@outlook.action("send_message", "Send an email.", Risk.SEND, lambda a: f"send an email {_to(a)}")
async def _send(c: Client, a: Compose) -> Any:
    await c.post(f"/me/messages/{quote(await _draft(c, a))}/send")
    return "Sent."


class Categorize(MessageId):
    categories: list[str] = Field(max_length=5)
    mark_read: bool = False


@outlook.action(
    "categorize_message",
    "Set the categories of an email and optionally mark it as read.",
    Risk.WRITE,
)
async def _categorize(c: Client, a: Categorize) -> Any:
    body: dict[str, Any] = {"categories": a.categories}
    if a.mark_read:
        body["isRead"] = True
    await c.patch(f"/me/messages/{quote(a.message_id)}", body)
    return "Updated."


class Period(ToolArgs):
    start: datetime
    end: datetime


@outlook.action("list_events", "List calendar events in a period. Times are in UTC.", Risk.READ)
async def _events(c: Client, a: Period) -> Any:
    found = await c.get(
        "/me/calendarView",
        startDateTime=a.start.isoformat(),
        endDateTime=a.end.isoformat(),
        **{
            "$top": 50,
            "$orderby": "start/dateTime",
            "$select": "id,subject,start,end,location,organizer,bodyPreview",
        },
    )
    return [
        pick(
            e,
            "id",
            "subject",
            "start.dateTime",
            "end.dateTime",
            "location.displayName",
            "organizer.emailAddress.address",
        )
        for e in found["value"]
    ] or "No events in this period."


@outlook.poller("email")
async def _poll(c: Client, config: dict[str, Any], state: dict[str, Any]) -> PollResult:
    now = datetime.now(UTC)
    if "since" not in state:
        return [], {"since": now.isoformat(), "seen": []}
    since = datetime.fromisoformat(state["since"]) - timedelta(minutes=2)
    found = await c.get(
        "/me/mailFolders/inbox/messages",
        **{
            "$filter": f"receivedDateTime ge {since:%Y-%m-%dT%H:%M:%SZ}",
            "$select": FIELDS,
            "$top": 25,
            "$orderby": "receivedDateTime desc",
        },
    )
    seen = set(state.get("seen", []))
    fresh = [_mail(m) for m in found["value"] if m["id"] not in seen]
    events = [
        {
            "key": f"email:{m['id'][-280:]}",
            "summary": f"Email from {m['from']}: {m['subject']}",
            "payload": m,
        }
        for m in fresh
        if matches_email(config, m)
    ]
    return events, {
        "since": now.isoformat(),
        "seen": [*(m["id"] for m in fresh), *state.get("seen", [])][:200],
    }


teams = Provider(
    "microsoft_teams",
    "Microsoft Teams",
    category="Messaging",
    blurb="Read and post in Teams channels and chats.",
    base_url=GRAPH,
    auth=(
        _oauth(
            "Team.ReadBasic.All",
            "Channel.ReadBasic.All",
            "ChannelMessage.Read.All",
            "ChannelMessage.Send",
            "Chat.ReadWrite",
        ),
    ),
)
teams.identify(_me)


class NoArgs(ToolArgs):
    pass


@teams.action("list_channels", "List your teams and their channels.", Risk.READ)
async def _channels(c: Client, a: NoArgs) -> Any:
    result = []
    for team in (await c.get("/me/joinedTeams"))["value"][:20]:
        channels = (await c.get(f"/teams/{team['id']}/channels"))["value"]
        result += [
            {
                "team": team["displayName"],
                "team_id": team["id"],
                "channel": ch["displayName"],
                "channel_id": ch["id"],
            }
            for ch in channels
        ]
    return result


class Channel(ToolArgs):
    team_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,100}$")
    channel_id: str = Field(pattern=r"^[A-Za-z0-9:@._-]{1,200}$")


def _post(m: dict[str, Any]) -> dict[str, Any]:
    user = ((m.get("from") or {}).get("user") or {}).get("displayName", "")
    body = (m.get("body") or {}).get("content", "")
    return {
        "id": m["id"],
        "from": user,
        "date": m.get("createdDateTime"),
        "text": shorten(html_to_text(body)[1], 1500),
    }


@teams.action("read_channel", "Read recent messages in a channel.", Risk.READ)
async def _read_channel(c: Client, a: Channel) -> Any:
    found = await c.get(
        f"/teams/{a.team_id}/channels/{quote(a.channel_id)}/messages", **{"$top": 25}
    )
    return [_post(m) for m in found["value"]]


class ChannelPost(Channel):
    text: str = Field(min_length=1, max_length=20_000)


@teams.action(
    "post_message",
    "Post a message in a channel.",
    Risk.SEND,
    lambda a: f'post in a channel: "{a["text"][:200]}"',
)
async def _post_message(c: Client, a: ChannelPost) -> Any:
    body = {"body": {"contentType": "text", "content": a.text}}
    sent = await c.post(f"/teams/{a.team_id}/channels/{quote(a.channel_id)}/messages", body)
    return {"id": sent["id"], "status": "Posted."}
