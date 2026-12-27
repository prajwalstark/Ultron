"""What a task actually did, taken from the record of its tool calls.

The report is written by a model and can be wrong. The receipt is not: every line comes from a call
that OpenTeammate itself carried out or refused.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypedDict

from ..models import CallStatus, Risk, ToolCall


class CommandRun(TypedDict):
    command: str
    exit_code: int | None
    timed_out: bool
    test: bool


class ExternalAction(TypedDict):
    summary: str
    source: str
    risk: str
    status: str


class Receipt(TypedDict):
    files_changed: list[str]
    commands: list[CommandRun]
    #: True or False for the last test run, None when no tests ran.
    tests_passed: bool | None
    actions: list[ExternalAction]
    pages_read: list[str]
    failed_calls: int
    #: Started before a crash; whether they took effect is unknown.
    unknown_outcome: list[str]


EXTERNAL = (Risk.WRITE, Risk.SEND, Risk.DESTRUCTIVE)


def build_receipt(calls: Iterable[ToolCall]) -> Receipt:
    files: dict[str, None] = {}
    pages: dict[str, None] = {}
    receipt = Receipt(
        files_changed=[],
        commands=[],
        tests_passed=None,
        actions=[],
        pages_read=[],
        failed_calls=0,
        unknown_outcome=[],
    )
    for call in calls:
        data = call.data
        if call.status == CallStatus.INTERRUPTED and call.risk not in (
            "",
            Risk.INTERNAL,
            Risk.READ,
        ):
            receipt["unknown_outcome"].append(call.summary)
        if call.status == CallStatus.FAILED:
            receipt["failed_calls"] += 1
        if call.risk in EXTERNAL:
            receipt["actions"].append(
                ExternalAction(
                    summary=call.summary, source=call.source, risk=call.risk, status=call.status
                )
            )
        if "command" in data:
            receipt["commands"].append(
                CommandRun(
                    command=data["command"],
                    exit_code=data.get("exit_code"),
                    timed_out=bool(data.get("timed_out")),
                    test=bool(data.get("test")),
                )
            )
            if data.get("test"):
                receipt["tests_passed"] = call.status == CallStatus.SUCCEEDED
        if call.status == CallStatus.SUCCEEDED:
            if name := data.get("file"):
                files[str(name)] = None
            if url := data.get("url"):
                pages[str(url)] = None
    receipt["files_changed"] = list(files)
    receipt["pages_read"] = list(pages)
    return receipt
