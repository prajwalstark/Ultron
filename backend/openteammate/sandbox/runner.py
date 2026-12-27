"""Runs agent commands inside the sandbox container.

The application sends one JSON line per command over a Unix socket and gets one JSON line back.
Every command runs as a user of its own, which owns the workspace only for that time. It can
therefore not read another task's files, talk to this process, or leave anything running.

This file and ``base.py`` are copied into the sandbox image, so they use only the standard library.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import socket
import stat
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable, Coroutine
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .base import ExecResult, run_process

logger = logging.getLogger("openteammate.sandbox")

#: The users that commands run as. More commands than this wait for a free one.
FIRST_USER = 20_000
USERS = 64
MAX_TIMEOUT = 3600
MAX_REQUEST = 1024 * 1024
SHARED_FOLDERS = ("/tmp", "/var/tmp", "/dev/shm")  # noqa: S108 - only cleaned  # nosec B108
_NAME = re.compile(r"[a-z0-9-]{1,120}")


class BadRequestError(Exception):
    """The request is malformed; the message says how."""


@dataclass(frozen=True)
class Job:
    workspace: str
    command: str
    timeout: int
    env: dict[str, str]


def parse(line: bytes) -> Job:
    try:
        data = json.loads(line)
        job = Job(
            workspace=str(data["workspace"]),
            command=str(data["command"]),
            timeout=int(data["timeout"]),
            env={str(k): str(v) for k, v in dict(data.get("env") or {}).items()},
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise BadRequestError("not a valid request") from exc
    if not _NAME.fullmatch(job.workspace):
        raise BadRequestError("invalid workspace")
    if not 1 <= job.timeout <= MAX_TIMEOUT:
        raise BadRequestError("invalid timeout")
    return job


def hand_over(folder: Path, uid: int, gid: int) -> None:
    """Give a folder and everything in it to another user, without following links.

    The folder itself comes last when it goes back, so an interrupted run is noticed at startup.
    """

    def give(name: str, dir_fd: int) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.chown(name, uid, gid, dir_fd=dir_fd, follow_symlinks=False)

    for _, folders, files, fd in os.fwalk(folder, follow_symlinks=False):
        for name in (*folders, *files):
            give(name, fd)
    os.chown(folder, uid, gid)


def has_processes(uid: int) -> bool:
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            with contextlib.suppress(OSError):
                if entry.stat().st_uid == uid:
                    return True
    return False


async def stop_all(uid: int) -> None:
    """End every process of a user, including those that detached from the command."""
    for _ in range(100):
        if not has_processes(uid):
            return
        # Reaches all of them at once, so a process that keeps forking cannot get ahead.
        await run_process(["/bin/bash", "-c", "kill -9 -1"], timeout=10, user=uid)
        await asyncio.sleep(0.02)
    raise RuntimeError(f"processes of user {uid} do not stop")


async def completed(work: Coroutine[Any, Any, None]) -> None:
    """Wait until the work is done, even when the caller gives up in between."""
    task = asyncio.ensure_future(work)
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def clean_shared(uid: int) -> None:
    """Remove what a command left in the folders that all commands can write to."""
    for shared in SHARED_FOLDERS:
        with contextlib.suppress(OSError):
            for entry in Path(shared).iterdir():
                with contextlib.suppress(OSError):
                    if entry.lstat().st_uid != uid:
                        continue
                    if stat.S_ISDIR(entry.lstat().st_mode):
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink()


def has_network() -> bool:
    """Whether commands can reach anything beyond this container."""
    return len(Path("/proc/net/route").read_text().splitlines()) > 1


class Runner:
    def __init__(self, root: Path) -> None:
        self.root = root
        owner = root.stat()
        self.uid, self.gid = owner.st_uid, owner.st_gid
        self._users: asyncio.Queue[int] = asyncio.Queue()
        for number in range(USERS):
            self._users.put_nowait(FIRST_USER + number)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def prepare(self) -> None:
        """Let commands pass through the root folder, and recover from an interrupted run."""
        self.root.chmod(0o711)
        for folder in self.root.iterdir():
            if folder.is_dir() and not folder.is_symlink() and folder.stat().st_uid != self.uid:
                logger.warning("taking back a workspace after an interrupted run")
                hand_over(folder, self.uid, self.gid)

    async def run(self, job: Job) -> ExecResult:
        folder = self.root / job.workspace
        if folder.is_symlink() or not folder.is_dir():
            raise BadRequestError("there is no such workspace")
        async with self._locks[job.workspace]:
            user = await self._users.get()
            try:
                return await self._run_as(user, folder, job)
            finally:
                self._users.put_nowait(user)

    async def _run_as(self, user: int, folder: Path, job: Job) -> ExecResult:
        home = Path(tempfile.mkdtemp(prefix="home-"))
        try:
            os.chown(home, user, user)
            await completed(asyncio.to_thread(self._lend, folder, user))
            return await run_process(
                # CPU seconds, file size (1 GB) and processes bound a runaway command. If memory
                # runs out, the system ends the command and not this process. What the command
                # left running holds its output open, so it is ended with it.
                [
                    "/bin/bash",
                    "-c",
                    f"ulimit -t {job.timeout * 4} -f 1048576 -u 1024; "
                    "echo 1000 > /proc/self/oom_score_adj; "
                    '/bin/bash -c "$1"; code=$?; kill -9 -1; exit $code',
                    "_",
                    job.command,
                ],
                timeout=job.timeout,
                cwd=folder,
                env={
                    "PATH": os.environ.get("PATH", os.defpath),
                    "LANG": "C.UTF-8",
                    "CI": "true",
                    **job.env,
                    "HOME": str(home),
                    "TMPDIR": str(home),
                },
                user=user,
            )
        finally:
            await completed(self._take_back(user, folder, home))

    def _lend(self, folder: Path, user: int) -> None:
        hand_over(folder, user, self.gid)
        # The application stays in the group, so it can show files while a command runs.
        folder.chmod(0o750)

    async def _take_back(self, user: int, folder: Path, home: Path) -> None:
        await stop_all(user)
        # Shared memory outlives the processes that made it.
        await run_process(["ipcrm", "--all"], timeout=10, user=user)
        await asyncio.to_thread(hand_over, folder, self.uid, self.gid)
        await asyncio.to_thread(shutil.rmtree, home, True)
        await asyncio.to_thread(clean_shared, user)

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        answer: dict[str, object]
        try:
            line = await reader.readline()
            if line.strip() == b"hello":
                answer = {}
            else:
                answer = await self._answer(parse(line), reader)
            answer["network"] = has_network()
        except BadRequestError as exc:
            answer = {"error": str(exc)}
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("a command could not be run")
            answer = {"error": "the sandbox failed; its log says why"}
        with contextlib.suppress(ConnectionError):
            writer.write(json.dumps(answer).encode() + b"\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

    async def _answer(self, job: Job, reader: asyncio.StreamReader) -> dict[str, object]:
        """Run the command, and stop it when the application hangs up."""
        command = asyncio.ensure_future(self.run(job))
        gone = asyncio.ensure_future(reader.read(1))
        await asyncio.wait({command, gone}, return_when=asyncio.FIRST_COMPLETED)
        if not command.done():
            command.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await command
            raise BadRequestError("the application hung up")
        gone.cancel()
        return asdict(command.result())


async def self_test(runner: Runner) -> None:
    """Fail at startup, and not at the first command, when the container lacks a permission."""
    folder = runner.root / "self-test"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(mode=0o700)
    try:
        os.chown(folder, runner.uid, runner.gid)
        done = await runner.run(
            Job("self-test", "echo ready > probe && cat probe && id -u", 30, {})
        )
        if done.exit_code != 0 or done.output.split()[:1] != ["ready"]:
            raise RuntimeError(f"the test command failed: {done.output[-400:]}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def listen(path: Path, uid: int, gid: int) -> socket.socket:
    """Open the socket for the application alone. Commands run as other users."""
    path.unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    os.chown(path, uid, gid)
    path.chmod(0o600)
    return listener


async def main(path: Path, root: Path, ready: Callable[[], None] | None = None) -> None:
    runner = Runner(root)
    runner.prepare()
    await self_test(runner)
    server = await asyncio.start_unix_server(
        runner.serve, sock=listen(path, runner.uid, runner.gid), limit=MAX_REQUEST
    )
    logger.info("the sandbox is ready, %s", "with a network" if has_network() else "no network")
    if ready:
        ready()
    async with server:
        await server.serve_forever()


async def check(path: Path) -> None:
    """The health check of the container."""
    async with asyncio.timeout(5):
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(b"hello\n")
        answer = await reader.readline()
        writer.close()
    if "network" not in json.loads(answer):
        raise SystemExit("the sandbox does not answer")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    match sys.argv[1:]:
        case ["serve", where, root]:
            asyncio.run(main(Path(where), Path(root)))
        case ["check", where]:
            asyncio.run(check(Path(where)))
        case _:
            raise SystemExit("usage: runner serve SOCKET WORKSPACES | runner check SOCKET")
