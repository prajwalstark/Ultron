"""The real server process: live updates, a hard kill, a clean stop, and looking after the data."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import socket
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import websockets
from websockets.typing import Origin

from .conftest import OWNER, REDIS, Api
from .fakes import Brain, Reply, call, finish, say


class Process:
    """`python -m openteammate serve` with its own data directory."""

    def __init__(self, data: Path, database_url: str) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://localhost:{self.port}"
        self.data = data
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("OPENTEAMMATE_")},
            "OPENTEAMMATE_DATA_DIR": str(data),
            "OPENTEAMMATE_PORT": str(self.port),
            "OPENTEAMMATE_PUBLIC_URL": self.url,
            "OPENTEAMMATE_OLLAMA_URL": "http://127.0.0.1:9",
            "OPENTEAMMATE_LEASE_SECONDS": "5",
            **({"OPENTEAMMATE_DATABASE_URL": database_url} if database_url else {}),
            **({"OPENTEAMMATE_REDIS_URL": f"{REDIS}/15"} if REDIS else {}),
        }
        self.log = data.parent / "server.log"
        self.running: list[asyncio.subprocess.Process] = []

    async def spawn(self, *command: str, **env: str) -> asyncio.subprocess.Process:
        with self.log.open("ab") as log:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "openteammate",
                *command,
                env=self.env | env,
                stdout=log,
                stderr=log,
            )
        self.running.append(process)
        return process

    async def start(self, **env: str) -> asyncio.subprocess.Process:
        process = await self.spawn("serve", **env)
        async with asyncio.timeout(30), httpx.AsyncClient() as http:
            while True:
                with contextlib.suppress(httpx.HTTPError):
                    if (await http.get(f"{self.url}/api/ready")).status_code == 200:
                        return process
                assert process.returncode is None, self.log.read_text()
                await asyncio.sleep(0.05)

    async def run(self, *command: str) -> tuple[int, str]:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "openteammate",
            *command,
            env=self.env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await process.communicate()
        return process.returncode or 0, output.decode()


@pytest.fixture
async def server(tmp_path: Path, database_url: str) -> AsyncIterator[Process]:
    process = Process(tmp_path / "data", database_url)
    yield process
    for running in process.running:
        if running.returncode is None:
            running.kill()
            await running.wait()


@pytest.fixture
async def remote(server: Process, brain: Brain) -> AsyncIterator[Api]:
    await server.start()
    api = Api(None, base=server.url)
    api.http = httpx.AsyncClient(
        base_url=server.url, headers={"X-OpenTeammate": "1", "Origin": server.url}, timeout=20
    )
    await api("POST", "/auth/setup", OWNER)
    await api(
        "POST",
        "/providers",
        {"name": "Fake", "kind": "ollama", "base_url": brain.url, "default_model": "fake:1b"},
    )
    yield api
    await api.http.aclose()


async def test_a_killed_server_finishes_its_work_after_the_restart(
    server: Process, remote: Api, brain: Brain
) -> None:
    ada = await remote.agent(toolsets=["files"])
    brain.script("Ada", call("write_file", path="a.txt", content="one"), Reply(delay=30))
    task = await remote.task(ada)
    async with asyncio.timeout(10):
        while len(brain.requests) < 2:
            await asyncio.sleep(0.02)
    server.running[-1].send_signal(signal.SIGKILL)
    await server.running[-1].wait()
    brain.script("Ada", finish("Finished after the crash."))
    await server.start()
    done = await remote.until(task, "completed", timeout=20)
    assert done["result"] == "Finished after the crash."
    assert done["receipt"]["files_changed"] == ["a.txt"]
    assert "Created a.txt" in str(brain.requests[-1]["messages"])  # earlier steps were kept
    # A normal stop hands the work back at once, without waiting for a lease to run out.
    brain.script("Ada", Reply(delay=30))
    second = await remote.task(ada)
    async with asyncio.timeout(10):
        while len(brain.requests) < 4:
            await asyncio.sleep(0.02)
    server.running[-1].terminate()
    assert await asyncio.wait_for(server.running[-1].wait(), 20) in (0, -signal.SIGTERM)
    brain.script("Ada", finish("Back again."))
    await server.start()
    assert (await remote.until(second, "completed", timeout=5))["result"] == "Back again."


@pytest.mark.skipif(not shutil.which("bwrap"), reason="bubblewrap is not installed")
async def test_commands_run_in_the_real_server(remote: Api, brain: Brain) -> None:
    """The server uses another event loop than these tests, and starts processes its own way."""
    ada = await remote.agent(toolsets=["shell"], permission_level="autonomous")
    brain.script("Ada", call("run_command", command="echo $((6 * 7))"), finish("It is 42."))
    await remote.until(await remote.task(ada), "completed", timeout=20)
    assert "42" in str(brain.requests[-1]["messages"][-1])


async def test_live_updates_reach_only_the_right_browser(
    server: Process, remote: Api, brain: Brain
) -> None:
    ada = await remote.agent()
    cookie = f"openteammate_session={remote.http.cookies['openteammate_session']}"
    address = f"{server.url.replace('http', 'ws')}/api/ws"
    for origin, headers in (
        (server.url, {}),
        ("https://evil.example", {"Cookie": cookie}),
        (None, {"Cookie": cookie}),
    ):
        with pytest.raises(websockets.exceptions.InvalidStatus):
            async with websockets.connect(
                address, origin=Origin(origin) if origin else None, additional_headers=headers
            ):
                pass
    async with websockets.connect(
        address, origin=Origin(server.url), additional_headers={"Cookie": cookie}
    ) as live:
        assert json.loads(await live.recv()) == {"type": "ready"}
        talk = await remote("POST", "/conversations", {"agent_ids": [ada["id"]]})
        brain.script("Ada", say("Hello there Kim", drip=0.1))
        await remote("POST", f"/conversations/{talk['id']}/messages", {"content": "Hi"})
        text, seen = "", set()
        async with asyncio.timeout(10):
            while text != "Hello there Kim":
                event = json.loads(await live.recv())
                seen.add(event["type"])
                if event["type"] == "delta":
                    text = text[: event["offset"]] + event["text"]
        assert {"message", "delta"} <= seen


async def test_a_worker_shows_that_it_is_alive(server: Process, tmp_path: Path) -> None:
    code, output = await server.run("migrate")
    assert code == 0, output
    alive = tmp_path / "alive"
    worker = await server.spawn("worker", "--alive-file", str(alive))
    async with asyncio.timeout(15):
        while not alive.exists():
            assert worker.returncode is None, server.log.read_text()
            await asyncio.sleep(0.05)
    worker.terminate()
    assert await asyncio.wait_for(worker.wait(), 10) == 0
    assert not alive.exists()


async def test_a_separate_worker_shares_the_queue(server: Process, brain: Brain) -> None:
    if not REDIS:
        pytest.skip("needs OPENTEAMMATE_TEST_REDIS_URL")
    await server.start(OPENTEAMMATE_WORKER_ENABLED="false")
    await server.spawn("worker")
    api = Api(None, base=server.url)
    api.http = httpx.AsyncClient(
        base_url=server.url, headers={"X-OpenTeammate": "1", "Origin": server.url}
    )
    await api("POST", "/auth/setup", OWNER)
    await api(
        "POST",
        "/providers",
        {"name": "Fake", "kind": "ollama", "base_url": brain.url, "default_model": "fake:1b"},
    )
    ada = await api.agent()
    brain.script("Ada", Reply(delay=30))
    task = await api.task(ada)
    await api.until(task, "running", timeout=15)
    async with asyncio.timeout(10):
        while not brain.requests:
            await asyncio.sleep(0.02)
    await api("POST", f"/tasks/{task['id']}/cancel")
    brain.script("Ada", finish("From the worker"))
    done = await api.until(await api.task(ada), "completed", timeout=15)
    assert done["result"] == "From the worker"
    await api.http.aclose()


async def test_backup_restore_and_key_rotation(
    server: Process, remote: Api, brain: Brain, tmp_path: Path
) -> None:
    ada = await remote.agent()
    await remote("PUT", f"/memory/MEMORY.md/{ada['id']}", {"content": "# Memory\n- likes tea\n"})
    upload = (
        await remote.http.post("/api/attachments", files={"file": ("a.txt", b"keep me")})
    ).json()
    await remote("POST", "/rest-tools", {
        "name": "shop", "description": "Look something up", "url": "https://example.com/{item}", "risk": "read",
        "headers": {"X-Key": "s3cret"}, "parameters": [{"name": "item", "type": "string"}],
    })  # fmt: skip
    code, output = await server.run("backup", str(tmp_path))  # while the server runs
    assert code == 0, output
    [archive] = tmp_path.glob("openteammate-*.tar.gz")
    assert archive.stat().st_mode & 0o077 == 0

    for command in (("restore", str(archive), "--yes"), ("rotate-key",)):
        code, output = await server.run(*command)
        assert code == 1 and "Stop OpenTeammate first" in output

    await remote("DELETE", f"/agents/{ada['id']}")
    server.running[-1].terminate()
    await server.running[-1].wait()
    code, output = await server.run("restore", str(archive), "--yes")
    assert code == 0, output
    old_key = (server.data / "secret.key").read_text()
    code, output = await server.run("rotate-key")
    assert code == 0 and "Encrypted 1 credentials" in output
    assert (server.data / "secret.key").read_text() != old_key

    await server.start()
    [restored] = await remote("GET", "/agents")
    assert restored["name"] == "Ada"
    assert "likes tea" in (await remote("GET", f"/memory/MEMORY.md/{ada['id']}"))["content"]
    assert (
        await remote.http.get(f"/api/attachments/{upload['id']}/download")
    ).content == b"keep me"
    log = server.log.read_text()
    assert "Traceback" not in log and "s3cret" not in log, log[-3000:]


async def test_archives_that_try_to_escape_are_refused(server: Process, tmp_path: Path) -> None:
    import io
    import tarfile

    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as archive:
        info = tarfile.TarInfo("../../escaped.txt")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))
    code, output = await server.run("restore", str(evil), "--yes")
    assert code == 1 and "Traceback" not in output, output
    assert (
        not (tmp_path.parent / "escaped.txt").exists() and not (tmp_path / "escaped.txt").exists()
    )
