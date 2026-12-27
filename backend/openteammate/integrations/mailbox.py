"""Any mailbox over IMAP and SMTP: no OAuth app or developer account needed."""

from __future__ import annotations

import asyncio
import email
import email.policy
import email.utils
import imaplib
import re
import smtplib
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import EmailMessage
from typing import Any

from pydantic import Field

from ..models import Risk
from ..security.net import BlockedAddressError, resolve_public
from ..tools.base import ToolArgs
from ..tools.web import html_to_text
from .base import AuthField, AuthMethod, Client, IntegrationError, PollResult, Provider, shorten
from .google import Compose, compose, matches_email

mailbox = Provider(
    "email",
    "Email (IMAP)",
    category="Email",
    blurb="Any mailbox, using its IMAP and SMTP servers.",
    base_url="https://localhost",
    headers=lambda secret: {},
    auth=(
        AuthMethod(
            "password",
            "Address and app password",
            guide=(
                "Find the IMAP and SMTP server names in your provider's help pages.",
                "If you use two-step verification, create an app password and enter it here instead of "
                "your normal one.",
            ),
            fields=(
                AuthField("username", "Email address", placeholder="you@example.com"),
                AuthField("password", "App password", secret=True),
                AuthField("imap_host", "IMAP server", placeholder="imap.example.com"),
                AuthField("imap_port", "IMAP port", default="993"),
                AuthField("smtp_host", "SMTP server", placeholder="smtp.example.com"),
                AuthField(
                    "smtp_port", "SMTP port", default="465", help="465 for TLS, 587 for STARTTLS"
                ),
            ),
        ),
    ),
)


async def _check_hosts(c: Client) -> None:
    """Members may only reach public mail servers; administrators may use one on the local network."""
    if c.config.get("allow_private"):
        return
    try:
        for kind in ("imap", "smtp"):
            await resolve_public(str(c.config[f"{kind}_host"]), int(c.config[f"{kind}_port"]))
    except BlockedAddressError as exc:
        raise IntegrationError(str(exc)) from exc


@contextmanager
def _imap(c: Client) -> Iterator[imaplib.IMAP4]:
    context = ssl.create_default_context()
    host, port = str(c.config["imap_host"]), int(c.config["imap_port"])
    try:
        box: imaplib.IMAP4
        if port == 143:
            box = imaplib.IMAP4(host, port, timeout=30)
            box.starttls(context)
        else:
            box = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=30)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise IntegrationError(
            f"Could not connect to {host}:{port} ({type(exc).__name__})"
        ) from exc
    try:
        box.login(str(c.config["username"]), str(c.secret["password"]))
        yield box
    except imaplib.IMAP4.error as exc:
        raise IntegrationError(f"The mail server refused: {str(exc)[:200]}", auth=True) from exc
    except OSError as exc:
        raise IntegrationError("The connection to the mail server was lost") from exc
    finally:
        try:
            box.logout()
        except (OSError, imaplib.IMAP4.error):
            pass


