"""Workspace files, commands and git."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from pydantic import Field

from ..models import Project, Risk
from ..sandbox.base import SandboxUnavailableError, run_process
from ..workspaces import WorkspaceError, resolve_inside
from .base import ToolArgs, ToolContext, ToolError, ToolOutput, clip, tool

MAX_READ = 2_000_000
SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    "target",
}


async def _path(ctx: ToolContext, name: str, *, write: bool = False) -> tuple[Path, Path]:
    try:
        root = await ctx.workspace()
        return root, resolve_inside(root, name, write=write)
    except WorkspaceError as exc:
        raise ToolError(str(exc)) from exc


def _read(path: Path) -> str:
    if not path.exists():
        raise ToolError("That file does not exist. Use list_files to see what does.")
    if path.is_dir():
        raise ToolError("That is a folder. Use list_files to see inside it.")
    if not path.is_file():
        raise ToolError("That is not a regular file")
    if path.stat().st_size > MAX_READ:
        raise ToolError("That file is too large to read; search it instead")
    raw = path.read_bytes()
    if b"\x00" in raw[:8000]:
        raise ToolError("That is a binary file")
    return raw.decode("utf-8", errors="replace")


class ListFiles(ToolArgs):
    path: str = Field(default=".", description="Folder, relative to the workspace")


@tool("list_files", "List files and folders in the workspace.", risk=Risk.READ, toolset="files")
async def list_files(ctx: ToolContext, args: ListFiles) -> str:
    root, base = await _path(ctx, args.path)
    if not base.is_dir():
        raise ToolError("That folder does not exist")

    def walk() -> list[str]:
        found: list[str] = []
        stack = [(base, 0)]
        while stack and len(found) < 400:
            folder, depth = stack.pop()
            for item in sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name), reverse=True):
                relative = item.relative_to(root.resolve()).as_posix()
                if item.is_dir() and not item.is_symlink():
                    if item.name in SKIP_DIRS:
                        continue
                    if depth < 3:
                        stack.append((item, depth + 1))
                    found.append(relative + "/")
                else:
                    found.append(relative)
        return sorted(found)

    names = await asyncio.to_thread(walk)
    note = "\n(only the first 400 entries are shown)" if len(names) >= 400 else ""
    return "\n".join(names) + note if names else "The folder is empty."


class ReadFile(ToolArgs):
    path: str = Field(description="File, relative to the workspace")
    start_line: int = Field(default=1, ge=1)
    max_lines: int = Field(default=400, ge=1, le=2000)


@tool(
    "read_file",
    "Read a text file from the workspace, with line numbers.",
    risk=Risk.READ,
    toolset="files",
)
async def read_file(ctx: ToolContext, args: ReadFile) -> str:
    _, path = await _path(ctx, args.path)
    lines = (await asyncio.to_thread(_read, path)).splitlines()
    chosen = lines[args.start_line - 1 : args.start_line - 1 + args.max_lines]
    if not chosen:
        return f"(the file has {len(lines)} lines)"
    body = "\n".join(f"{i:>5}  {ln}" for i, ln in enumerate(chosen, args.start_line))
    last = args.start_line + len(chosen) - 1
    return clip(
        body + (f"\n(lines {args.start_line}-{last} of {len(lines)})" if last < len(lines) else "")
    )


class SearchFiles(ToolArgs):
    pattern: str = Field(
        min_length=1, max_length=300, description="Text or regular expression to find"
    )
    path: str = Field(default=".", description="Folder to search")


@tool("search_files", "Search file contents in the workspace.", risk=Risk.READ, toolset="files")
async def search_files(ctx: ToolContext, args: SearchFiles) -> str:
    root, base = await _path(ctx, args.path)
    if not base.exists():
        raise ToolError("That folder does not exist")
    target = "./" + base.relative_to(root.resolve()).as_posix()
    # grep, not Python's re: it runs in linear time, and a subprocess can be killed.
    argv = ["grep", "-rnIiE", "--max-count=50", *(f"--exclude-dir={d}" for d in sorted(SKIP_DIRS))]
    result = await run_process([*argv, "-e", args.pattern, "--", target], cwd=root, timeout=20)
    if result.exit_code == 2 and "regular expression" in result.output.lower():
        result = await run_process(
            [*argv, "-F", "-e", args.pattern, "--", target], cwd=root, timeout=20
        )
    if result.timed_out:
        raise ToolError("The search took too long; use a smaller folder")
    lines = [ln[2:] if ln.startswith("./") else ln for ln in result.output.splitlines()]
    if not lines:
        return "No matches."
    more = f"\n(showing 100 of {len(lines)} matches)" if len(lines) > 100 else ""
    return "\n".join(line[:300] for line in lines[:100]) + more


class WriteFile(ToolArgs):
    path: str = Field(description="File, relative to the workspace")
    content: str = Field(max_length=1_000_000, description="The complete new content")


@tool(
    "write_file",
    "Create a file in the workspace, or replace all of its content.",
    risk=Risk.WORKSPACE,
    toolset="files",
)
async def write_file(ctx: ToolContext, args: WriteFile) -> ToolOutput:
    root, path = await _path(ctx, args.path, write=True)
    if path.is_dir():
        raise ToolError("That is a folder")
    existed = path.exists()
    if existed and not path.is_file():  # writing to a named pipe would never return
        raise ToolError("That is not a regular file")

    def save() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(args.content, encoding="utf-8")

    await asyncio.to_thread(save)
    name = path.relative_to(root.resolve()).as_posix()
    return ToolOutput(
        f"{'Replaced' if existed else 'Created'} {name} ({len(args.content.splitlines())} lines).",
        {"file": name},
    )


class EditFile(ToolArgs):
    path: str = Field(description="File, relative to the workspace")
    old_text: str = Field(min_length=1, description="Exact text to replace; it must occur once")
    new_text: str = Field(description="Replacement text")


@tool(
    "edit_file",
    "Replace one exact piece of text in a workspace file.",
    risk=Risk.WORKSPACE,
    toolset="files",
)
async def edit_file(ctx: ToolContext, args: EditFile) -> ToolOutput:
    root, path = await _path(ctx, args.path, write=True)
    content = await asyncio.to_thread(_read, path)
    count = content.count(args.old_text)
    if count == 0:
        raise ToolError("old_text was not found. Read the file again and copy the text exactly.")
    if count > 1:
        raise ToolError(f"old_text occurs {count} times. Include more surrounding lines.")
    await asyncio.to_thread(path.write_text, content.replace(args.old_text, args.new_text), "utf-8")
    name = path.relative_to(root.resolve()).as_posix()
    return ToolOutput(f"Edited {name}.", {"file": name})


class RunCommand(ToolArgs):
    command: str = Field(
        min_length=1, max_length=8000, description="Shell command, run in the workspace"
    )
    timeout_seconds: int = Field(default=120, ge=1, le=3600)


_TEST_COMMAND = re.compile(
    r"\b(pytest|unittest|tox|nox|jest|vitest|mocha|rspec|phpunit|ctest"
    r"|(npm|pnpm|yarn|bun)\s+(run\s+)?test|go\s+test|cargo\s+test|mvn\s+\S*test|gradlew?\s+\S*test|make\s+\S*test)\b"
)


@tool(
    "run_command",
    "Run a shell command in the isolated sandbox, for example to run tests. There is no access to "
    "the host. The exit code tells you whether it worked.",
    risk=Risk.WORKSPACE,
    toolset="shell",
    describe=lambda a: f"Run: {a['command']}",
)
async def run_command(ctx: ToolContext, args: RunCommand) -> ToolOutput:
    root = await ctx.workspace()
    manager = ctx.services.workspaces
    timeout = min(args.timeout_seconds, ctx.services.settings.sandbox_timeout_seconds)
    try:
        result = await manager.sandbox.run(root, args.command, timeout=timeout)
    except SandboxUnavailableError as exc:
        raise ToolError(str(exc)) from exc
    status = f"timed out after {timeout}s" if result.timed_out else f"exit code {result.exit_code}"
    ok = result.exit_code == 0
    return ToolOutput(
        clip(f"[{status}, {result.seconds}s]\n{result.output or '(no output)'}"),
        {
            "command": args.command,
            "exit_code": result.exit_code,
            "timed_out": result.timed_out,
            "test": bool(_TEST_COMMAND.search(args.command)),
        },
        is_error=not ok,
    )


class NoArgs(ToolArgs):
    pass


async def _git(ctx: ToolContext, args: list[str]) -> str:
    try:
        result = await ctx.services.workspaces.git(await ctx.workspace(), args)
    except (WorkspaceError, SandboxUnavailableError) as exc:
        raise ToolError(str(exc)) from exc
    if result.exit_code != 0:
        raise ToolError(result.output.strip()[-1500:] or "git failed")
    return result.output


@tool("git_diff", "Show every change made since this task started.", risk=Risk.READ, toolset="git")
async def git_diff(ctx: ToolContext, args: NoArgs) -> str:
    try:
        diff = await ctx.services.workspaces.diff(await ctx.workspace())
    except (WorkspaceError, SandboxUnavailableError) as exc:
        raise ToolError(str(exc)) from exc
    return clip(diff) if diff.strip() else "Nothing has changed yet."


@tool("git_log", "Show recent commits.", risk=Risk.READ, toolset="git")
async def git_log(ctx: ToolContext, args: NoArgs) -> str:
    return await _git(ctx, ["log", "-20", "--date=short", "--format=%h %ad %an: %s"])


class GitCommit(ToolArgs):
    message: str = Field(min_length=3, max_length=2000, description="Commit message")


@tool(
    "git_commit",
    "Commit all current changes on the task's branch.",
    risk=Risk.WORKSPACE,
    toolset="git",
)
async def git_commit(ctx: ToolContext, args: GitCommit) -> ToolOutput:
    await _git(ctx, ["add", "--all"])
    status = await _git(ctx, ["status", "--porcelain"])
    if not status.strip():
        raise ToolError("There is nothing to commit")
    await _git(ctx, ["commit", "--quiet", "--no-verify", "-m", args.message])
    commit = (await _git(ctx, ["log", "-1", "--format=%h %s"])).strip()
    return ToolOutput(f"Committed {commit}", {"commit": commit.split()[0]})


def _push_summary(_: dict[str, Any]) -> str:
    return "Push this task's branch to the project's remote repository"


@tool(
    "git_push",
    "Push the task's branch to the project's remote, so a pull request can be opened. Commit first.",
    risk=Risk.SEND,
    toolset="git",
    describe=_push_summary,
)
async def git_push(ctx: ToolContext, args: NoArgs) -> ToolOutput:
    from ..runtime.projects import repo_for

    if not ctx.task.project_id or not ctx.task.branch:
        raise ToolError("This task is not attached to a project with a repository")
    try:
        async with ctx.services.db.read() as session:
            project = await session.get(Project, ctx.task.project_id)
            repo = await repo_for(ctx.services, session, project) if project else None
        if repo is None:
            raise ToolError("The project has no repository")
        commit = await ctx.services.workspaces.push(await ctx.workspace(), repo, ctx.task.branch)
    except (WorkspaceError, SandboxUnavailableError) as exc:
        raise ToolError(str(exc)) from exc
    return ToolOutput(
        f"Pushed branch {ctx.task.branch} at {commit[:10]}.",
        {"branch": ctx.task.branch, "commit": commit},
    )
