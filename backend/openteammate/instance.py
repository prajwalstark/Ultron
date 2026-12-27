"""Keeps maintenance commands from running while the server uses the same data directory."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path


class DataInUseError(Exception):
    """A server or worker is running, or a maintenance command is."""


class InstanceLock:
    """Servers and workers share the lock; restore and key rotation need it alone."""

    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._fd = os.open(data_dir / ".lock", os.O_RDWR | os.O_CREAT, 0o600)

    def _take(self, mode: int, message: str) -> None:
        try:
            fcntl.flock(self._fd, mode | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise DataInUseError(message) from exc

    def share(self) -> None:
        self._take(fcntl.LOCK_SH, "A maintenance command is using the data directory")

    def alone(self) -> None:
        self._take(fcntl.LOCK_EX, "Stop OpenTeammate first, then run this command again")

    def release(self) -> None:
        os.close(self._fd)
