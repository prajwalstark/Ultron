"""Gmail and Google Calendar."""

from __future__ import annotations

import asyncio
import base64
import binascii
import time
from email.message import EmailMessage
from typing import Any

from pydantic import Field

from ..models import Risk
from ..tools.base import ToolArgs
from ..tools.web import html_to_text
from .base import AuthMethod, Client, IntegrationError, OAuth2, PollResult, Provider, pick, shorten

_CONSOLE = "https://console.cloud.google.com/apis/credentials"


def _oauth(label: str, api: str, *scopes: str) -> AuthMethod:
    return AuthMethod(
        "oauth2",
        label,
        guide=(
            f"In Google Cloud Console, create a project and enable the {api}.",
            "Set up the OAuth consent screen. While it is in testing, add your own address as a test user.",
            "Create an OAuth client ID of type Web application and add the redirect address shown here.",
            "Copy the client ID and client secret into the form.",
        ),
        oauth=OAuth2(
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            token_url="https://oauth2.googleapis.com/token",  # noqa: S106
            scopes=("openid", "email", *scopes),
            params={"access_type": "offline", "prompt": "consent"},
            console_url=_CONSOLE,
        ),
    )


gmail = Provider(
    "gmail",
    "Gmail",
    category="Email",
    blurb="Read, sort, draft and send email.",
    base_url="https://gmail.googleapis.com/gmail/v1/users/me",
    auth=(
        _oauth("Sign in with Google", "Gmail API", "https://www.googleapis.com/auth/gmail.modify"),
    ),
)


@gmail.identify
async def _gmail_account(c: Client) -> str:
    return str((await c.get("/profile"))["emailAddress"])


def _header(message: dict[str, Any], name: str) -> str:
    for header in (message.get("payload") or {}).get("headers", []):
        if header["name"].lower() == name.lower():
            return str(header["value"])
    return ""


def _body(part: dict[str, Any]) -> tuple[str, str]:
    """Return (plain, html) text found in a MIME tree."""
    plain = html = ""
    data = (part.get("body") or {}).get("data")
    if data and part.get("mimeType", "").startswith("text/"):
        try:
            text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode(
                "utf-8", "replace"
            )
        except (binascii.Error, ValueError):
            text = ""
        if part["mimeType"] == "text/html":
            html = text
        else:
            plain = text
    for child in part.get("parts") or []:
        child_plain, child_html = _body(child)
        plain, html = plain or child_plain, html or child_html
    return plain, html


def _summary(message: dict[str, Any]) -> dict[str, Any]:
    labels = message.get("labelIds", [])
    return {
        "id": message["id"],
        "thread_id": message["threadId"],
        "from": _header(message, "From"),
        "to": _header(message, "To"),
        "subject": _header(message, "Subject"),
        "date": _header(message, "Date"),
        "unread": "UNREAD" in labels,
        "important": "IMPORTANT" in labels,
        "snippet": message.get("snippet", ""),
    }


async def _summaries(c: Client, ids: list[str]) -> list[dict[str, Any]]:
    async def one(message_id: str) -> dict[str, Any]:
        return _summary(
            await c.request(
                "GET",
                f"/messages/{message_id}",
                params=[
                    ("format", "metadata"),
                    *(("metadataHeaders", h) for h in ("From", "To", "Subject", "Date")),
                ],
            )
        )

    return list(await asyncio.gather(*(one(i) for i in ids)))


class SearchMail(ToolArgs):
    query: str = Field(
        default="in:inbox",
        description="Gmail search, for example: in:inbox is:unread newer_than:2d",
    )
    limit: int = Field(default=10, ge=1, le=25)


@gmail.action("search_messages", "Search email. Returns sender, subject and a snippet.", Risk.READ)
async def _gmail_search(c: Client, a: SearchMail) -> Any:
    found = await c.get("/messages", q=a.query, maxResults=a.limit)
    return await _summaries(c, [m["id"] for m in found.get("messages", [])]) or "No messages match."


class MessageId(ToolArgs):
    message_id: str = Field(pattern=r"^[A-Za-z0-9_=-]{1,300}$")


@gmail.action("read_message", "Read one email in full.", Risk.READ)
async def _gmail_read(c: Client, a: MessageId) -> Any:
    message = await c.get(f"/messages/{a.message_id}", format="full")
    plain, html = _body(message.get("payload") or {})
    return {**_summary(message), "body": shorten(plain or html_to_text(html)[1], 15_000)}


