from __future__ import annotations

import asyncio
import os
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from openteammate.config import Settings
from openteammate.db import run_migrations
from openteammate.main import create_app
from openteammate.services import Services

from .fakes import Brain, LocalServer, Shop

ORIGIN = "http://localhost:8700"
POSTGRES = os.environ.get("OPENTEAMMATE_TEST_DATABASE_URL", "")
REDIS = os.environ.get("OPENTEAMMATE_TEST_REDIS_URL", "")
for name in list(os.environ):
    if name.startswith("OPENTEAMMATE_") and not name.startswith("OPENTEAMMATE_TEST_"):
        del os.environ[name]


@pytest.fixture(scope="session")
def migrated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One migrated SQLite file, copied for each test."""
    path = tmp_path_factory.mktemp("db") / "openteammate.db"
    run_migrations(f"sqlite+aiosqlite:///{path}")
    return path


@pytest.fixture
def database_url(migrated: Path, tmp_path: Path) -> Iterator[str]:
    if not POSTGRES:
        data = tmp_path / "data"
        data.mkdir(mode=0o700)
        shutil.copy(migrated, data / "openteammate.db")
        yield ""
        return
    import asyncpg  # type: ignore[import-untyped]

    base, _, _ = POSTGRES.rpartition("/")
    name = f"ot_{uuid.uuid4().hex[:12]}"

    async def run(sql: str) -> None:
        connection = await asyncpg.connect(POSTGRES)
        await connection.execute(sql)
        await connection.close()

    asyncio.run(run(f'CREATE DATABASE "{name}"'))
    yield f"{base}/{name}"
    asyncio.run(run(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture
def options() -> dict[str, Any]:
    """Override in a test module or with ``parametrize`` to change settings."""
    return {}


@pytest.fixture
def settings(tmp_path: Path, database_url: str, options: dict[str, Any]) -> Settings:
    values: dict[str, Any] = {
        "data_dir": tmp_path / "data",
        "database_url": database_url,
        "redis_url": f"{REDIS}/{abs(hash(str(tmp_path))) % 16}" if REDIS else "",
        "public_url": ORIGIN,
        "scheduler_interval_seconds": 0.1,
        "ollama_url": "http://127.0.0.1:9",
        **options,
    }
    return Settings(_env_file=None, **values)


@pytest.fixture
async def brain() -> AsyncIterator[Brain]:
    brain = Brain()
    async with LocalServer(brain.app()) as server:
        brain.url = server.url
        yield brain


class Api:
    """A signed-in browser."""

    def __init__(self, app: Any, *, base: str = ORIGIN) -> None:
        self.app = app
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=base,
            headers={"X-OpenTeammate": "1", "Origin": base},
        )

    async def __call__(self, method: str, path: str, body: Any = None, *, expect: int = 0) -> Any:
        response = await self.http.request(method, f"/api{path}", json=body)
        if expect:
            assert response.status_code == expect, response.text
        else:
            assert response.is_success, f"{method} {path}: {response.status_code} {response.text}"
        return response.json()

    async def agent(self, name: str = "Ada", **fields: Any) -> dict[str, Any]:
        result: dict[str, Any] = await self(
            "POST", "/agents", {"name": name, "model": "fake:1b", **fields}
        )
        return result

    async def task(
        self, agent: dict[str, Any], description: str = "Do the work", **fields: Any
    ) -> dict[str, Any]:
        result: dict[str, Any] = await self(
            "POST", "/tasks", {"agent_id": agent["id"], "description": description, **fields}
        )
        return result

    async def until(
        self, task: dict[str, Any] | str, *statuses: str, timeout: float = 8
    ) -> dict[str, Any]:
        """Wait until a task reaches one of these statuses and return its details."""
        task_id = task if isinstance(task, str) else task["id"]
        detail: dict[str, Any] = {}
        try:
            async with asyncio.timeout(timeout):
                while True:
                    detail = await self("GET", f"/tasks/{task_id}")
                    if detail["status"] in statuses:
                        return dict(detail)
                    if detail["status"] in ("completed", "failed", "cancelled", "needs_attention"):
                        break  # it will not move again by itself
                    await asyncio.sleep(0.02)
        except TimeoutError:
            pass
        raise AssertionError(
            f"task is {detail.get('status')} ({detail.get('status_reason')}), not {statuses}"
        )


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[Any]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
def services(app: Any) -> Services:
    found: Services = app.state.services
    return found


@pytest.fixture
async def anonymous(app: Any) -> AsyncIterator[Api]:
    api = Api(app)
    yield api
    await api.http.aclose()


OWNER = {"name": "Kim", "email": "kim@example.com", "password": "correct horse battery"}


@pytest.fixture
async def api(anonymous: Api, brain: Brain) -> Api:
    """The administrator, with the scripted model connected."""
    await anonymous("POST", "/auth/setup", OWNER)
    await anonymous(
        "POST",
        "/providers",
        {
            "name": "Fake",
            "kind": "ollama",
            "base_url": brain.url,
            "default_model": "fake:1b",
            "shared": True,
            "max_concurrency": 8,
        },
    )
    return anonymous


@pytest.fixture
async def member(app: Any, api: Api) -> AsyncIterator[Api]:
    """A second person without administrator rights."""
    account = {"name": "Robin", "email": "robin@example.com", "password": "another long password"}
    await api("POST", "/auth/users", account)
    other = Api(app)
    await other("POST", "/auth/login", {"email": account["email"], "password": account["password"]})
    yield other
    await other.http.aclose()


@pytest.fixture
async def shop() -> Any:
    shop = Shop()
    async with LocalServer(shop.app()) as server:
        shop.url = server.url
        yield shop
