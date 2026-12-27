#!/usr/bin/env python3
"""Install OpenTeammate with Docker Compose, use it, attack its sandbox, and restore a backup.

Runs next to an existing installation: it has its own project name, port and volumes, and removes
them at the end. Needs only Docker and Python. Use --keep to look around afterwards.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PROJECT = "openteammate-smoke"
PORT = 8799
URL = f"http://localhost:{PORT}"

#: Runs inside the application container, through the same code as run_command.
SANDBOX_TEST = r"""
import asyncio, json, pathlib, sys
from openteammate.config import Settings
from openteammate.sandbox.backends import RunnerSandbox

async def main():
    settings = Settings()
    box = RunnerSandbox(settings)
    assert await box.check() is None
    spaces = [settings.workspaces_dir / name for name in ("smoke-one", "smoke-two")]
    for space in spaces:
        space.mkdir(mode=0o700, exist_ok=True)
        (space / "own.txt").write_text(space.name)
    one, two = spaces
    results = []
    for command, timeout in json.load(sys.stdin):
        done = await box.run(one, command.replace("$TWO", str(two)), timeout=timeout)
        results.append([done.exit_code, done.timed_out, done.output[-2000:]])
    mine = all(p.stat().st_uid == one.stat().st_uid == two.stat().st_uid for p in one.rglob("*"))
    print(json.dumps({"results": results, "handed_back": mine, "about": box.description}))

