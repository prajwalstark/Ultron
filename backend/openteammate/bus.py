"""Live updates between the worker, the API and connected browsers.

The in-memory bus serves the default single-process install. With ``OPENTEAMMATE_REDIS_URL`` set,
events also cross process boundaries, so the API and workers can run separately. The bus carries
hints only: everything that matters is in the database, and a missed event costs a refresh.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

logger = logging.getLogger(__name__)

WORK = "work"  # there may be a task to claim
CONTROL = "control"  # e.g. {"cancel": task_id}
QUEUE_SIZE = 2000


class Bus:
    def __init__(self) -> None:
        self._topics: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(self, topic: str, event: dict[str, Any]) -> None:
        self._deliver(topic, event)

    def _deliver(self, topic: str, event: dict[str, Any]) -> None:
        for queue in list(self._topics.get(topic, ())):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # A stalled browser tab. Tell it to refetch instead of buffering without limit.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait({"type": "resync"})

    async def to_user(self, user_id: str, event: dict[str, Any]) -> None:
        await self.publish(f"user:{user_id}", event)

    @asynccontextmanager
    async def subscribe(self, *topics: str) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(QUEUE_SIZE)
        for topic in topics:
            self._topics[topic].add(queue)
        try:
            yield queue
        finally:
            for topic in topics:
                self._topics[topic].discard(queue)
                if not self._topics[topic]:
                    del self._topics[topic]


class RedisBus(Bus):
    CHANNEL = "openteammate"

    def __init__(self, url: str) -> None:
        super().__init__()
        self._url = url
        self._redis: Any = None
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(self._url)
        await self._redis.ping()
        self._task = asyncio.create_task(self._listen(), name="redis-bus")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._redis is not None:
            await self._redis.aclose()

    async def publish(self, topic: str, event: dict[str, Any]) -> None:
        try:
            await self._redis.publish(self.CHANNEL, json.dumps([topic, event], default=str))
        except Exception:
            logger.warning("redis publish failed; delivering locally only", exc_info=True)
            self._deliver(topic, event)

    async def _listen(self) -> None:
        while True:
            try:
                async with self._redis.pubsub() as pubsub:
                    await pubsub.subscribe(self.CHANNEL)
                    async for item in pubsub.listen():
                        if item["type"] == "message":
                            topic, event = json.loads(item["data"])
                            self._deliver(topic, event)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("redis subscription lost; reconnecting", exc_info=True)
                await asyncio.sleep(2)


def create_bus(redis_url: str) -> Bus:
    return RedisBus(redis_url) if redis_url else Bus()
