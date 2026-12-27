"""Backup, restore and key rotation. The server must be stopped for the last two."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import subprocess  # nosec B404 - runs pg_dump and pg_restore with fixed arguments
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from sqlalchemy import delete, select

from . import __version__
from .config import Settings
from .db import Database
from .instance import InstanceLock
from .models import (
    Automation,
    Connection,
    McpServer,
    ModelProvider,
    OAuthApp,
    OAuthState,
    RestTool,
)
from .security.vault import Vault, VaultError, read_key_file, write_key_file

logger = logging.getLogger(__name__)

FOLDERS = ("uploads", "memory")
#: Every table with an encrypted ``secret`` column, and the context it is bound to.
SECRETS: list[tuple[Any, str, str]] = [
    (ModelProvider, "provider", "id"),
    (Connection, "connection", "id"),
    (OAuthApp, "oauth_app", "provider"),
    (RestTool, "rest_tool", "id"),
    (McpServer, "mcp", "id"),
    (Automation, "automation", "id"),
]


class MaintenanceError(Exception):
    """A command cannot continue; the message says what to do."""


def _postgres(settings: Settings, program: str) -> tuple[list[str], dict[str, str]]:
    """Connection arguments for the Postgres tools. The password goes through the environment, where
    other users of the machine cannot see it."""
    path = shutil.which(program)
    if path is None:
        raise MaintenanceError(f"{program} is not installed. Install the PostgreSQL client tools.")
    parts = urlsplit(settings.database_url)
    argv = [path, "-h", parts.hostname or "localhost", "-p", str(parts.port or 5432)]
    argv += ["-U", unquote(parts.username or "postgres"), "-d", parts.path.lstrip("/")]
    return argv, {**os.environ, "PGPASSWORD": unquote(parts.password or "")}


def _run(argv: list[str], env: dict[str, str]) -> None:
    done = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603
    if done.returncode:
        raise MaintenanceError(f"{Path(argv[0]).name} failed: {done.stderr.strip()[-500:]}")


def _sqlite_path(settings: Settings) -> Path:
    return Path(settings.database_url.split(":///", 1)[1])


def backup(settings: Settings, target: Path) -> Path:
    """Write one archive with the database, uploads, memory and the encryption key.

    Safe while the server runs: SQLite and Postgres both give a consistent copy.
    """
    if target.is_dir():
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        target = target / f"openteammate-{stamp}.tar.gz"
    if target.exists():
        raise MaintenanceError(f"{target} exists already")
    with tempfile.TemporaryDirectory(prefix="openteammate-backup-") as name:
        work = Path(name)
        if settings.is_sqlite:
            source = sqlite3.connect(f"file:{_sqlite_path(settings)}?mode=ro", uri=True)
            copy = sqlite3.connect(work / "openteammate.db")
            with source, copy:
                source.backup(copy)
            source.close()
            copy.close()
            database = "openteammate.db"
        else:
            database = "postgres.dump"
            argv, env = _postgres(settings, "pg_dump")
            _run([*argv, "--format=custom", "--no-owner", f"--file={work / database}"], env)
        info = {
            "version": __version__,
            "created_at": datetime.now(UTC).isoformat(),
            "database": database,
            "key_in_archive": not settings.secret_key,
        }
        (work / "backup.json").write_text(json.dumps(info, indent=2))
        # Readable only by the owner from the first byte: it holds the key to stored credentials.
        partial = target.with_name(target.name + ".partial")
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as archive:
            archive.add(work / "backup.json", "backup.json")
            archive.add(work / database, database)
            if not settings.secret_key:
                archive.add(settings.data_dir / "secret.key", "secret.key")
            for folder in FOLDERS:
                if (settings.data_dir / folder).exists():
                    archive.add(settings.data_dir / folder, folder)
        partial.replace(target)
    return target


def restore(settings: Settings, archive_path: Path) -> Path | None:
    """Replace the current data with a backup. Returns where the previous data was moved to."""
    if not archive_path.is_file():
        raise MaintenanceError(f"{archive_path} does not exist")
    lock = InstanceLock(settings.data_dir)
    lock.alone()
    try:
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=settings.data_dir) as name:
            work = Path(name)
            info = _unpack(archive_path, work)
            sqlite_backup = info["database"] == "openteammate.db"
            if sqlite_backup != settings.is_sqlite:
                raise MaintenanceError(
                    "The backup and OPENTEAMMATE_DATABASE_URL use different databases"
                )
            if sqlite_backup:
                _check_sqlite(work / "openteammate.db")
            return _swap_in(settings, work, info["database"])
    finally:
        lock.release()


def _unpack(archive_path: Path, work: Path) -> dict[str, Any]:
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            archive.extractall(work, filter="data")  # refuses links and paths that lead outside
        info: dict[str, Any] = json.loads((work / "backup.json").read_text())
        if not (work / info["database"]).is_file():
            raise KeyError("database")
    except (tarfile.TarError, EOFError, OSError, ValueError, KeyError) as exc:
        raise MaintenanceError(f"{archive_path} is not a usable OpenTeammate backup") from exc
    return info


def _check_sqlite(path: Path) -> None:
    check = sqlite3.connect(path)
    try:
        answer = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if answer != "ok":
        raise MaintenanceError(f"The database in this backup is damaged: {answer}")


def _swap_in(settings: Settings, work: Path, database: str) -> Path | None:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    old = settings.data_dir / f"before-restore-{stamp}"
    moves = [settings.data_dir / folder for folder in FOLDERS]
    if (work / "secret.key").exists():
        moves.append(settings.data_dir / "secret.key")
    if settings.is_sqlite:
        live = _sqlite_path(settings)
        moves += [live, live.with_name(live.name + "-wal"), live.with_name(live.name + "-shm")]
    else:
        argv, env = _postgres(settings, "pg_restore")
        _run(
            [
                *argv,
                "--clean",
                "--if-exists",
                "--no-owner",
                "--single-transaction",
                str(work / database),
            ],
            env,
        )
    kept = False
    for path in moves:
        if path.exists():
            old.mkdir(mode=0o700, exist_ok=True)
            path.rename(old / path.name)
            kept = True
    for item in (*FOLDERS, "secret.key"):
        if (work / item).exists():
            (work / item).rename(settings.data_dir / item)
    if settings.is_sqlite:
        (work / database).rename(_sqlite_path(settings))
    return old if kept else None


async def _reencrypt(settings: Settings, vault: Vault) -> int:
    db = Database(settings.database_url)
    count = 0
    try:
        async with db.write() as session:
            await session.execute(delete(OAuthState))  # sign-ins in progress; minutes old at most
            for model, prefix, key in SECRETS:
                for row in await session.scalars(select(model).where(model.secret.is_not(None))):
                    if not vault.needs_rotation(row.secret):
                        continue
                    context = f"{prefix}:{getattr(row, key)}"
                    row.secret = vault.encrypt(vault.decrypt(row.secret, context), context)
                    count += 1
    finally:
        await db.close()
    return count


def rotate_key(settings: Settings) -> int:
    """Encrypt every stored credential with a new key. Returns how many were changed."""
    import secrets

    lock = InstanceLock(settings.data_dir)
    lock.alone()
    try:
        if settings.secret_key:
            # The key comes from the environment: put the new one first, then the old one.
            return asyncio.run(
                _reencrypt(settings, Vault.open(settings.data_dir, settings.secret_key))
            )
        path = settings.data_dir / "secret.key"
        if not path.exists():
            raise MaintenanceError("There is no key yet. Start OpenTeammate once first.")
        keys = [secrets.token_urlsafe(48), *read_key_file(path)]
        # Keep the old key until every row is rewritten, so a crash in between loses nothing.
        write_key_file(path, keys)
        try:
            count = asyncio.run(_reencrypt(settings, Vault(keys)))
        except VaultError as exc:
            raise MaintenanceError(f"{exc} The old keys were kept.") from exc
        write_key_file(path, keys[:1])
        return count
    finally:
        lock.release()
