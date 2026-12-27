"""Decides whether a tool call runs, waits for a person, or is refused.

The decision depends only on the tool's risk, the agent's permission level and grants the user
made. Nothing the model writes can influence it.
"""

from __future__ import annotations

import enum

from ..models import PermissionLevel, Risk


class Decision(enum.StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


_MATRIX: dict[PermissionLevel, dict[Risk, Decision]] = {
    PermissionLevel.READ_ONLY: {
        Risk.INTERNAL: Decision.ALLOW,
        Risk.READ: Decision.ALLOW,
        Risk.WORKSPACE: Decision.DENY,
        Risk.WRITE: Decision.DENY,
        Risk.SEND: Decision.DENY,
        Risk.DESTRUCTIVE: Decision.DENY,
    },
    PermissionLevel.ASSISTED: {
        Risk.INTERNAL: Decision.ALLOW,
        Risk.READ: Decision.ALLOW,
        Risk.WORKSPACE: Decision.ALLOW,
        Risk.WRITE: Decision.ASK,
        Risk.SEND: Decision.ASK,
        Risk.DESTRUCTIVE: Decision.ASK,
    },
    PermissionLevel.AUTONOMOUS: {
        Risk.INTERNAL: Decision.ALLOW,
        Risk.READ: Decision.ALLOW,
        Risk.WORKSPACE: Decision.ALLOW,
        Risk.WRITE: Decision.ALLOW,
        Risk.SEND: Decision.ASK,
        Risk.DESTRUCTIVE: Decision.ASK,
    },
}


def effective_level(agent_level: str, ceiling: str) -> PermissionLevel:
    """The lower of the agent's own level and the limit inherited from whoever delegated."""
    return min(PermissionLevel(agent_level), PermissionLevel(ceiling), key=lambda level: level.rank)


def decide(level: PermissionLevel, risk: Risk, *, pre_authorized: bool = False) -> Decision:
    """Pre-authorization lets an autonomous agent send without asking. It never covers
    destructive actions."""
    decision = _MATRIX[level][risk]
    if (
        decision is Decision.ASK
        and level is PermissionLevel.AUTONOMOUS
        and risk is Risk.SEND
        and pre_authorized
    ):
        return Decision.ALLOW
    return decision


def reason(risk: Risk) -> str:
    """Why a person is being asked, in plain words."""
    return {
        Risk.WRITE: "This changes data in a connected app.",
        Risk.SEND: "This reaches people or systems outside OpenTeammate.",
        Risk.DESTRUCTIVE: "This cannot be undone.",
    }.get(risk, "")