class Compose(ToolArgs):
    to: list[str] = Field(min_length=1, max_length=20, description="Email addresses")
    subject: str = Field(max_length=500)
    body: str = Field(max_length=50_000, description="Plain text")
    cc: list[str] = Field(default=[], max_length=20)
    reply_to_message_id: str = Field(default="", description="ID of the message this answers")


def compose(a: Compose, sender: str = "") -> EmailMessage:
    message = EmailMessage()
    try:
        message["To"] = ", ".join(a.to)
        if a.cc:
            message["Cc"] = ", ".join(a.cc)
        if sender:
            message["From"] = sender
        message["Subject"] = a.subject
    except ValueError as exc:  # a line break in a header would inject further headers
        raise IntegrationError("An address or the subject contains invalid characters") from exc
    message.set_content(a.body)
    return message


async def _gmail_raw(c: Client, a: Compose) -> dict[str, Any]:
    message = compose(a)
    body: dict[str, Any] = {}
    if a.reply_to_message_id:
        original = await c.request(
            "GET",
            f"/messages/{MessageId(message_id=a.reply_to_message_id).message_id}",
            params=[
                ("format", "metadata"),
                ("metadataHeaders", "Message-ID"),
                ("metadataHeaders", "References"),
            ],
        )
        if original_id := _header(original, "Message-ID"):
            message["In-Reply-To"] = original_id
            message["References"] = f"{_header(original, 'References')} {original_id}".strip()
        body["threadId"] = original["threadId"]
    body["raw"] = base64.urlsafe_b64encode(message.as_bytes()).decode()
    return body


def _to(a: dict[str, Any]) -> str:
    return f'to {", ".join(a["to"])}: "{a["subject"]}"'


@gmail.action(
    "create_draft",
    "Save an email as a draft without sending it.",
    Risk.WRITE,
    lambda a: f"save a draft {_to(a)}",
)
async def _gmail_draft(c: Client, a: Compose) -> Any:
    draft = await c.post("/drafts", {"message": await _gmail_raw(c, a)})
    return {"draft_id": draft["id"], "status": "Draft saved. It was not sent."}


@gmail.action("send_message", "Send an email.", Risk.SEND, lambda a: f"send an email {_to(a)}")
async def _gmail_send(c: Client, a: Compose) -> Any:
    sent = await c.post("/messages/send", await _gmail_raw(c, a))
    return {"message_id": sent["id"], "status": "Sent."}


class Label(MessageId):
    add: list[str] = Field(
        default=[], max_length=10, description="Label names, for example STARRED or a custom label"
    )
    remove: list[str] = Field(
        default=[], max_length=10, description="For example UNREAD, or INBOX to archive"
    )


@gmail.action(
    "label_message",
    "Add or remove labels: categorize, archive, star or mark as read.",
    Risk.WRITE,
    lambda a: f"label an email (add {a.get('add') or 'none'}, remove {a.get('remove') or 'none'})",
)
async def _gmail_label(c: Client, a: Label) -> Any:
    existing = {item["name"].lower(): item["id"] for item in (await c.get("/labels"))["labels"]}

    async def resolve(name: str, create: bool) -> str:
        if found := existing.get(name.lower()):
            return str(found)
        if not create:
            raise IntegrationError(f"There is no label named {name}")
        return str((await c.post("/labels", {"name": name}))["id"])

    if any(name.upper() == "TRASH" for name in a.add):
        raise IntegrationError("Use trash_message to delete an email")
    body = {
        "addLabelIds": [await resolve(n, True) for n in a.add],
        "removeLabelIds": [await resolve(n, False) for n in a.remove],
    }
    await c.post(f"/messages/{a.message_id}/modify", body)
    return "Labels updated."


@gmail.action(
    "trash_message",
    "Move an email to the trash.",
    Risk.DESTRUCTIVE,
    lambda a: f"delete the email {a['message_id']}",
)
async def _gmail_trash(c: Client, a: MessageId) -> Any:
    await c.post(f"/messages/{a.message_id}/trash")
    return "Moved to trash."


@gmail.poller("email")
async def _gmail_poll(c: Client, config: dict[str, Any], state: dict[str, Any]) -> PollResult:
    now = int(time.time())
    if "since" not in state:
        return [], {"since": now, "seen": []}  # start from now; do not process the whole inbox
    # Overlap by two minutes, because delivery is not instant, and drop what was already seen.
    found = await c.get(
        "/messages", q=f"in:inbox -from:me after:{state['since'] - 120}", maxResults=25
    )
    seen = set(state.get("seen", []))
    fresh = [m["id"] for m in found.get("messages", []) if m["id"] not in seen]
    events = []
    for item in await _summaries(c, fresh):
        if matches_email(config, item):
            events.append(
                {
                    "key": f"email:{item['id']}",
                    "summary": f"Email from {item['from']}: {item['subject']}",
                    "payload": item,
                }
            )
    return events, {"since": now, "seen": [*fresh, *state.get("seen", [])][:200]}


