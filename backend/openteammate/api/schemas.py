"""Shapes shared by several routers."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Level = Literal["read_only", "assisted", "autonomous"]
RiskName = Literal["internal", "read", "workspace", "write", "send", "destructive"]
TaskStatusName = Literal[
    "pending",
    "queued",
    "running",
    "waiting_subtasks",
    "waiting_approval",
    "needs_attention",
    "completed",
    "failed",
    "cancelled",
]
#: Empty until the call has been matched to a tool, and for tools that do not exist.
CallRisk = RiskName | Literal[""]
CallStatusName = Literal[
    "requested",
    "awaiting_approval",
    "running",
    "waiting",
    "succeeded",
    "failed",
    "denied",
    "rejected",
    "interrupted",
]


class In(BaseModel):
    """Request bodies. Unknown fields are an error, so typos do not pass silently."""

    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Ok(BaseModel):
    ok: bool = True


class AttachmentOut(Out):
    id: str
    filename: str
    media_type: str
    size: int
    created_at: datetime
    readable: bool = False


class ToolCallOut(Out):
    id: str
    name: str
    source: str
    risk: CallRisk
    status: CallStatusName
    summary: str
    arguments: dict[str, Any]
    result: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class PlanStepOut(BaseModel):
    title: str
    status: Literal["pending", "in_progress", "done", "skipped"] = "pending"


class TaskOut(Out):
    id: str
    kind: str
    title: str
    status: TaskStatusName
    status_reason: str
    progress: int
    plan: list[PlanStepOut]
    agent_id: str | None
    parent_id: str | None
    conversation_id: str | None
    project_id: str | None
    automation_id: str | None
    branch: str
    attempt: int
    max_attempts: int
    steps_used: int
    tokens_in: int
    tokens_out: int
    saw_untrusted: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    last_activity_at: datetime


class ApprovalOut(Out):
    id: str
    task_id: str
    agent_id: str | None
    tool: str
    summary: str
    risk: RiskName
    reason: str
    arguments: dict[str, Any]
    parameters: dict[str, Any]
    edited: bool
    status: Literal["pending", "approved", "rejected", "withdrawn"]
    note: str
    created_at: datetime
    decided_at: datetime | None


class EventOut(Out):
    id: int
    actor: str
    agent_id: str | None
    task_id: str | None
    type: str
    message: str
    data: dict[str, Any]
    created_at: datetime
