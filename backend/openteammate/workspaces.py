"""Isolated working copies for agents, and the git plumbing behind them.

Each project has a bare repository in ``repos/`` that only the backend touches. A task works in its
own clone under ``workspaces/``, which the agent can change freely, including its ``.git``
directory. A hostile ``.git/config`` can run programs, so:

* once the agent has had the workspace, git runs on it only inside the sandbox, or, when there is
  no sandbox (and so no way for an agent to touch ``.git``), directly with hooks disabled;
* credentials are used only with the bare repository, passed through the environment, and never
  written to disk or placed in a workspace.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
import re
import shlex
import shutil
import stat
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .config import Settings
from .sandbox.backends import GIT_ENV, DisabledSandbox
from .sandbox.base import ExecResult, Sandbox, run_process

logger = logging.getLogger(__name__)

SAFE_GIT = [
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "protocol.ext.allow=never",
]
_REF = re.compile(r"^(?![-/.])(?!.*(?:\.\.|//|@\{|\.lock(?:/|$)))[A-Za-z0-9._/-]{1,200}(?<![/.])$")


class WorkspaceError(Exception):
    """A git or file operation failed; the message is safe to show."""


def valid_ref(name: str) -> bool:
    return bool(_REF.match(name))


@dataclass
class GitAuth:
    username: str
    password: str


@dataclass
class Repo:
    """What the workspace manager needs to know about a project."""

    id: str
    url: str
    default_branch: str
    auth: GitAuth | None = None


class WorkspaceManager:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.root = settings.workspaces_dir
        self.sandbox: Sandbox = DisabledSandbox("The sandbox has not started yet.")
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def path(self, workspace_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9-]{1,120}", workspace_id):
            raise WorkspaceError("invalid workspace")
        return self.root / workspace_id

    def _mirror(self, repo_id: str) -> Path:
        return self._settings.repos_dir / f"{repo_id}.git"

    def _env(self, auth: GitAuth | None, url: str) -> dict[str, str]:
        env = {
            k: v for k, v in os.environ.items() if not k.startswith(("OPENTEAMMATE_", "GIT_CONFIG"))
        }
        env |= GIT_ENV
        env |= {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "https:http:file",
            "GIT_ASKPASS": "true",
            "LC_ALL": "C.UTF-8",
        }
        if auth and urlsplit(url).scheme in ("https", "http"):
            parts = urlsplit(url)
            basic = base64.b64encode(f"{auth.username}:{auth.password}".encode()).decode()
            env |= {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"http.{parts.scheme}://{parts.netloc}/.extraHeader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
            }
        return env

    async def _git(
        self, *args: str, cwd: Path, auth: GitAuth | None = None, url: str = "", timeout: int = 600
    ) -> str:
        result = await run_process(
            ["git", *SAFE_GIT, *args], cwd=cwd, env=self._env(auth, url), timeout=timeout
        )
        if result.exit_code != 0:
            detail = "timed out" if result.timed_out else result.output.strip()[-800:]
            if auth:
                detail = detail.replace(auth.password, "[redacted]")
            raise WorkspaceError(f"git {args[0]} failed: {detail}")
        return result.output

    async def sync(self, repo: Repo) -> str:
        """Fetch the project into its bare repository. Returns the default branch."""
        async with self._locks[repo.id]:
            mirror = self._mirror(repo.id)
            if not (mirror / "HEAD").exists():
                mirror.mkdir(parents=True, exist_ok=True)
                await self._git("init", "--bare", "--quiet", ".", cwd=mirror)
            await self._git(
                "fetch",
                "--prune",
                "--no-tags",
                "--quiet",
                repo.url,
                "+refs/heads/*:refs/heads/*",
                cwd=mirror,
                auth=repo.auth,
                url=repo.url,
            )
            branches = (
                await self._git(
                    "for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=mirror
                )
            ).split()
            if not branches:
                raise WorkspaceError(
                    "The repository has no branches yet; push a first commit to it."
                )
            if repo.default_branch in branches:
                return repo.default_branch
            if repo.default_branch:
                raise WorkspaceError(f"The repository has no branch named {repo.default_branch}")
            head = await self._git(
                "ls-remote", "--symref", repo.url, "HEAD", cwd=mirror, auth=repo.auth, url=repo.url
            )
            match = re.search(r"^ref: refs/heads/(\S+)\s+HEAD", head, re.MULTILINE)
            if match and match.group(1) in branches:
                return match.group(1)
            return next((b for b in ("main", "master") if b in branches), branches[0])

    async def prepare(self, workspace_id: str, repo: Repo | None, branch: str) -> Path:
        """Create the workspace if needed. Existing work in it is kept."""
        path = self.path(workspace_id)
        async with self._locks[workspace_id]:
            if path.exists():
                return path
            if repo is None:
                path.mkdir(parents=True)
                return path
            base = await self.sync(repo)
            building = path.with_name(path.name + "-tmp")
            shutil.rmtree(building, ignore_errors=True)
            await self._git(
                "clone",
                "--quiet",
                "--no-hardlinks",
                "--branch",
                base,
                str(self._mirror(repo.id)),
                str(building),
                cwd=self.root,
            )
            await self._git("checkout", "--quiet", "-b", branch, cwd=building)
            # The remote would point at a host path; agents push through a tool instead.
            await self._git("remote", "remove", "origin", cwd=building)
            await self._git("update-ref", "refs/openteammate/base", "HEAD", cwd=building)
            building.rename(path)
            return path

    async def git(self, workspace: Path, args: list[str], *, timeout: int = 120) -> ExecResult:
        """Run git on a workspace an agent may have tampered with."""
        if not (workspace / ".git").is_dir():
            raise WorkspaceError("This workspace is not a git repository")
        if isinstance(self.sandbox, DisabledSandbox):
            return await run_process(
                ["git", *SAFE_GIT, *args], cwd=workspace, env=self._env(None, ""), timeout=timeout
            )
        command = shlex.join(["git", *SAFE_GIT, *args])
        return await self.sandbox.run(workspace, command, timeout=timeout)

    async def diff(self, workspace: Path) -> str:
        """Everything changed since the task started, committed or not."""
        if not (workspace / ".git").is_dir():
            return ""
        await self.git(workspace, ["add", "--all", "--intent-to-add"])
        result = await self.git(
            workspace,
            ["diff", "--no-color", "--no-ext-diff", "--no-textconv", "refs/openteammate/base"],
        )
        if result.exit_code != 0:
            raise WorkspaceError(f"git diff failed: {result.output[-400:]}")
        return result.output

    async def _bundle(self, workspace: Path, branch: str) -> Path:
        """Export a branch as a self-contained file.

        Fetching from the workspace directly would trust its ``.git``: a symlink or an
        ``objects/info/alternates`` file there could point git at another repository on this host.
        """
        result = await self.git(
            workspace, ["bundle", "create", "openteammate.bundle", f"refs/heads/{branch}"]
        )
        bundle = workspace / "openteammate.bundle"
        if result.exit_code != 0 or bundle.is_symlink() or not bundle.is_file():
            raise WorkspaceError(f"Could not export the branch: {result.output.strip()[-400:]}")
        return bundle

    async def push(self, workspace: Path, repo: Repo, branch: str) -> str:
        """Publish the task branch: bundle -> bare repository -> remote. Returns the commit."""
        if not valid_ref(branch):
            raise WorkspaceError("invalid branch name")
        bundle = await self._bundle(workspace, branch)
        async with self._locks[repo.id]:
            mirror = self._mirror(repo.id)
            local = f"refs/openteammate/{branch}"
            await self._git(
                "fetch",
                "--quiet",
                "--no-tags",
                str(bundle),
                f"+refs/heads/{branch}:{local}",
                cwd=mirror,
            )
            bundle.unlink(missing_ok=True)
            commit = (await self._git("rev-parse", local, cwd=mirror)).strip()
            await self._git(
                "push",
                "--quiet",
                repo.url,
                f"{local}:refs/heads/{branch}",
                cwd=mirror,
                auth=repo.auth,
                url=repo.url,
            )
            return commit

    def remove(self, workspace_id: str) -> None:
        delete_tree(self.path(workspace_id))

    def remove_repo(self, repo_id: str) -> None:
        if re.fullmatch(r"[0-9a-f]{32}", repo_id):
            shutil.rmtree(self._mirror(repo_id), ignore_errors=True)

    def stale(self, days: int) -> list[str]:
        """Workspaces untouched for ``days`` days."""
        limit = time.time() - days * 86400
        return [p.name for p in self.root.iterdir() if p.is_dir() and p.stat().st_mtime < limit]


def delete_tree(top: Path) -> None:
    """Delete a folder, including parts that a command has made read-only."""
    waiting = [top]
    while waiting:
        folder = waiting.pop()
        with contextlib.suppress(OSError):
            folder.chmod(0o700)
            with os.scandir(folder) as entries:
                waiting += [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False)]
    shutil.rmtree(top, ignore_errors=True)
    if top.exists():
        logger.warning("a workspace could not be deleted completely")


def resolve_inside(root: Path, name: str, *, write: bool = False) -> Path:
    """Map a path from the model to a real path inside ``root``, following symlinks first."""
    name = name.strip().strip("\"'") or "."
    # What `pwd` prints, which depends on the sandbox.
    for top in ("/workspace", str(root)):
        if name == top or name.startswith(top + "/"):
            name = name[len(top) :].lstrip("/") or "."
    if name.startswith("/") or "\x00" in name:
        raise WorkspaceError("Use a path relative to the workspace")
    base = root.resolve()
    target = (base / name).resolve()
    if target != base and base not in target.parents:
        raise WorkspaceError("That path is outside the workspace")
    if write and any(part.lower() == ".git" for part in target.relative_to(base).parts):
        raise WorkspaceError("The .git directory cannot be edited; use the git tools")
    return target


def read_inside(root: Path, name: str, limit: int) -> bytes:
    """Read a regular file below ``root`` without following any link.

    Each folder is opened relative to the one before it, so a command that runs at the same time
    cannot swap a folder for a link to somewhere else between a check and the read.
    """
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or ".." in parts or "\x00" in name:
        raise WorkspaceError("That path is outside the workspace")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            child = os.open(part, flags if last else flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise WorkspaceError("That is not a regular file")
        if info.st_size > limit:
            raise WorkspaceError("That file is too large to download")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read(limit)
    except OSError as exc:
        raise WorkspaceError("That file does not exist") from exc
    finally:
        os.close(fd)
