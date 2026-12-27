"""Where agent-written commands run. They never run directly on the host."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

HEAD_LIMIT = 20_000
TAIL_LIMIT = 60_000


class SandboxUnavailableError(Exception):
    """No isolation is available, so commands are refused."""


@dataclass
class ExecResult:
    exit_code: int | None
    output: str
    timed_out: bool = False
    seconds: float = 0.0


class Sandbox(Protocol):
    name: str

    @property
    def description(self) -> str:
        """What this backend does and does not enforce, shown in Settings."""
        ...

    async def run(self, workspace: Path, command: str, *, timeout: int) -> ExecResult: ...

    async def check(self) -> str | None:
        """Return a problem description, or None when the sandbox works."""
        ...


class _Collector:
    """Keeps the start and end of a command's output within a fixed amount of memory."""

    def __init__(self) -> None:
        self.head = bytearray()
        self.tail = bytearray()
        self.dropped = 0

    def add(self, data: bytes) -> None:
        room = HEAD_LIMIT - len(self.head)
        if room > 0:
            self.head += data[:room]
            data = data[room:]
        self.tail += data
        if len(self.tail) > TAIL_LIMIT:
            cut = len(self.tail) - TAIL_LIMIT
            self.dropped += cut
            del self.tail[:cut]

    def text(self) -> str:
        middle = f"\n[... {self.dropped:,} bytes omitted ...]\n".encode() if self.dropped else b""
        return (bytes(self.head) + middle + bytes(self.tail)).decode(errors="replace")


async def run_process(
    argv: list[str],
    *,
    timeout: int,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    user: int | None = None,
) -> ExecResult:
    """Run ``argv`` (no shell) in its own process group and collect bounded output.

    With ``user``, it runs as that user and a group of the same number, in no other group.
    """
    # Left out when they are not needed: uvloop, which the application uses, does not know them.
    options: dict[str, Any] = (
        {} if user is None else {"user": user, "group": user, "extra_groups": []}
    )
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
        **options,
    )
    collected = _Collector()

    async def pump() -> None:
        assert process.stdout is not None  # noqa: S101 - narrows the type; stdout is a pipe above
        while chunk := await process.stdout.read(65536):
            collected.add(chunk)

    timed_out = False
    try:
        await asyncio.wait_for(asyncio.gather(pump(), process.wait()), timeout)
    except TimeoutError:
        timed_out = True
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), 5)
    return ExecResult(
        exit_code=None if timed_out else process.returncode,
        output=collected.text(),
        timed_out=timed_out,
        seconds=round(time.monotonic() - started, 2),
    )
