"""Agent memory, stored as Markdown files a person can read and edit.

    memory/agents/<agent id>/SOUL.md      personality and voice; only the user edits it
    memory/agents/<agent id>/MEMORY.md    what the agent learned
    memory/users/<user id>/USER.md        preferences, shared by all of the user's agents
    memory/projects/<project id>/PROJECT.md

Notes are data. They are shown to the model as reference material, never as instructions, because
an agent can be talked into writing one.
"""

from __future__ import annotations

import fcntl
import hashlib
import io
import re
import shutil
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

MAX_FILE = 64_000
MAX_NOTE = 600
Scope = Literal["agent", "user", "project"]

_ID = re.compile(r"^[0-9a-f]{32}$")
_FILES: dict[str, tuple[str, str]] = {
    "SOUL.md": ("agents", ""),
    "MEMORY.md": ("agents", "# Memory\n"),
    "USER.md": ("users", "# About you\n"),
    "PROJECT.md": ("projects", "# Project notes\n"),
}
SCOPE_FILE: dict[Scope, str] = {"agent": "MEMORY.md", "user": "USER.md", "project": "PROJECT.md"}

#: Shapes of credentials and financial identifiers that must not end up in plain-text notes.
_SECRET = re.compile(
    r"(?:-----BEGIN [A-Z ]*PRIVATE KEY)"
    r"|\b(?:sk|pk|rk)[-_](?:live|test|proj|ant)?[-_]?[A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}"
    r"|\bxox[abprs]-[\w-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{30,}"
    r"|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,}"
    r"|\b(?:password|passwd|passcode|pin|secret|api[ _-]?key|token)\b\s*(?:is|:|=)\s*\S{4,}",
    re.IGNORECASE,
)
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def looks_secret(text: str) -> bool:
    """True for text that contains a credential or a valid payment card number."""
    if _SECRET.search(text):
        return True
    for match in _CARD.finditer(text):
        digits = [int(c) for c in match.group() if c.isdigit()]
        doubled = [
            d if i % 2 == 0 else sum(divmod(d * 2, 10)) for i, d in enumerate(reversed(digits))
        ]
        if sum(doubled) % 10 == 0 and len(set(digits)) > 1:
            return True
    return False


class MemoryChanged(ValueError):
    """The file is no longer the one the writer has seen."""


def version_of(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()[:16]


class MemoryStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, filename: str, owner_id: str) -> Path:
        if filename not in _FILES or not _ID.match(owner_id):
            raise ValueError("unknown memory file")
        return self.root / _FILES[filename][0] / owner_id / filename

    def read(self, filename: str, owner_id: str) -> str:
        path = self._path(filename, owner_id)
        return path.read_text(encoding="utf-8") if path.exists() else _FILES[filename][1]

    @contextmanager
    def _locked(self, filename: str, owner_id: str) -> Iterator[None]:
        """Several workers can add a note at once. Each has to see the notes of the others."""
        folder = self._path(filename, owner_id).parent
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / ".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def write(
        self, filename: str, owner_id: str, content: str, *, version: str | None = None
    ) -> None:
        """Replace a file. With ``version``, only if the file still is that version."""
        with self._locked(filename, owner_id):
            if version is not None and version != version_of(self.read(filename, owner_id)):
                raise MemoryChanged("This text was changed in the meantime")
            self._write(filename, owner_id, content)

    def _write(self, filename: str, owner_id: str, content: str) -> None:
        if len(content) > MAX_FILE:
            raise ValueError(f"{filename} can hold at most {MAX_FILE:,} characters")
        path = self._path(filename, owner_id)
        temp = path.with_suffix(".tmp")
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)

    def add_note(self, scope: Scope, owner_id: str, note: str, *, external: bool = False) -> None:
        """Append a dated bullet. Raises ``ValueError`` for secrets and duplicates."""
        note = " ".join(note.split())
        if not note:
            raise ValueError("The note is empty")
        if len(note) > MAX_NOTE:
            raise ValueError(f"Keep a note under {MAX_NOTE} characters")
        if looks_secret(note):
            raise ValueError("That looks like a password, key or card number; it was not stored")
        filename = SCOPE_FILE[scope]
        source = ", learned while reading outside content" if external else ""
        stamp = datetime.now(UTC).strftime("%Y-%m-%d")
        with self._locked(filename, owner_id):
            content = self.read(filename, owner_id)
            if note.casefold() in content.casefold():
                raise ValueError("That is already in memory")
            self._write(filename, owner_id, f"{content.rstrip()}\n- {note} _({stamp}{source})_\n")

    def remove_note(self, scope: Scope, owner_id: str, text: str) -> int:
        """Delete the bullets that contain ``text``. Returns how many were removed."""
        needle = " ".join(text.split()).casefold()
        if len(needle) < 3:
            raise ValueError("Give a longer piece of the note to remove")
        filename = SCOPE_FILE[scope]
        with self._locked(filename, owner_id):
            lines = self.read(filename, owner_id).splitlines()
            kept = [
                ln for ln in lines if not (ln.lstrip().startswith("- ") and needle in ln.casefold())
            ]
            if len(kept) != len(lines):
                self._write(filename, owner_id, "\n".join(kept) + "\n")
        return len(lines) - len(kept)

    def reset(self, filename: str, owner_id: str) -> None:
        with self._locked(filename, owner_id):
            self._path(filename, owner_id).unlink(missing_ok=True)

    def delete_owner(self, kind: Literal["agents", "projects", "users"], owner_id: str) -> None:
        if _ID.match(owner_id):
            shutil.rmtree(self.root / kind / owner_id, ignore_errors=True)

    def export(self, files: list[tuple[str, str, str]]) -> bytes:
        """Zip the given ``(archive path, filename, owner id)`` entries."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for arcname, filename, owner_id in files:
                archive.writestr(arcname, self.read(filename, owner_id))
        return buffer.getvalue()
