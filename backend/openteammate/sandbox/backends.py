"""Sandbox backends: bubblewrap, Docker, and a separate runner container."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from ..config import Settings
from .base import ExecResult, Sandbox, SandboxUnavailableError, run_process

logger = logging.getLogger(__name__)

GIT_ENV = {
    "GIT_AUTHOR_NAME": "OpenTeammate",
    "GIT_AUTHOR_EMAIL": "agent@openteammate.local",
    "GIT_COMMITTER_NAME": "OpenTeammate",
    "GIT_COMMITTER_EMAIL": "agent@openteammate.local",
    "GIT_TERMINAL_PROMPT": "0",
}
BASE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


async def _smoke_test(sandbox: Sandbox) -> str | None:
    with tempfile.TemporaryDirectory(prefix="ot-sandbox-") as name:
        try:
            result = await sandbox.run(Path(name), "echo ready > probe && cat probe", timeout=60)
        except (OSError, SandboxUnavailableError) as exc:
            return str(exc)
    if result.exit_code == 0 and result.output.strip() == "ready":
        return None
    return result.output.strip()[-400:] or "the test command failed"


class BubblewrapSandbox:
    """Linux namespaces: no network, read-only system, only the workspace is writable."""

    name = "bwrap"
    description = (
        "Linux namespaces via bubblewrap. Commands see a read-only system and one writable "
        "workspace, and have no network unless you allow it. Memory is not capped."
    )

    def __init__(self, settings: Settings) -> None:
        self._network = settings.sandbox_network
        self._extra = [p for p in settings.sandbox_extra_ro_paths.split(":") if p]

    def argv(self, workspace: Path, command: str, timeout: int) -> list[str]:
        args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL"]
        if self._network:
            args.append("--share-net")
        for path in ("/usr", "/opt"):
            args += ["--ro-bind-try", path, path]
        for path in ("/bin", "/sbin", "/lib", "/lib32", "/lib64"):
            if Path(path).is_symlink():
                args += ["--symlink", str(Path(path).readlink()), path]
            else:
                args += ["--ro-bind-try", path, path]
        etc = ["alternatives", "ssl", "ca-certificates", "ld.so.cache", "passwd", "group"]
        if self._network:
            etc += ["resolv.conf", "hosts", "nsswitch.conf"]
        for name in etc:
            args += ["--ro-bind-try", f"/etc/{name}", f"/etc/{name}"]
        for path in self._extra:
            args += ["--ro-bind", path, path]
        args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]  # noqa: S108 - inside the sandbox  # nosec B108
        args += ["--bind", str(workspace), "/workspace", "--chdir", "/workspace", "--clearenv"]
        path_env = ":".join([*(p for p in self._extra if p.endswith("/bin")), BASE_PATH])
        env = {"PATH": path_env, "HOME": "/tmp", "LANG": "C.UTF-8", "CI": "true", **GIT_ENV}  # noqa: S108 - inside the sandbox  # nosec B108
        for key, value in env.items():
            args += ["--setenv", key, value]
        # CPU seconds, file size (1 GB) and process count bound a runaway command.
        limits = f"ulimit -t {timeout * 4} -f 1048576 -u 1024 2>/dev/null; "
        return [*args, "--", "/bin/bash", "-c", limits + 'exec /bin/bash -c "$1"', "_", command]

    async def run(self, workspace: Path, command: str, *, timeout: int) -> ExecResult:
        return await run_process(self.argv(workspace, command, timeout), timeout=timeout)

    async def check(self) -> str | None:
        if not shutil.which("bwrap"):
            return "bubblewrap is not installed"
        return await _smoke_test(self)


class DockerSandbox:
    """A fresh, locked-down container for every command."""

    name = "docker"
    description = (
        "A throwaway Docker container per command, with all capabilities dropped, limits on "
        "memory, CPU and processes, and no network unless you allow it."
    )

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def argv(self, workspace: Path, command: str, name: str) -> list[str]:
        s = self._settings
        args = ["docker", "run", "--rm", "--name", name, "--init", "--cap-drop", "ALL"]
        args += ["--security-opt", "no-new-privileges", "--pids-limit", "512"]
        args += ["--memory", f"{s.sandbox_memory_mb}m", "--memory-swap", f"{s.sandbox_memory_mb}m"]
        args += [
            "--cpus",
            str(s.sandbox_cpus),
            "--network",
            "bridge" if s.sandbox_network else "none",
        ]
        args += ["--read-only", "--tmpfs", "/tmp:rw,exec,size=512m"]  # noqa: S108 - inside the sandbox  # nosec B108
        args += ["--user", f"{os.getuid()}:{os.getgid()}"]
        args += ["--mount", f"type=bind,src={workspace},dst=/workspace", "--workdir", "/workspace"]
        for key, value in {"HOME": "/tmp", "CI": "true", **GIT_ENV}.items():  # noqa: S108 - inside the sandbox  # nosec B108
            args += ["--env", f"{key}={value}"]
        return [*args, "--entrypoint", "/bin/bash", s.sandbox_image, "-c", command]

    async def run(self, workspace: Path, command: str, *, timeout: int) -> ExecResult:
        name = f"openteammate-{uuid.uuid4().hex[:12]}"
        finished = False
        try:
            result = await run_process(self.argv(workspace, command, name), timeout=timeout)
            finished = not result.timed_out
            return result
        finally:
            if not finished:  # killing the docker CLI does not stop the container
                await asyncio.shield(run_process(["docker", "kill", name], timeout=20))

    async def check(self) -> str | None:
        if not shutil.which("docker"):
            return "the docker command is not installed"
        image = await run_process(
            ["docker", "image", "inspect", "--format", "ok", self._settings.sandbox_image],
            timeout=20,
        )
        if image.exit_code != 0:
            return (
                f"the image {self._settings.sandbox_image} is missing or Docker is not running; "
                "build it with `docker build -t openteammate-sandbox -f deploy/sandbox/Dockerfile .`"
            )
        return await _smoke_test(self)


class RunnerSandbox:
    """The Docker Compose setup: a separate container that holds only the workspaces."""

    name = "runner"

    def __init__(self, settings: Settings) -> None:
        self._socket = settings.sandbox_runner_socket
        self._root = settings.workspaces_dir
        self._network = False

    @property
    def description(self) -> str:
        network = "It can reach the network." if self._network else "It has no network."
        return (
            "A separate container without credentials or access to the database. Every command "
            f"runs as a user of its own and sees only its task. {network}"
        )

    async def _ask(self, line: bytes, timeout: int) -> dict[str, Any]:
        try:
            async with asyncio.timeout(timeout):
                reader, writer = await asyncio.open_unix_connection(self._socket, limit=2**20)
                try:
                    writer.write(line + b"\n")
                    await writer.drain()
                    answer = await reader.readline()
                finally:
                    writer.close()  # the runner stops the command when it is still going
            data: dict[str, Any] = json.loads(answer)
        except (OSError, TimeoutError, ValueError) as exc:
            detail = str(exc) or type(exc).__name__
            raise SandboxUnavailableError(f"The sandbox did not respond: {detail}") from exc
        if "error" in data:
            raise SandboxUnavailableError(f"The sandbox refused the command: {data['error']}")
        self._network = bool(data.pop("network"))
        return data

    async def run(self, workspace: Path, command: str, *, timeout: int) -> ExecResult:
        job = {
            "workspace": str(workspace.relative_to(self._root)),
            "command": command,
            "timeout": timeout,
            "env": GIT_ENV,
        }
        # Longer than the command may take, because it can wait for a free place first.
        return ExecResult(**await self._ask(json.dumps(job).encode(), timeout * 2 + 60))

    async def check(self) -> str | None:
        try:
            await self._ask(b"hello", 10)
        except SandboxUnavailableError as exc:
            return str(exc)
        return None


class DisabledSandbox:
    """Used when nothing can isolate commands. Refusing is the only safe answer."""

    name = "none"
    description = "Commands are switched off. Agents can still read and edit files."

    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def run(self, workspace: Path, command: str, *, timeout: int) -> ExecResult:
        raise SandboxUnavailableError(self.reason)

    async def check(self) -> str | None:
        return self.reason


async def create_sandbox(settings: Settings) -> Sandbox:
    """Pick the configured backend, or the first one that works in ``auto`` mode."""
    if settings.sandbox == "none":
        return DisabledSandbox("Running commands is switched off (OPENTEAMMATE_SANDBOX=none).")
    candidates: list[Sandbox] = []
    if settings.sandbox == "runner" or (
        settings.sandbox == "auto" and settings.sandbox_runner_socket
    ):
        candidates.append(RunnerSandbox(settings))
    if settings.sandbox in ("bwrap", "auto"):
        candidates.append(BubblewrapSandbox(settings))
    if settings.sandbox in ("docker", "auto"):
        candidates.append(DockerSandbox(settings))
    problems = []
    for candidate in candidates:
        problem = await candidate.check()
        if problem is None:
            logger.info("sandbox ready", extra={"backend": candidate.name})
            return candidate
        problems.append(f"{candidate.name}: {problem}")
    if settings.sandbox == "runner":
        return candidates[0]  # it may still be starting; each call reports its own failure
    reason = "No sandbox is available, so commands are switched off. " + "; ".join(problems)
    logger.warning(reason)
    return DisabledSandbox(reason)
