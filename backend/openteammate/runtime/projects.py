"""Turns a project row into something the workspace manager can clone and push."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from ..integrations.base import IntegrationError
from ..integrations.registry import fresh_secret
from ..models import Connection, Project, Task, User
from ..security.net import BlockedAddressError, resolve_public
from ..workspaces import GitAuth, Repo, WorkspaceError

if TYPE_CHECKING:
    from ..services import Services


async def check_repo_url(url: str, *, admin: bool) -> None:
    """Raise ``WorkspaceError`` unless this person may clone from ``url``."""
    parts = urlsplit(url)
    if parts.username or parts.password:
        raise WorkspaceError("Remove the user name and password; connect the account instead")
    if admin:
        if parts.scheme not in ("https", "http", "file") or not (parts.hostname or parts.path):
            raise WorkspaceError("Enter an address that starts with https://")
        return
    if parts.scheme != "https" or not parts.hostname:
        raise WorkspaceError("Enter an address that starts with https://")
    try:
        await resolve_public(parts.hostname, parts.port or 443)
    except BlockedAddressError as exc:
        raise WorkspaceError(str(exc)) from exc


def _git_host(connection: Connection) -> str:
    """The only host a connection's token may be sent to."""
    if connection.provider == "github":
        return "github.com"
    return urlsplit(str(connection.config.get("url") or "https://gitlab.com")).netloc.lower()


async def repo_for(services: Services, session: AsyncSession, project: Project) -> Repo | None:
    if not project.repo_url:
        return None
    owner = await session.get(User, project.user_id)
    await check_repo_url(project.repo_url, admin=bool(owner and owner.role == "admin"))
    auth = None
    connection = (
        await session.get(Connection, project.connection_id) if project.connection_id else None
    )
    username = {"github": "x-access-token", "gitlab": "oauth2"}.get(
        connection.provider if connection else ""
    )
    if (
        connection
        and username
        and connection.user_id == project.user_id
        and urlsplit(project.repo_url).netloc.lower() == _git_host(connection)
    ):
        try:
            secret = await fresh_secret(services, connection)
        except IntegrationError as exc:
            raise WorkspaceError(str(exc)) from exc
        auth = GitAuth(username, secret.get("access_token") or secret.get("token") or "")
    return Repo(project.id, project.repo_url, project.default_branch, auth)


def workspace_id(task: Task) -> str:
    """Chats keep one workspace per conversation and teammate; tasks each get their own."""
    if task.kind == "chat" and task.conversation_id and task.agent_id:
        return f"chat-{task.conversation_id}-{task.agent_id}"
    return f"task-{task.id}"


def branch_name(task: Task) -> str:
    if task.kind == "chat" and task.conversation_id:
        return f"openteammate/chat-{task.conversation_id[:8]}-{(task.agent_id or '')[:4]}"
    slug = re.sub(r"[^a-z0-9]+", "-", task.title.lower()).strip("-")[:40].strip("-") or "work"
    return f"openteammate/{slug}-{task.id[:6]}"
