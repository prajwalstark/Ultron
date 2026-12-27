"""In-process sliding-window rate limiting."""

from __future__ import annotations

import time
from collections import deque


class RateLimiter:
    def __init__(self, max_keys: int = 20_000) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def check(self, key: str, limit: int, window: float) -> float:
        """Record a hit. Returns 0 when allowed, else the seconds to wait."""
        now = time.monotonic()
        if len(self._hits) > self._max_keys:
            self._hits = {k: q for k, q in self._hits.items() if q and now - q[-1] < 3600}
        queue = self._hits.setdefault(key, deque())
        while queue and now - queue[0] >= window:
            queue.popleft()
        if len(queue) >= limit:
            return max(window - (now - queue[0]), 0.1)
        queue.append(now)
        return 0.0

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)
