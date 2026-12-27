"""Who is asking, and what they may touch.

Every endpoint gets its user from ``CurrentUser`` and loads rows through ``owned``. A row that
belongs to someone else is reported as missing, so ids cannot be probed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any, Protocol

from fastapi import Depends
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from ..models import AuthSession, User, utcnow
from ..security.auth import hash_token
from ..services import Services

logger = logging.getLogger(__name__)

COOKIE = "openteammate_session"
SESSION_DAYS = 30
#: A page on another site cannot add this header without a CORS preflight, which we never allow.
CSRF_HEADER = "x-openteammate"
SAFE = {"GET", "HEAD", "OPTIONS"}
#: What a personal API token may change. Approvals, permissions, credentials and accounts need a
#: signed-in person, so a tool that got hold of a token cannot approve its own requests.
TOKEN_WRITES = ("/api/conversations", "/api/tasks", "/api/attachments", "/api/messages")


class ApiError(Exception):
    """An expected failure. ``detail`` is shown to the user as is."""

    def __init__(self, status: int, detail: str, *, errors: dict[str, str] | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.errors = errors or {}


def not_found(what: str = "This") -> ApiError:
    return ApiError(404, f"{what} does not exist or was deleted")


@dataclass
class Actor:
    user: User
    session_id: str
    kind: str


def get_services(connection: HTTPConnection) -> Services:
    services: Services = connection.app.state.services
    return services


Svc = Annotated[Services, Depends(get_services)]


async def authenticate(connection: HTTPConnection, services: Services) -> Actor | None:
    """Resolve the session cookie or bearer token."""
    scheme, _, bearer = connection.headers.get("authorization", "").partition(" ")
    token = bearer.strip() if scheme.lower() == "bearer" else connection.cookies.get(COOKIE, "")
    if not token:
        return None
    now = utcnow()
    async with services.db.read() as session:
        row = (
            await session.execute(
                select(AuthSession, User)
                .join(User, User.id == AuthSession.user_id)
                .where(AuthSession.token_hash == hash_token(token), AuthSession.expires_at > now)
            )
        ).first()
    if row is None:
        return None
    login, user = row
    if not user.is_active or (login.kind == "api") != (scheme.lower() == "bearer"):
        return None
    if now - login.last_seen_at > timedelta(minutes=5):
        values: dict[str, Any] = {"last_seen_at": now}
        if login.kind == "browser":
            values["expires_at"] = now + timedelta(days=SESSION_DAYS)
        async with services.db.write() as session:
            await session.execute(
                update(AuthSession).where(AuthSession.id == login.id).values(**values)
            )
    return Actor(user, login.id, login.kind)


def check_origin(connection: HTTPConnection, services: Services) -> None:
    """Refuse browser requests that did not come from our own pages."""
    origin = connection.headers.get("origin")
    if origin and origin not in services.settings.origins:
        logger.warning("refused a request from another origin", extra={"origin": origin})
        raise ApiError(
            403,
            f"OpenTeammate does not accept requests from {origin[:200]}. If this is the address you use "
            "to open it, set OPENTEAMMATE_PUBLIC_URL to that address and restart.",
        )


async def current_actor(connection: HTTPConnection, services: Svc) -> Actor:
    actor = await authenticate(connection, services)
    if actor is None:
        raise ApiError(401, "Sign in to continue")
    method = connection.scope.get("method", "GET")
    if method not in SAFE:
        if actor.kind == "browser":
            check_origin(connection, services)
            if CSRF_HEADER not in connection.headers:
                raise ApiError(403, "The request is missing the X-OpenTeammate header")
        elif not connection.url.path.startswith(TOKEN_WRITES):
            raise ApiError(403, "API tokens cannot change this. Sign in with a browser instead.")
    return actor


CurrentActor = Annotated[Actor, Depends(current_actor)]


def current_user(actor: CurrentActor) -> User:
    return actor.user


CurrentUser = Annotated[User, Depends(current_user)]


def admin_user(user: CurrentUser) -> User:
    if user.role != "admin":
        raise ApiError(403, "Only an administrator can do this")
    return user


AdminUser = Annotated[User, Depends(admin_user)]


class _Owned(Protocol):
    user_id: Any


async def owned[T: _Owned](
    session: AsyncSession, model: type[T], row_id: str, user: User, what: str = "This"
) -> T:
    """Load a row that belongs to ``user``, or answer 404."""
    row = await session.get(model, row_id)
    if row is None or row.user_id != user.id:
        raise not_found(what)
    return row
