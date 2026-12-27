"""Chat apps: Slack, Discord and Telegram."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ..models import Risk
from ..tools.base import ToolArgs
from .base import AuthField, AuthMethod, Client, IntegrationError, OAuth2, Provider, pick, shorten


class NoArgs(ToolArgs):
    pass


# --- Slack ------------------------------------------------------------------------------------

_SLACK_SCOPES = (
    "channels:read",
    "channels:history",
    "groups:read",
    "groups:history",
    "chat:write",
    "users:read",
)

slack = Provider(
    "slack",
    "Slack",
    category="Messaging",
    blurb="Read channels and post messages as your teammate.",
    base_url="https://slack.com/api",
    auth=(
        AuthMethod(
            "token",
            "Bot token",
            guide=(
                "Open api.slack.com/apps and create an app from scratch in your workspace.",
                f"Under OAuth & Permissions, add these bot token scopes: {', '.join(_SLACK_SCOPES)}.",
                "Install the app to your workspace and paste the bot token here.",
                "Invite the app to each channel it should read or post in.",
            ),
            fields=(AuthField("token", "Bot token", secret=True, placeholder="xoxb-..."),),
        ),
        AuthMethod(
            "oauth2",
            "Add to Slack",
            guide=(
                "Open api.slack.com/apps and create an app from scratch.",
                "Under OAuth & Permissions, add the redirect address shown here. Slack requires https.",
                "Copy the client ID and client secret from Basic Information into the form.",
            ),
            oauth=OAuth2(
                authorize_url="https://slack.com/oauth/v2/authorize",
                token_url="https://slack.com/api/oauth.v2.access",  # noqa: S106
                scopes=_SLACK_SCOPES,
                scope_separator=",",
                pkce=False,
                console_url="https://api.slack.com/apps",
            ),
        ),
    ),
)


async def _slack(
    c: Client, method: str, body: dict[str, Any] | None = None, **params: Any
) -> dict[str, Any]:
    """Slack answers 200 even for errors; the real status is in the body."""
    answer = (
        await c.post(f"/{method}", body)
        if body is not None
        else await c.get(f"/{method}", **params)
    )
    if not answer.get("ok"):
        code = str(answer.get("error", "unknown_error"))
        hint = {
            "not_in_channel": "Invite the app to the channel first.",
            "channel_not_found": "There is no such channel, or the app is not in it.",
            "missing_scope": f"The app needs the scope {answer.get('needed', '')}.",
        }.get(code, "")
        auth = code in (
            "invalid_auth",
            "token_revoked",
            "account_inactive",
            "token_expired",
            "not_authed",
        )
        raise IntegrationError(f"Slack refused: {code}. {hint}".strip(), auth=auth)
    return dict(answer)


@slack.identify
async def _slack_account(c: Client) -> str:
    me = await _slack(c, "auth.test", {})
    return f"{me['team']} ({me['user']})"


@slack.action("list_channels", "List channels the app can see.", Risk.READ)
async def _slack_channels(c: Client, a: NoArgs) -> Any:
    found = await _slack(
        c,
        "conversations.list",
        types="public_channel,private_channel",
        exclude_archived="true",
        limit=200,
    )
    return [pick(x, "id", "name", "is_member", "topic.value") for x in found["channels"]]


class SlackChannel(ToolArgs):
    channel: str = Field(pattern=r"^[A-Z0-9]{3,30}$", description="Channel ID from list_channels")


class SlackHistory(SlackChannel):
    limit: int = Field(default=30, ge=1, le=100)
    thread_ts: str = Field(
        default="", pattern=r"^[\d.]*$", description="Read this thread instead of the channel"
    )


@slack.action("read_channel", "Read recent messages in a channel or thread.", Risk.READ)
async def _slack_history(c: Client, a: SlackHistory) -> Any:
    if a.thread_ts:
        found = await _slack(
            c, "conversations.replies", channel=a.channel, ts=a.thread_ts, limit=a.limit
        )
    else:
        found = await _slack(c, "conversations.history", channel=a.channel, limit=a.limit)
    return [
        {**pick(m, "ts", "thread_ts", "user", "reply_count"), "text": shorten(m.get("text"), 1500)}
        for m in found["messages"]
    ] or "No messages."


class SlackPost(SlackChannel):
    text: str = Field(min_length=1, max_length=30_000)
    thread_ts: str = Field(default="", pattern=r"^[\d.]*$", description="Reply in this thread")


@slack.action(
    "post_message",
    "Post a message in a channel or thread.",
    Risk.SEND,
    lambda a: f'post in {a["channel"]}: "{a["text"][:200]}"',
)
async def _slack_post(c: Client, a: SlackPost) -> Any:
    body = {"channel": a.channel, "text": a.text, "unfurl_links": False}
    if a.thread_ts:
        body["thread_ts"] = a.thread_ts
    return pick(await _slack(c, "chat.postMessage", body), "ts", "channel")


# --- Discord ----------------------------------------------------------------------------------

discord = Provider(
    "discord",
    "Discord",
    category="Messaging",
    blurb="Read channels and post messages through a bot.",
    base_url="https://discord.com/api/v10",
    headers=lambda s: {"Authorization": f"Bot {s.get('token', '')}"},
    auth=(
        AuthMethod(
            "token",
            "Bot token",
            guide=(
                "Open discord.com/developers/applications and create an application.",
                "Under Bot, turn on Message Content Intent, then reset and copy the token.",
                "Under OAuth2, make an invite link with the bot scope and the permissions View Channels, "
                "Read Message History and Send Messages. Open it to add the bot to your server.",
            ),
            fields=(AuthField("token", "Bot token", secret=True),),
        ),
    ),
)


@discord.identify
async def _discord_account(c: Client) -> str:
    return str((await c.get("/users/@me"))["username"])


@discord.action("list_channels", "List text channels in your servers.", Risk.READ)
async def _discord_channels(c: Client, a: NoArgs) -> Any:
    result = []
    for guild in (await c.get("/users/@me/guilds"))[:20]:
        for channel in await c.get(f"/guilds/{guild['id']}/channels"):
            if channel["type"] in (0, 5):
                result.append(
                    {"id": channel["id"], "server": guild["name"], "channel": channel["name"]}
                )
    return result


class DiscordChannel(ToolArgs):
    channel_id: str = Field(pattern=r"^\d{5,25}$")


@discord.action("read_channel", "Read recent messages in a channel.", Risk.READ)
async def _discord_read(c: Client, a: DiscordChannel) -> Any:
    rows = await c.get(f"/channels/{a.channel_id}/messages", limit=40)
    return [
        {
            "id": m["id"],
            "by": m["author"]["username"],
            "at": m["timestamp"],
            "text": shorten(m["content"], 1500),
        }
        for m in rows
    ]


class DiscordPost(DiscordChannel):
    text: str = Field(min_length=1, max_length=2000)


@discord.action(
    "post_message",
    "Post a message in a channel.",
    Risk.SEND,
    lambda a: f'post in a channel: "{a["text"][:200]}"',
)
async def _discord_post(c: Client, a: DiscordPost) -> Any:
    # No mentions are parsed, so a message cannot ping everyone by accident.
    body = {"content": a.text, "allowed_mentions": {"parse": []}}
    return pick(await c.post(f"/channels/{a.channel_id}/messages", body), "id", "channel_id")


# --- Telegram ---------------------------------------------------------------------------------

telegram = Provider(
    "telegram",
    "Telegram",
    category="Messaging",
    blurb="Send messages and read what people write to your bot.",
    base_url="https://api.telegram.org",
    headers=lambda s: {},
    auth=(
        AuthMethod(
            "token",
            "Bot token",
            guide=(
                "In Telegram, message @BotFather, send /newbot and follow the steps.",
                "Paste the token it gives you here.",
                "Send your new bot a message, so it is allowed to write to you.",
            ),
            fields=(AuthField("token", "Bot token", secret=True, placeholder="123456:ABC..."),),
        ),
    ),
)


async def _telegram(c: Client, method: str, **body: Any) -> Any:
    token = str(c.secret.get("token", ""))
    if not all(ch.isalnum() or ch in ":_-" for ch in token):
        raise IntegrationError("That is not a Telegram bot token", auth=True)
    try:
        answer = await c.post(f"/bot{token}/{method}", body)
    except IntegrationError as exc:
        raise IntegrationError(str(exc).replace(token, "[token]"), auth=exc.auth) from None
    if not answer.get("ok"):
        raise IntegrationError(f"Telegram refused: {answer.get('description', '')}")
    return answer["result"]


@telegram.identify
async def _telegram_account(c: Client) -> str:
    return f"@{(await _telegram(c, 'getMe'))['username']}"


@telegram.action(
    "read_messages", "Read recent messages people sent to the bot, with their chat IDs.", Risk.READ
)
async def _telegram_read(c: Client, a: NoArgs) -> Any:
    updates = await _telegram(c, "getUpdates", limit=50, allowed_updates=["message"])
    return [
        {
            "chat_id": m["chat"]["id"],
            "from": (m.get("from") or {}).get("first_name", ""),
            "chat": m["chat"].get("title") or m["chat"].get("username") or "private",
            "text": shorten(m.get("text") or m.get("caption"), 1500),
        }
        for u in updates
        if (m := u.get("message"))
    ] or "No recent messages. Send the bot a message first."


class TelegramPost(ToolArgs):
    chat_id: int = Field(description="Chat ID from read_messages")
    text: str = Field(min_length=1, max_length=4000)


@telegram.action(
    "send_message",
    "Send a message to a chat.",
    Risk.SEND,
    lambda a: f'message chat {a["chat_id"]}: "{a["text"][:200]}"',
)
async def _telegram_send(c: Client, a: TelegramPost) -> Any:
    sent = await _telegram(c, "sendMessage", chat_id=a.chat_id, text=a.text)
    return {"message_id": sent["message_id"], "status": "Sent."}
