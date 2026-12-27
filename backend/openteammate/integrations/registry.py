"""Known integrations, and how to open an authenticated session with a connected account."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import httpx

from ..models import Connection, User, utcnow
from ..security.net import USER_AGENT, guarded_client
from .base import Client, IntegrationError, Provider
from .github import github
from .google import calendar, gmail
from .mailbox import mailbox
from .messaging import discord, slack, telegram
from .microsoft import outlook, teams
from .work import gitlab, jira, linear, notion

if TYPE_CHECKING:
    from ..services import Services

PROVIDERS: dict[str, Provider] = {
    p.key: p
    for p in (
        gmail,
        outlook,
        mailbox,
        calendar,
        slack,
        teams,
        discord,
        telegram,
        github,
        gitlab,
        jira,
        linear,
        notion,
    )
}

_refresh_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def http_client(
    provider: Provider, config: dict[str, Any], secret: dict[str, Any]
) -> httpx.AsyncClient:
    """Fixed vendor addresses use a plain client. Addresses that users type go through the guard,
    unless an administrator connected them."""
    kwargs: dict[str, Any] = {
        "base_url": provider.base_url(config),
        "headers": {"User-Agent": USER_AGENT, **provider.headers(secret)},
        "timeout": httpx.Timeout(30, connect=10),
        "follow_redirects": False,
    }
    if config.get("url") and not config.get("allow_private"):
        return guarded_client(**kwargs)
    return httpx.AsyncClient(**kwargs)


async def fresh_secret(services: Services, connection: Connection) -> dict[str, Any]:
    """The decrypted credentials, renewed first when they are about to expire."""
    secret: dict[str, Any] = services.vault.decrypt(
        connection.secret, f"connection:{connection.id}"
    )
    if connection.expires_at and connection.expires_at < utcnow() + timedelta(minutes=2):
        secret = await _refresh(services, connection, secret)
    return secret


async def effective_config(services: Services, connection: Connection) -> dict[str, Any]:
    """The stored settings, plus whether the owner may reach the local network right now."""
    async with services.db.read() as session:
        owner = await session.get(User, connection.user_id)
    return {**connection.config, "allow_private": bool(owner and owner.role == "admin")}


@asynccontextmanager
async def open_connection(services: Services, connection: Connection) -> AsyncIterator[Client]:
    """Yield a ready client. Marks the connection as broken when its credentials are refused."""
    provider = PROVIDERS[connection.provider]
    config = await effective_config(services, connection)

    async def refresh() -> dict[str, Any]:
        return provider.headers(await _refresh(services, connection, secret))

    try:
        secret = await fresh_secret(services, connection)
        async with http_client(provider, config, secret) as http:
            renew = refresh if secret.get("refresh_token") else None
            yield Client(connection, secret, http, renew, config)
    except IntegrationError as exc:
        if exc.auth:
            await set_status(services, connection.id, "error", str(exc))
        raise


async def set_status(services: Services, connection_id: str, status: str, error: str = "") -> None:
    async with services.tx() as tx:
        row = await tx.session.get(Connection, connection_id)
        if row:
            if status == "error" and row.status != "error":
                name = PROVIDERS[row.provider].name
                tx.notify(
                    row.user_id,
                    "connection",
                    f"{name} needs to be reconnected",
                    error,
                    "/integrations",
                )
                tx.record(
                    row.user_id, "integration.error", f"{name}: {error}", connection_id=row.id
                )
            row.status = status
            row.last_error = error
            row.last_checked_at = utcnow()
            tx.live(row.user_id, "integration")


async def _refresh(
    services: Services, connection: Connection, secret: dict[str, Any]
) -> dict[str, Any]:
    """Get a new access token. Serialized, because some providers rotate the refresh token too."""
    from .oauth import refresh_tokens

    async with _refresh_locks[connection.id]:
        async with services.db.read() as session:
            row = await session.get(Connection, connection.id)
        if row is None:
            raise IntegrationError("This account was disconnected", auth=True)
        if row.secret != connection.secret:  # someone else just refreshed it
            connection.secret, connection.expires_at = row.secret, row.expires_at
            return dict(services.vault.decrypt(row.secret, f"connection:{row.id}"))
        if not secret.get("refresh_token"):
            raise IntegrationError("The sign-in has expired. Connect the account again.", auth=True)
        fresh, expires_at = await refresh_tokens(services, PROVIDERS[connection.provider], secret)
        async with services.db.write() as session:
            row = await session.get_one(Connection, connection.id)
            row.secret = services.vault.encrypt(fresh, f"connection:{row.id}")
            row.expires_at = expires_at
            connection.secret, connection.expires_at = row.secret, row.expires_at
        return fresh