def matches_email(config: dict[str, Any], item: dict[str, Any]) -> bool:
    """Apply an email trigger's conditions. All that are set must hold."""
    sender = str(config.get("from", "")).strip().lower()
    subject = str(config.get("subject", "")).strip().lower()
    if sender and sender not in str(item.get("from", "")).lower():
        return False
    if subject and subject not in str(item.get("subject", "")).lower():
        return False
    return bool(not config.get("important_only") or item.get("important"))


calendar = Provider(
    "google_calendar",
    "Google Calendar",
    category="Calendar",
    blurb="See your schedule, find free time and manage events.",
    base_url="https://www.googleapis.com/calendar/v3",
    auth=(
        _oauth(
            "Sign in with Google",
            "Google Calendar API",
            "https://www.googleapis.com/auth/calendar.events",
            "https://www.googleapis.com/auth/calendar.readonly",
        ),
    ),
)


@calendar.identify
async def _calendar_account(c: Client) -> str:
    return str((await c.get("/calendars/primary"))["id"])


class Period(ToolArgs):
    start: str = Field(
        description="RFC 3339 time with offset, for example 2030-01-31T00:00:00+01:00"
    )
    end: str = Field(description="RFC 3339 time with offset")
    query: str = Field(default="", description="Only events containing this text")


def _event(e: dict[str, Any]) -> dict[str, Any]:
    result = pick(e, "id", "summary", "location", "status", "htmlLink", "organizer.email")
    result["start"] = e["start"].get("dateTime") or e["start"].get("date")
    result["end"] = e["end"].get("dateTime") or e["end"].get("date")
    if e.get("description"):
        result["description"] = shorten(html_to_text(e["description"])[1], 800)
    if e.get("attendees"):
        result["attendees"] = [
            f"{p.get('email')} ({p.get('responseStatus')})" for p in e["attendees"][:20]
        ]
    return result


@calendar.action("list_events", "List calendar events in a period.", Risk.READ)
async def _calendar_list(c: Client, a: Period) -> Any:
    found = await c.get(
        "/calendars/primary/events",
        timeMin=a.start,
        timeMax=a.end,
        q=a.query,
        singleEvents="true",
        orderBy="startTime",
        maxResults=50,
    )
    return [_event(e) for e in found.get("items", [])] or "No events in this period."


class NewEvent(ToolArgs):
    title: str = Field(max_length=300)
    start: str = Field(description="RFC 3339 time with offset")
    end: str = Field(description="RFC 3339 time with offset")
    description: str = Field(default="", max_length=8000)
    location: str = Field(default="", max_length=500)


@calendar.action(
    "create_event",
    "Add an event to your own calendar, without guests.",
    Risk.WRITE,
    lambda a: f'add "{a["title"]}" at {a["start"]}',
)
async def _calendar_create(c: Client, a: NewEvent) -> Any:
    body = {
        "summary": a.title,
        "description": a.description,
        "location": a.location,
        "start": {"dateTime": a.start},
        "end": {"dateTime": a.end},
    }
    return _event(await c.post("/calendars/primary/events", body))


class Invite(NewEvent):
    attendees: list[str] = Field(
        min_length=1, max_length=50, description="Email addresses to invite"
    )


@calendar.action(
    "invite_people",
    "Create an event and email invitations to guests.",
    Risk.SEND,
    lambda a: f'invite {", ".join(a["attendees"])} to "{a["title"]}" at {a["start"]}',
)
async def _calendar_invite(c: Client, a: Invite) -> Any:
    body = {
        "summary": a.title,
        "description": a.description,
        "location": a.location,
        "start": {"dateTime": a.start},
        "end": {"dateTime": a.end},
        "attendees": [{"email": e} for e in a.attendees],
    }
    return _event(
        await c.request(
            "POST", "/calendars/primary/events", params={"sendUpdates": "all"}, json=body
        )
    )


class EventId(ToolArgs):
    event_id: str = Field(pattern=r"^[A-Za-z0-9_@.-]{1,1024}$")


@calendar.action(
    "delete_event",
    "Delete an event. Guests are notified.",
    Risk.DESTRUCTIVE,
    lambda a: f"delete the event {a['event_id']}",
)
async def _calendar_delete(c: Client, a: EventId) -> Any:
    await c.request(
        "DELETE", f"/calendars/primary/events/{a.event_id}", params={"sendUpdates": "all"}
    )
    return "Event deleted."
