"""Command line: run the server or a worker, and look after the data."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import signal
import sys
from pathlib import Path

from sqlalchemy import delete, select, text

from . import __version__
from .config import Settings, get_settings
from .db import Database, run_migrations
from .instance import DataInUseError, InstanceLock
from .logs import configure_logging
from .maintenance import MaintenanceError, backup, restore, rotate_key
from .models import AuthSession, User
from .security.auth import hash_password
from .services import Services

logger = logging.getLogger(__name__)


def _serve(settings: Settings) -> None:
    import uvicorn

    from .main import create_app

    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_config=None,
        access_log=False,
        server_header=False,
        proxy_headers=bool(settings.trusted_proxies),
        forwarded_allow_ips=settings.trusted_proxies or None,
        ws_max_size=64_000,
        timeout_graceful_shutdown=10,
    )


async def _show_life(services: Services, file: Path) -> None:
    """Touch a file for as long as this process and its database connection work."""
    while True:
        try:
            async with asyncio.timeout(5), services.db.read() as session:
                await session.execute(text("SELECT 1"))
            file.touch()  # noqa: ASYNC240 - one short call every ten seconds
        except Exception:
            logger.exception("the database is not available")
        await asyncio.sleep(10)


async def _work(settings: Settings, alive_file: Path | None) -> None:
    from .runtime.worker import Worker

    if not settings.redis_url:
        logger.warning(
            "OPENTEAMMATE_REDIS_URL is not set, so browsers see this worker's progress only after "
            "a refresh, and stopping a task takes up to one heartbeat"
        )
    lock = InstanceLock(settings.data_dir)
    lock.share()
    services = await Services.create(settings)
    worker = Worker(services)
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    await worker.start()
    life = asyncio.create_task(_show_life(services, alive_file)) if alive_file else None
    try:
        await stop.wait()
    finally:
        if life and alive_file:
            life.cancel()
            alive_file.unlink(missing_ok=True)  # noqa: ASYNC240 - nothing else runs any more
        await worker.stop()
        await services.close()
        lock.release()


async def _reset_password(settings: Settings, email: str, password: str) -> None:
    db = Database(settings.database_url)
    try:
        async with db.write() as session:
            user = await session.scalar(select(User).where(User.email == email.strip().lower()))
            if user is None:
                raise MaintenanceError(f"There is no account for {email}")
            user.password_hash = hash_password(password)
            user.is_active = True
            await session.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    finally:
        await db.close()


def _ask_password() -> str:
    password = getpass.getpass("New password (at least 10 characters): ")
    if len(password) < 10:
        raise MaintenanceError("The password is too short")
    if password != getpass.getpass("Repeat it: "):
        raise MaintenanceError("The passwords are different")
    return password


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openteammate", description="Self-hosted AI teammates.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="run the web server, with a worker unless it is turned off")
    work = commands.add_parser("worker", help="run a worker without a web server")
    work.add_argument("--alive-file", type=Path, help="touch this file every 10 s, for monitoring")
    commands.add_parser("migrate", help="update the database schema (serve does this too)")
    make = commands.add_parser("backup", help="write a backup archive")
    make.add_argument("target", type=Path, nargs="?", default=Path())
    load = commands.add_parser("restore", help="replace all data with a backup")
    load.add_argument("archive", type=Path)
    load.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    commands.add_parser("rotate-key", help="encrypt stored credentials with a new key")
    reset = commands.add_parser("reset-password", help="set a new password for an account")
    reset.add_argument("email")
    commands.add_parser("openapi", help="print the API description as JSON")
    return parser


def _run(args: argparse.Namespace, settings: Settings) -> None:
    match args.command:
        case "serve":
            _serve(settings)
        case "worker":
            asyncio.run(_work(settings, args.alive_file))
        case "migrate":
            settings.ensure_dirs()
            run_migrations(settings.database_url)
            print("The database is up to date.")
        case "backup":
            print(
                f"Wrote {backup(settings, args.target)}. Keep it private: it can open stored credentials."
            )
        case "restore":
            if (
                not args.yes
                and input("This replaces all current data. Type yes to continue: ") != "yes"
            ):
                raise MaintenanceError("Nothing was changed")
            old = restore(settings, args.archive)
            print("Restored." + (f" The previous data is in {old}." if old else ""))
        case "rotate-key":
            print(f"Encrypted {rotate_key(settings)} credentials with the new key.")
        case "reset-password":
            asyncio.run(_reset_password(settings, args.email, _ask_password()))
            print("The password was changed and every session was signed out.")
        case "openapi":
            from .main import create_app

            print(json.dumps(create_app(settings).openapi(), indent=2, sort_keys=True))


def main() -> None:
    args = _parser().parse_args()
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    try:
        _run(args, settings)
    except (MaintenanceError, DataInUseError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from exc
