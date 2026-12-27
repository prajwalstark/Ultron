"""Commands run isolated from the host, in every sandbox this machine has."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from openteammate.config import Settings
from openteammate.sandbox import runner
from openteammate.sandbox.backends import BubblewrapSandbox, DockerSandbox, RunnerSandbox
from openteammate.sandbox.base import Sandbox, SandboxUnavailableError
from openteammate.services import Services

from .conftest import Api
from .fakes import Brain, call, finish

IMAGE = os.environ.get("OPENTEAMMATE_TEST_SANDBOX_IMAGE", "openteammate-sandbox:latest")


def _available(kind: str) -> bool:
    if kind == "bwrap":
        return bool(shutil.which("bwrap"))
    if not shutil.which("docker"):
        return False
    return (
        subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0
    )


@pytest.fixture(params=["bwrap", "docker"])
def sandbox(request: pytest.FixtureRequest, tmp_path: Path) -> Sandbox:
    if not _available(request.param):
        if request.param == "docker" and "OPENTEAMMATE_TEST_SANDBOX_IMAGE" in os.environ:
            pytest.fail(f"The image {IMAGE} was asked for but is missing")
        pytest.skip(f"{request.param} is not available here")
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", sandbox_image=IMAGE)
    if request.param == "bwrap":
        return BubblewrapSandbox(settings)
    return DockerSandbox(settings)


async def test_commands_are_confined(sandbox: Sandbox, tmp_path: Path) -> None:
    assert await sandbox.check() is None
    space = tmp_path / "space"
    space.mkdir()
    secret = tmp_path / "secret.key"
    secret.write_text("top secret")

    async def run(command: str) -> Any:
        return await sandbox.run(space, command, timeout=20)

    written = await run("echo hi > out.txt; id -u; pwd")
    assert written.exit_code == 0 and written.output.split()[-1] == "/workspace"
    assert (space / "out.txt").read_text() == "hi\n"
    for command in (
        f"cat {secret}",
        "touch /usr/x",
        "echo x > /etc/passwd",
        "timeout 3 bash -c 'echo > /dev/tcp/1.1.1.1/53'",
        "timeout 3 bash -c 'echo > /dev/tcp/127.0.0.1/8700'",
        "ls /root /home/user",
    ):
        assert (await run(command)).exit_code != 0, command
    assert "OPENTEAMMATE" not in (await run("env")).output
    (space / "link").symlink_to(secret)
    assert "top secret" not in (await run("cat link")).output


async def test_runaway_commands_are_stopped_with_everything_they_started(
    sandbox: Sandbox, tmp_path: Path
) -> None:
    space = tmp_path / "space"
    space.mkdir()
    started = time.monotonic()
    result = await sandbox.run(
        space, "(while true; do date +%s%N > beat; sleep 0.05; done) & sleep 60", timeout=2
    )
    assert result.timed_out and time.monotonic() - started < 15
    await asyncio.sleep(0.3)
    last = (space / "beat").read_text()
    await asyncio.sleep(0.4)
    assert (space / "beat").read_text() == last
    noisy = await sandbox.run(space, "yes | head -c 30000000", timeout=20)
    assert len(noisy.output) < 200_000


@pytest.mark.skipif(not _available("bwrap"), reason="bubblewrap is not installed")
@pytest.mark.parametrize("options", [{"sandbox": "bwrap"}])
async def test_failing_tests_prevent_a_task_from_being_called_complete(
    api: Api, brain: Brain
) -> None:
    ada = await api.agent(toolsets=["files", "shell"], permission_level="autonomous")
    brain.script(
        "Ada",
        call(
            "write_file",
            path="test_x.py",
            content="import unittest\nclass T(unittest.TestCase):\n def test(self): self.fail('no')\n",
        ),
        call("run_command", command="python3 -m unittest test_x"),
        finish("All tests pass!"),
        call(
            "write_file",
            path="test_x.py",
            content="import unittest\nclass T(unittest.TestCase):\n def test(self): pass\n",
        ),
        call("run_command", command="python3 -m unittest test_x"),
        finish("Tests pass now."),
    )
    done = await api.until(await api.task(ada), "completed", timeout=20)
    assert done["result"] == "Tests pass now."
    assert "last test run failed" in str(brain.requests[3]["messages"])


@pytest.mark.skipif(not _available("bwrap"), reason="bubblewrap is not installed")
@pytest.mark.parametrize("options", [{"sandbox": "bwrap"}])
async def test_what_commands_leave_behind_does_not_block_the_application(
    api: Api, brain: Brain, services: Services
) -> None:
    ada = await api.agent(toolsets=["files", "shell"], permission_level="autonomous")
    brain.script(
        "Ada",
        call(
            "run_command", command="mkfifo pipe; mkdir -p cache/a; touch cache/a/x; chmod 0 cache/a"
        ),
        call("read_file", path="pipe"),
        call("write_file", path="pipe", content="x"),
        finish("Tried."),
    )
    done = await api.until(await api.task(ada), "completed", timeout=10)
    assert str(brain.requests[-1]["messages"]).count("not a regular file") == 2
    await api("DELETE", f"/tasks/{done['id']}")
    assert not list(services.settings.workspaces_dir.iterdir())


@pytest.mark.skipif(not _available("bwrap"), reason="bubblewrap is not installed")
@pytest.mark.parametrize("options", [{"sandbox": "bwrap"}])
async def test_binary_output_of_a_command_does_not_break_the_task(api: Api, brain: Brain) -> None:
    ada = await api.agent(toolsets=["files", "shell"], permission_level="autonomous")
    brain.script(
        "Ada",
        call("run_command", command=r"printf 'a\0b\377c\n'"),
        call("write_file", path="a.txt", content="half \ud83d"),
        finish("Read it."),
    )
    done = await api.until(await api.task(ada), "completed", timeout=10)
    assert "a\ufffdb\ufffdc" in str(brain.requests[1]["messages"][-1]["content"])
    assert done["receipt"]["files_changed"] == ["a.txt"]


@pytest.fixture
async def shared() -> AsyncIterator[RunnerSandbox]:
    """The runner of the Compose setup. Its container is tested by scripts/smoke.sh."""
    if os.geteuid() != 0:
        pytest.skip("switching users needs root")
    # pytest's own folders cannot be entered by other users.
    base = Path(tempfile.mkdtemp(prefix="ot-runner-"))
    base.chmod(0o711)
    settings = Settings(
        _env_file=None,
        data_dir=base,
        sandbox="runner",
        sandbox_runner_socket=str(base / "runner.sock"),
    )
    settings.ensure_dirs()
    os.chown(settings.workspaces_dir, 12_345, 12_345)
    # Left behind by a run that was cut short.
    (settings.workspaces_dir / "lost").mkdir()
    ready = asyncio.Event()
    serving = asyncio.create_task(
        runner.main(base / "runner.sock", settings.workspaces_dir, ready.set)
    )
    await asyncio.wait({serving, asyncio.create_task(ready.wait())}, return_when="FIRST_COMPLETED")
    try:
        yield RunnerSandbox(settings)
    finally:
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)
        shutil.rmtree(base)


def _space(sandbox: RunnerSandbox, name: str) -> Path:
    space = sandbox._root / name
    space.mkdir(mode=0o700)
    (space / "notes.txt").write_text(f"notes of {name}")
    for path in (space, space / "notes.txt"):
        os.chown(path, 12_345, 12_345)
    return space


async def test_the_runner_keeps_tasks_apart(shared: RunnerSandbox) -> None:
    assert await shared.check() is None
    one, two = _space(shared, "one"), _space(shared, "two")
    (one / "way-out").symlink_to(two)
    slow = asyncio.create_task(shared.run(two, "touch started; sleep 1", timeout=20))
    while not (two / "started").exists():
        await asyncio.sleep(0.02)

    async def run(command: str) -> Any:
        return await shared.run(one, command, timeout=20)

    for command in (
        f"cat {two}/notes.txt",
        "cat way-out/notes.txt",
        f"ls {two.parent}",
        "touch /usr/x",
        f"bash -c 'exec 3<>{shared._socket}'",
        f"python3 -c 'import socket as s; s.socket(s.AF_UNIX).connect(\"{shared._socket}\")'",
        "kill -9 $(pgrep -f 'sleep 1$')",
        "cat /proc/1/environ",
    ):
        assert (await run(command)).exit_code != 0, command
    done = await run("cat notes.txt; mkdir -p a/b; echo x > a/b/c; chmod 700 a; exit 3")
    assert (done.exit_code, done.output) == (3, "notes of one")
    assert (await slow).exit_code == 0
    # Everything belongs to the application again, and links were not followed.
    for path in (one, one / "a", one / "a/b/c", two, two / "started"):
        assert path.stat().st_uid == 12_345, path
    assert (shared._root / "lost").stat().st_uid == 12_345


async def test_the_runner_leaves_nothing_running(shared: RunnerSandbox) -> None:
    space = _space(shared, "one")
    beat = "setsid bash -c 'while true; do date +%s%N > beat; sleep 0.05; done' & sleep 0.3"
    started = time.monotonic()
    left = "echo x > /tmp/ot-left; ipcmk --shmem 64 >/dev/null"
    done = await shared.run(space, f"{beat}; {left}; echo done", timeout=20)
    assert done.output == "done\n" and time.monotonic() - started < 5
    assert len(Path("/proc/sysvipc/shm").read_text().splitlines()) == 1
    assert not Path("/tmp/ot-left").exists()
    late = await shared.run(space, f"{beat}; sleep 60", timeout=1)
    assert late.timed_out
    hung_up = asyncio.create_task(shared.run(space, f"{beat}; sleep 60", timeout=60))
    await asyncio.sleep(0.8)
    hung_up.cancel()
    # The next command waits until the workspace is free, so the old one has ended by then.
    seen = await shared.run(space, "cat beat; sleep 0.3; cat beat", timeout=20)
    first, second = seen.output.split()
    assert first == second


@pytest.mark.parametrize(
    "line",
    [
        b"nonsense",
        b'{"workspace": "../..", "command": "id", "timeout": 5}',
        b'{"workspace": "missing", "command": "id", "timeout": 5}',
        b'{"workspace": "lost", "command": "id", "timeout": 0}',
    ],
)
async def test_the_runner_refuses_bad_requests(shared: RunnerSandbox, line: bytes) -> None:
    with pytest.raises(SandboxUnavailableError, match="refused"):
        await shared._ask(line, 5)
    assert await shared.check() is None
