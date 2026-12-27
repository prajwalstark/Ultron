"""Encryption of stored credentials.

AES-256-GCM, with the owning row bound in as associated data so a ciphertext copied to another row
does not decrypt. The key file may hold several keys, one per line: the first encrypts, the rest
only decrypt. That is what makes rotation possible (``openteammate rotate-key``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class VaultError(Exception):
    """A stored credential could not be decrypted."""


class Vault:
    def __init__(self, keys: list[str]) -> None:
        if not keys:
            raise VaultError("no encryption key")
        self._keys = [hashlib.sha256(b"openteammate-vault:" + k.encode()).digest() for k in keys]
        self._ids = [hashlib.sha256(k).hexdigest()[:8] for k in self._keys]

    @classmethod
    def open(cls, data_dir: Path, configured: str = "") -> Vault:
        """Use the configured keys, or create ``secret.key`` (mode 0600) on first run.

        ``configured`` may hold several keys separated by commas, newest first.
        """
        if configured:
            keys = [k.strip() for k in configured.split(",") if k.strip()]
            if any(len(k) < 32 for k in keys):
                raise VaultError("OPENTEAMMATE_SECRET_KEY must be at least 32 characters")
            return cls(keys)
        path = data_dir / "secret.key"
        if not path.exists():
            write_key_file(path, [secrets.token_urlsafe(48)])
        return cls(read_key_file(path))

    def encrypt(self, value: Any, context: str) -> str:
        nonce = os.urandom(12)
        sealed = AESGCM(self._keys[0]).encrypt(nonce, json.dumps(value).encode(), context.encode())
        return f"v1.{self._ids[0]}.{base64.urlsafe_b64encode(nonce + sealed).decode()}"

    def decrypt(self, token: str, context: str) -> Any:
        try:
            version, key_id, body = token.split(".", 2)
            raw = base64.urlsafe_b64decode(body)
            if version != "v1":
                raise ValueError(version)
            key = self._keys[self._ids.index(key_id)]
            return json.loads(AESGCM(key).decrypt(raw[:12], raw[12:], context.encode()))
        except (ValueError, InvalidTag) as exc:
            raise VaultError(
                "This credential cannot be decrypted with the current secret key. "
                "Restore the original key, or enter the credential again."
            ) from exc

    def needs_rotation(self, token: str) -> bool:
        return token.split(".")[1:2] != [self._ids[0]]


def read_key_file(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text().splitlines() if line.strip()]


def write_key_file(path: Path, keys: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("\n".join(keys) + "\n")
    temp.replace(path)