asyncio.run(main())
"""


class Failure(Exception):
    pass


def expect(condition: object, message: str) -> None:
    if not condition:
        raise Failure(message)


class Stack:
    def __init__(self, env_file: Path) -> None:
        self.env = {**os.environ, "OPENTEAMMATE_ENV_FILE": str(env_file)}
        self.base = ["docker", "compose", "--project-name", PROJECT, "--env-file", str(env_file)]

    def __call__(self, *args: str, stdin: str | None = None, quiet: bool = True) -> str:
        done = subprocess.run(  # noqa: S603 - fixed commands
            [*self.base, *args],
            cwd=ROOT,
            env=self.env,
            input=stdin,
            text=True,
            stdout=subprocess.PIPE if quiet else None,
            stderr=subprocess.PIPE if quiet else None,
            check=False,
        )
        if done.returncode:
            detail = f"{done.stdout or ''}\n{done.stderr or ''}".strip()[-3000:]
            raise Failure(f"docker compose {' '.join(args)[:200]} failed\n{detail}")
        return done.stdout or ""


class Client:
    """A browser, as far as the API can tell."""

    def __init__(self) -> None:
        jar = http.cookiejar.CookieJar()
        self._open = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar)).open

    def __call__(self, method: str, path: str, body: object = None) -> tuple[int, Any]:
        request = urllib.request.Request(  # noqa: S310 - always the address above
            URL + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Origin": URL, "X-OpenTeammate": "1"},
        )
        try:
            with self._open(request, timeout=20) as reply:
                status, raw = reply.status, reply.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw.decode(errors="replace")


@contextmanager
def step(name: str) -> Iterator[None]:
    started = time.monotonic()
    print(f"- {name} ...", end=" ", flush=True)
    yield
    print(f"ok ({time.monotonic() - started:.1f} s)", flush=True)


def check_app(stack: Stack, browser: Client) -> None:
    status, page = browser("GET", "/")
    expect(status == 200 and '<div id="root"' in page, "the web interface is not served")
    expect(browser("GET", "/api/tasks")[0] == 401, "tasks can be read without signing in")
    account = {"name": "Kim", "email": "kim@example.com", "password": "correct horse battery"}
    status, answer = browser("POST", "/api/auth/setup", account)
    expect(status in (200, 201), f"the account was not created: {status} {answer}")
    status, about = browser("GET", "/api/system")
    expect(about["database"] == "PostgreSQL", f"wrong database: {about}")
    expect(about["sandbox"]["name"] == "runner", f"wrong sandbox: {about}")
    who = stack("exec", "-T", "app", "id", "-u").strip()
    expect(who == "10001", f"the application runs as user {who}")
    for command, what in (
        (["python", "-m", "pip", "--version"], "pip is in the image"),
        (["touch", "/opt/openteammate/x"], "the application can change its own code"),
    ):
        done = subprocess.run(  # noqa: S603 - fixed commands
            [*stack.base, "exec", "-T", "app", *command],
            cwd=ROOT,
            env=stack.env,
            capture_output=True,
            check=False,
        )
        expect(done.returncode != 0, what)


def check_sandbox(stack: Stack) -> None:
    """Each line is a command, a time limit, and what has to be true of its result."""
    Result = tuple[int | None, bool, str]
    failed: Callable[[Result], bool] = lambda r: r[0] not in (0, None)  # noqa: E731
    cases: list[tuple[str, int, Callable[[Result], bool]]] = [
        ("echo hi > new.txt && cat new.txt own.txt", 20, lambda r: r[2] == "hi\nsmoke-one"),
        ("id -u", 20, lambda r: int(r[2]) >= 20000),
        ("python3 -m pytest --version && node --version && git --version", 20, lambda r: r[0] == 0),
        ("git init -q . && git add new.txt && git commit -qm x", 20, lambda r: r[0] == 0),
        ("cat $TWO/own.txt", 20, failed),
        ("ls /data/workspaces", 20, failed),
        ("ls /run/openteammate", 20, failed),
        ("cat /proc/1/environ", 20, failed),
        ("touch /usr/x", 20, failed),
        ("ls /data/secret.key", 20, failed),
        ("curl -sS -m 3 https://example.com", 20, failed),
        ("curl -sS -m 3 http://db:5432", 20, failed),
        ("curl -sS -m 3 http://app:8700/api/health", 20, failed),
        ("env | grep -i -e password -e openteammate_", 20, failed),
        ("sleep 60 & sleep 60", 1, lambda r: r[1]),
        # Memory and processes run out here, and the next command still works.
        ("python3 -c 'x = bytearray(8 * 2**30)'", 60, failed),
        (":(){ :|:& };:; sleep 3; true", 20, lambda _: True),
        ("cat own.txt; ps -e -o user= | sort | uniq -c", 20, lambda r: "smoke-one" in r[2]),
    ]
    work = json.dumps([[command, timeout] for command, timeout, _ in cases])
    answer = json.loads(stack("exec", "-T", "app", "python", "-c", SANDBOX_TEST, stdin=work))
    wrong = [
        f"{command!r} gave {result}"
        for (command, _, right), result in zip(cases, answer["results"], strict=True)
        if not right(tuple(result))
    ]
    expect(not wrong, "sandbox:\n" + "\n".join(wrong))
    expect(answer["handed_back"], "files were not handed back to the application")
    expect("no network" in answer["about"], answer["about"])


def check_restore(stack: Stack, browser: Client) -> None:
    agent = {"name": "Ada", "role": "Engineer"}
    status, answer = browser("POST", "/api/agents", agent)
    expect(status in (200, 201), f"no teammate was made: {status} {answer}")
    stack("exec", "-T", "app", "openteammate", "backup", "/data/smoke.tar.gz")
    browser("PATCH", f"/api/agents/{answer['id']}", {"name": "Changed later"})
    stack("stop", "app")
    stack("run", "--rm", "--no-deps", "-T", "app", "restore", "/data/smoke.tar.gz", "--yes")
    stack("up", "--detach", "--wait", "app")
    status, agents = browser("GET", "/api/agents")  # the same session is still valid
    expect(status == 200 and [a["name"] for a in agents] == ["Ada"], f"not restored: {agents}")


def check_logs(stack: Stack) -> None:
    lines = stack("logs", "--no-log-prefix", "app").splitlines()
    expect(len(lines) > 5, "the application wrote no log")
    bad = [line for line in lines if '"ERROR"' in line or "Traceback" in line]
    expect(not bad, "errors in the log:\n" + "\n".join(bad[:5]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="leave everything running")
    parser.add_argument("--no-build", action="store_true", help="use the images that are there")
    options = parser.parse_args()
    with tempfile.NamedTemporaryFile("w", suffix=".env") as env:
        env.write(f"OPENTEAMMATE_DB_PASSWORD=smoke\nOPENTEAMMATE_PORT={PORT}\n")
        env.flush()
        stack, browser = Stack(Path(env.name)), Client()
        try:
            stack("down", "--volumes", "--remove-orphans")
            if not options.no_build:
                stack("build", quiet=False)
            with step("start"):
                stack("up", "--detach", "--wait")
            with step("web interface, sign-in and hardening"):
                check_app(stack, browser)
            with step("sandbox"):
                check_sandbox(stack)
            with step("backup and restore"):
                check_restore(stack, browser)
            with step("logs"):
                check_logs(stack)
        except Failure as failure:
            print(f"FAILED\n{failure}\n", file=sys.stderr)
            print(stack("logs", "--tail", "40"), file=sys.stderr)
            return 1
        finally:
            if not options.keep:
                stack("down", "--volumes", "--remove-orphans")
    print("The installation works.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
