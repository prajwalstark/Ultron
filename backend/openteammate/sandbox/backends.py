"""Sandbox backends: bubblewrap, Docker, and a separate runner container."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path

import httpx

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
        args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]  # noqa: S108  # nosec B108 - private to the sandbox
        args += ["--bind", str(workspace), "/workspace", "--chdir", "/workspace", "--clearenv"]
        path_env = ":".join([*(p for p in self._extra if p.endswith("/bin")), BASE_PATH])
        env = {"PATH": path_env, "HOME": "/tmp", "LANG": "C.UTF-8", "CI": "true", **GIT_ENV}  # noqa: S108  # nosec B108 - private to the sandbox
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
        args += ["--read-only", "--tmpfs", "/tmp:rw,exec,size=512m"]  # noqa: S108  # nosec B108 - private to the sandbox
        args += ["--user", f"{os.getuid()}:{os.getgid()}"]
        args += ["--mount", f"type=bind,src={workspace},dst=/workspace", "--workdir", "/workspace"]
        for key, value in {"HOME": "/tmp", "CI": "true", **GIT_ENV}.items():  # noqa: S108  # nosec B108 - private to the sandbox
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
                "build it with `docker build -t openteammate-sandbox deploy/sandbox`"
            )
        return await _smoke_test(self)


class RunnerSandbox:
    """The Docker Compose setup: a separate container that holds only the workspaces."""

    name = "runner"
    description = (
        "A separate container with no network, no credentials and no access to the database. "
        "It can see only task workspaces."
    )

    def __init__(self, settings: Settings) -> None:
        self._url = settings.sandbox_runner_url
        self._token = settings.sandbox_runner_token
        self._root = settings.workspaces_dir

    async def run(self, workspace: Path, command: str, *, timeout: int) -> ExecResult:
        relative = workspace.relative_to(self._root)
        try:
            async with httpx.AsyncClient(timeout=timeout + 15, trust_env=False) as client:
                response = await client.post(
                    f"{self._url}/run",
                    json={"workspace": str(relative), "command": command, "timeout": timeout},
                    headers={"Authorization": f"Bearer {self._token}"},
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SandboxUnavailableError(f"The sandbox runner did not respond: {exc}") from exc
        data = response.json()
        return ExecResult(data["exit_code"], data["output"], data["timed_out"], data["seconds"])

    async def check(self) -> str | None:
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                response = await client.get(
                    f"{self._url}/health", headers={"Authorization": f"Bearer {self._token}"}
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            return f"the runner at {self._url} did not respond ({type(exc).__name__})"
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
    if settings.sandbox == "runner" or (settings.sandbox == "auto" and settings.sandbox_runner_url):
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
