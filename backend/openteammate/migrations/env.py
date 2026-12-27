"""Alembic environment. Runs with the async engine for both SQLite and Postgres."""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import create_async_engine

from openteammate.models import Base

URL = context.config.get_main_option("sqlalchemy.url") or ""
LOCK_ID = 7_300_114


def _run(connection: Connection) -> None:
    if connection.dialect.name == "postgresql":
        # Two replicas starting together must not migrate at the same time.
        connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": LOCK_ID})
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=connection.dialect.name == "sqlite",
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    engine = create_async_engine(URL)
    async with engine.begin() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


asyncio.run(_online())
