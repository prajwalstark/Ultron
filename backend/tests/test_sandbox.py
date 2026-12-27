"""Commands run isolated from the host, in every sandbox this machine has."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from openteammate.config import Settings
from openteammate.sandbox.backends import BubblewrapSandbox, DockerSandbox
from openteammate.sandbox.base import Sandbox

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
        pytest.skip(f"{request.param} is not available here")
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", sandbox_image=IMAGE)
    made: Sandbox = {"bwrap": BubblewrapSandbox, "docker": DockerSandbox}[request.param](settings)
    return made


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
