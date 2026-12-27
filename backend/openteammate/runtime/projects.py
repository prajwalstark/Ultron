"""Turns a project row into something the workspace manager can clone and push."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Connection, Project, Task
from ..workspaces import GitAuth, Repo

if TYPE_CHECKING:
    from ..services import Services


async def repo_for(services: Services, session: AsyncSession, project: Project) -> Repo | None:
    if not project.repo_url:
        return None
    auth = None
    if project.connection_id:
        connection = await session.get(Connection, project.connection_id)
        if connection and connection.user_id == project.user_id:
            secret = services.vault.decrypt(connection.secret, f"connection:{connection.id}")
            token = secret.get("access_token") or secret.get("token") or ""
            username = {"github": "x-access-token", "gitlab": "oauth2"}.get(connection.provider, "")
            if token and username:
                auth = GitAuth(username, token)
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