def _smtp_send(c: Client, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    host, port = str(c.config["smtp_host"]), int(c.config["smtp_port"])
    try:
        if port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls(context=context)
        with server:
            server.login(str(c.config["username"]), str(c.secret["password"]))
            server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise IntegrationError(f"Could not send through {host}: {str(exc)[:200]}") from exc


def _parse(uid: str, raw: bytes, flags: str = "", *, body: bool = False) -> dict[str, Any]:
    message = email.message_from_bytes(raw, policy=email.policy.default)
    urgent = (
        str(message.get("Importance", "")).lower() == "high"
        or str(message.get("X-Priority", ""))[:1] == "1"
    )
    result: dict[str, Any] = {
        "uid": uid,
        "from": str(message.get("From", "")),
        "to": str(message.get("To", "")),
        "subject": str(message.get("Subject", "")),
        "date": str(message.get("Date", "")),
        "message_id": str(message.get("Message-ID", "")),
        "unread": "\\Seen" not in flags,
        "important": urgent or "\\Flagged" in flags,
    }
    if body:
        part = message.get_body(preferencelist=("plain", "html"))
        text = ""
        if part is not None:
            try:
                text = str(part.get_content())
            except (LookupError, ValueError, KeyError):
                text = ""
            if part.get_content_type() == "text/html":
                text = html_to_text(text)[1]
        result["body"] = shorten(text, 15_000)
        result["attachments"] = [a.get_filename() or "unnamed" for a in message.iter_attachments()]
    return result


def _fetch(box: imaplib.IMAP4, uids: list[str], *, body: bool = False) -> list[dict[str, Any]]:
    what = "(FLAGS BODY.PEEK[])" if body else "(FLAGS BODY.PEEK[HEADER])"
    result = []
    for uid in uids:
        _, data = box.uid("FETCH", uid, what)
        for item in data or []:
            if isinstance(item, tuple):
                result.append(_parse(uid, item[1], item[0].decode(errors="replace"), body=body))
    return result


@mailbox.identify
async def _account(c: Client) -> str:
    await _check_hosts(c)

    def check() -> None:
        with _imap(c) as box:
            box.select("INBOX", readonly=True)

    await asyncio.to_thread(check)
    return str(c.config["username"])


class SearchMail(ToolArgs):
    text: str = Field(
        default="", max_length=200, description="Words in the message; empty lists the newest"
    )
    sender: str = Field(default="", max_length=200)
    unread_only: bool = False
    limit: int = Field(default=10, ge=1, le=25)


def _quoted(value: str) -> str:
    return '"' + re.sub(r'[\\"\r\n]', " ", value) + '"'


@mailbox.action("search_messages", "Search or list email in the inbox.", Risk.READ)
async def _search(c: Client, a: SearchMail) -> Any:
    await _check_hosts(c)

    def run() -> list[dict[str, Any]]:
        criteria = ["UNSEEN"] if a.unread_only else ["ALL"]
        if a.sender:
            criteria += ["FROM", _quoted(a.sender)]
        if a.text:
            criteria += ["TEXT", _quoted(a.text)]
        with _imap(c) as box:
            box.select("INBOX", readonly=True)
            if any(not x.isascii() for x in criteria):
                raise IntegrationError("Search with plain ASCII words on this mailbox")
            _, data = box.uid("SEARCH", *criteria)
            uids = (data[0] or b"").decode().split()[-a.limit :]
            return list(reversed(_fetch(box, uids)))

    return await asyncio.to_thread(run) or "No messages match."


class Uid(ToolArgs):
    uid: str = Field(pattern=r"^\d{1,20}$")


@mailbox.action("read_message", "Read one email in full.", Risk.READ)
async def _read(c: Client, a: Uid) -> Any:
    await _check_hosts(c)

    def run() -> list[dict[str, Any]]:
        with _imap(c) as box:
            box.select("INBOX", readonly=True)
            return _fetch(box, [a.uid], body=True)

    found = await asyncio.to_thread(run)
    if not found:
        raise IntegrationError("That message does not exist")
    return found[0]


class MailboxCompose(Compose):
    reply_to_message_id: str = Field(default="", description="message_id of the email this answers")


def _build(c: Client, a: Compose) -> EmailMessage:
    message = compose(a, sender=str(c.config["username"]))
    message["Message-ID"] = email.utils.make_msgid(
        domain=str(c.config["username"]).rsplit("@", 1)[-1]
    )
    message["Date"] = email.utils.formatdate(localtime=False)
    if a.reply_to_message_id:
        clean = re.sub(r"[\r\n]", "", a.reply_to_message_id)
        message["In-Reply-To"] = clean
        message["References"] = clean
    return message


def _to(a: dict[str, Any]) -> str:
    return f'to {", ".join(a["to"])}: "{a["subject"]}"'


@mailbox.action(
    "create_draft",
    "Save an email as a draft without sending it.",
    Risk.WRITE,
    lambda a: f"save a draft {_to(a)}",
)
async def _draft(c: Client, a: MailboxCompose) -> Any:
    await _check_hosts(c)
    message = _build(c, a)

    def run() -> str:
        with _imap(c) as box:
            _, folders = box.list()
            name = "Drafts"
            for raw in folders or []:
                line = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
                if "\\Drafts" in line and (match := re.search(r'"([^"]+)"\s*$|(\S+)\s*$', line)):
                    name = match.group(1) or match.group(2)
            status, detail = box.append(f'"{name}"', "(\\Draft)", None, message.as_bytes())
            if status != "OK" and b"TRYCREATE" in b" ".join(x for x in detail if x):
                box.create(f'"{name}"')  # a new mailbox may not have the folder yet
                status, detail = box.append(f'"{name}"', "(\\Draft)", None, message.as_bytes())
            if status != "OK":
                raise IntegrationError(f"Could not save the draft: {detail}")
            return name

    return f"Draft saved in {await asyncio.to_thread(run)}. It was not sent."


@mailbox.action("send_message", "Send an email.", Risk.SEND, lambda a: f"send an email {_to(a)}")
async def _send(c: Client, a: MailboxCompose) -> Any:
    await _check_hosts(c)
    await asyncio.to_thread(_smtp_send, c, _build(c, a))
    return "Sent."


class Flag(Uid):
    read: bool | None = None
    flagged: bool | None = None


@mailbox.action(
    "flag_message", "Mark an email as read, unread, flagged or not flagged.", Risk.WRITE
)
async def _flag(c: Client, a: Flag) -> Any:
    await _check_hosts(c)

    def run() -> None:
        with _imap(c) as box:
            box.select("INBOX")
            for value, flag in ((a.read, "\\Seen"), (a.flagged, "\\Flagged")):
                if value is not None:
                    box.uid("STORE", a.uid, "+FLAGS" if value else "-FLAGS", f"({flag})")

    await asyncio.to_thread(run)
    return "Updated."


@mailbox.poller("email")
async def _poll(c: Client, config: dict[str, Any], state: dict[str, Any]) -> PollResult:
    await _check_hosts(c)

    def run() -> PollResult:
        with _imap(c) as box:
            box.select("INBOX", readonly=True)
            validity = str((box.response("UIDVALIDITY")[1] or [b""])[0] or "")
            last = int(state.get("uid", 0))
            known = state.get("validity") == validity and "uid" in state
            _, data = box.uid("SEARCH", "UID", f"{last + 1 if known else 1}:*")
            uids = [int(u) for u in (data[0] or b"").split()]
            newest = max([*uids, last if known else 0], default=0)
            if not known:  # first check, or the server renumbered the mailbox: start from now
                return [], {"uid": newest, "validity": validity}
            fresh = sorted(u for u in uids if u > last)[:25]
            mails = _fetch(box, [str(u) for u in fresh], body=True)
            events = [
                {
                    "key": f"email:{validity}:{m['uid']}",
                    "summary": f"Email from {m['from']}: {m['subject']}",
                    "payload": m,
                }
                for m in mails
                if matches_email(config, m)
            ]
            return events, {"uid": max([*fresh, last]), "validity": validity}

    return await asyncio.to_thread(run)
