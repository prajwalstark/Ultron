"""Assembles the exact set of tools one agent may use for one task."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from sqlalchemy import select

from ..models import (
    Agent,
    Connection,
    McpServer,
    McpTool,
    PermissionLevel,
    RestTool,
    Task,
    ToolGrant,
)
from ..runtime.policy import Decision, decide
from . import core, files, web  # noqa: F401 - registers the built-in tools
from .base import BUILTIN, ToolSpec

if TYPE_CHECKING:
    from ..services import Services

logger = logging.getLogger(__name__)

#: Sets a person can switch on for an agent. "core" is always on.
TOOLSETS: dict[str, tuple[str, str]] = {
    "files": ("Files", "Read, search and edit files in the task's own workspace"),
    "shell": ("Commands", "Run commands and tests inside the sandbox"),
    "git": ("Git", "Review changes, commit, and push a branch"),
    "web": ("Web", "Read public web pages and search"),
    "tasks": ("Tasks", "See and create tasks, and set reminders"),
}


@dataclass
class Toolbox:
    tools: dict[str, ToolSpec]
    pre_authorized: set[str]


def safe_name(*parts: str) -> str:
    """Model APIs accept only [a-zA-Z0-9_-], up to 64 characters."""
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", "_".join(parts)).strip("_")[:64]


async def build_toolbox(
    services: Services, agent: Agent, task: Task, level: PermissionLevel
) -> Toolbox:
    """Tools the policy would refuse outright are left out, so the model never sees them."""
    from ..integrations.registry import PROVIDERS
    from ..integrations.rest import rest_spec
    from ..mcp_client.manager import mcp_spec
    from ..runtime.tasks import MAX_DEPTH

    found: list[tuple[ToolSpec, bool]] = []
    sets = {"core", *agent.toolsets}
    if task.kind != "chat":
        sets.add("task")
    if agent.can_delegate and task.depth < MAX_DEPTH:
        sets.add("teamwork")

    async with services.db.read() as session:
        grants = list(
            await session.scalars(select(ToolGrant).where(ToolGrant.agent_id == agent.id))
        )
        pre = {(g.source, g.source_id, g.tool) for g in grants if g.pre_authorized}
        for spec in BUILTIN.values():
            if spec.toolset not in sets:
                continue
            if spec.name == "web_search" and not services.settings.searxng_url:
                continue
            if spec.toolset == "git" and not task.project_id:
                continue
            found.append((spec, ("builtin", "", spec.name) in pre))

        by_source: dict[tuple[str, str], set[str]] = {}
        for grant in grants:
            by_source.setdefault((grant.source, grant.source_id), set()).add(grant.tool)

        for (source, source_id), names in sorted(by_source.items()):
            if source == "integration":
                connection = await session.get(Connection, source_id)
                if (
                    not connection
                    or connection.user_id != agent.user_id
                    or connection.status != "connected"
                ):
                    continue
                provider = PROVIDERS.get(connection.provider)
                specs = provider.tool_specs(connection) if provider else []
            elif source == "mcp":
                server = await session.get(McpServer, source_id)
                if not server or server.user_id != agent.user_id or not server.enabled:
                    continue
                rows = await session.scalars(
                    select(McpTool).where(
                        McpTool.server_id == source_id,
                        McpTool.changed.is_(False),
                        McpTool.missing.is_(False),
                    )
                )
                specs = [mcp_spec(server, row) for row in rows]
            elif source == "rest":
                rest = await session.get(RestTool, source_id)
                specs = [rest_spec(rest)] if rest and rest.user_id == agent.user_id else []
            else:
                continue
            found += [(s, (source, source_id, s.label) in pre) for s in specs if s.label in names]

    tools: dict[str, ToolSpec] = {}
    pre_authorized: set[str] = set()
    for spec, is_pre in found:
        if decide(level, spec.risk, pre_authorized=is_pre) is Decision.DENY:
            continue
        name, suffix = spec.name, 2
        while name in tools:  # e.g. two connected GitHub accounts
            name = f"{spec.name[:60]}_{suffix}"
            suffix += 1
        tools[name] = replace(spec, name=name) if name != spec.name else spec
        if is_pre:
            pre_authorized.add(name)
    return Toolbox(tools, pre_authorized)
