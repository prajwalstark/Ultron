"""Application configuration, read from environment variables and validated at startup."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All settings use the ``OPENTEAMMATE_`` prefix, e.g. ``OPENTEAMMATE_PORT=8700``."""

    model_config = SettingsConfigDict(
        env_prefix="OPENTEAMMATE_", env_file=(".env", "../.env"), extra="ignore"
    )

    # Server
    host: str = "127.0.0.1"
    port: int = Field(default=8700, ge=1, le=65535)
    public_url: str = "http://localhost:8700"
    allowed_origins: str = ""
    #: Addresses or networks of reverse proxies whose X-Forwarded-For header is believed.
    trusted_proxies: str = ""
    static_dir: Path | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    # Storage
    data_dir: Path = Path("~/.openteammate")
    database_url: str = ""
    redis_url: str = ""
    secret_key: str = ""
    max_upload_mb: int = Field(default=25, ge=1, le=512)
    workspace_retention_days: int = Field(default=14, ge=1)

    # Worker
    worker_enabled: bool = True
    worker_concurrency: int = Field(default=4, ge=1, le=64)
    lease_seconds: int = Field(default=45, ge=5)
    poll_interval_seconds: int = Field(default=60, ge=5)
    scheduler_interval_seconds: float = Field(default=5.0, gt=0)

    # Models
    ollama_url: str = "http://localhost:11434"
    llm_timeout_seconds: int = Field(default=600, ge=5)

    # Sandbox
    sandbox: Literal["auto", "bwrap", "docker", "runner", "none"] = "auto"
    sandbox_image: str = "openteammate-sandbox:latest"
    sandbox_runner_url: str = ""
    sandbox_runner_token: str = ""
    sandbox_network: bool = False
    sandbox_timeout_seconds: int = Field(default=300, ge=1, le=3600)
    sandbox_memory_mb: int = Field(default=2048, ge=128)
    sandbox_cpus: float = Field(default=2.0, gt=0)
    sandbox_extra_ro_paths: str = ""

    # Tools
    searxng_url: str = ""

    @field_validator("public_url", "ollama_url", "searxng_url", "sandbox_runner_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @model_validator(mode="after")
    def _resolve(self) -> Settings:
        self.data_dir = self.data_dir.expanduser().resolve()
        if not self.database_url:
            self.database_url = f"sqlite+aiosqlite:///{self.data_dir / 'openteammate.db'}"
        elif self.database_url.startswith(("postgres://", "postgresql://")):
            self.database_url = "postgresql+asyncpg://" + self.database_url.split("://", 1)[1]
        parts = urlsplit(self.public_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("OPENTEAMMATE_PUBLIC_URL must be an absolute http(s) URL")
        if self.sandbox == "runner" and not (self.sandbox_runner_url and self.sandbox_runner_token):
            raise ValueError(
                "OPENTEAMMATE_SANDBOX=runner needs OPENTEAMMATE_SANDBOX_RUNNER_URL and "
                "OPENTEAMMATE_SANDBOX_RUNNER_TOKEN"
            )
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def cookie_secure(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def origins(self) -> set[str]:
        """Origins that may make state-changing browser requests or open a WebSocket."""
        parts = urlsplit(self.public_url)
        found = {f"{parts.scheme}://{parts.netloc}"}
        if parts.hostname in ("localhost", "127.0.0.1"):
            port = f":{parts.port}" if parts.port else ""
            found |= {f"{parts.scheme}://localhost{port}", f"{parts.scheme}://127.0.0.1{port}"}
        found |= {o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()}
        return found

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def memory_dir(self) -> Path:
        return self.data_dir / "memory"

    @property
    def workspaces_dir(self) -> Path:
        return self.data_dir / "workspaces"

    @property
    def repos_dir(self) -> Path:
        return self.data_dir / "repos"

    def ensure_dirs(self) -> None:
        """Create the data directories, readable only by the owner."""
        for path in (
            self.data_dir,
            self.uploads_dir,
            self.memory_dir,
            self.workspaces_dir,
            self.repos_dir,
        ):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)


@lru_cache
def get_settings() -> Settings:
    return Settings()
