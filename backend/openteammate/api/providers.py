"""Model providers: local and remote servers that run language models."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..llm.base import ChatOptions, LLMError, LLMMessage, ToolDefinition
from ..llm.ollama import OllamaClient
from ..llm.openai_compat import OpenAICompatibleClient
from ..llm.registry import usable_providers
from ..models import ModelProvider, User, new_id
from ..services import Services
from .deps import AdminUser, ApiError, CurrentUser, Svc, not_found, owned
from .schemas import In, Name, Ok, Out

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/providers", tags=["Models"])

Kind = Literal["ollama", "openai_compatible"]


class ProviderIn(In):
    name: Name
    kind: Kind
    base_url: str = Field(min_length=8, max_length=500)
    #: ``null`` keeps the stored key; an empty string removes it.
    api_key: str | None = Field(default=None, max_length=2000)
    default_model: str = Field(default="", max_length=200)
    is_default: bool = False
    shared: bool = False
    max_concurrency: int = Field(default=2, ge=1, le=64)


class ProviderOut(Out):
    id: str
    name: str
    kind: Kind
    base_url: str
    has_key: bool
    default_model: str
    is_default: bool
    shared: bool
    max_concurrency: int
    created_at: datetime
    #: False for a provider that an administrator shares with you.
    mine: bool


class ModelOut(Out):
    name: str
    size_bytes: int
    parameters: str
    quantization: str
    context_length: int
    tools: bool | None
    thinking: bool | None


class ModelList(Out):
    models: list[ModelOut]
    #: Why the list is empty, when the server could not be reached.
    error: str = ""


class DetectedOut(Out):
    kind: Kind
    name: str
    base_url: str
    models: list[str]
    already_added: bool


class ModelIn(In):
    model: str = Field(min_length=1, max_length=200, pattern=r"^[\w.:/@-]+$")


class ModelTestOut(Out):
    ok: bool
    reply: str
    seconds: float
    tokens_per_second: float
    #: Whether the model used a tool when asked to, which most tasks depend on.
    used_tool: bool


class PullOut(Out):
    model: str
    status: str
    completed: int = 0
    total: int = 0
    error: str = ""
    done: bool = False


def _present(row: ModelProvider, user: User) -> ProviderOut:
    return ProviderOut(
        **{k: getattr(row, k) for k in ProviderOut.model_fields if k not in ("has_key", "mine")},
        has_key=bool(row.secret),
        mine=row.user_id == user.id,
    )


async def _usable(session: AsyncSession, provider_id: str, user: User) -> ModelProvider:
    row = await session.scalar(usable_providers(user.id).where(ModelProvider.id == provider_id))
    if row is None:
        raise not_found("This model provider")
    return row


def _apply(services: Services, user: User, row: ModelProvider, body: ProviderIn) -> None:
    url = body.base_url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query:
        raise ApiError(
            422,
            "Enter a full address such as http://localhost:11434",
            errors={"base_url": "Not valid"},
        )
    if body.shared and user.role != "admin":
        raise ApiError(403, "Only an administrator can share a model provider")
    if row.secret and body.api_key is None and urlsplit(row.base_url).netloc != parts.netloc:
        # Otherwise changing the address would send the stored key to a new server.
        raise ApiError(
            422,
            "Enter the API key again, because the address changed",
            errors={"api_key": "Required"},
        )
    row.name, row.kind, row.base_url = body.name, body.kind, url
    row.default_model, row.is_default = body.default_model.strip(), body.is_default
    row.shared, row.max_concurrency = body.shared, body.max_concurrency
    row.allow_private = user.role == "admin"
    if body.api_key is not None:
        key = body.api_key.strip()
        row.secret = services.vault.encrypt({"api_key": key}, f"provider:{row.id}") if key else None


async def _only_default(session: AsyncSession, row: ModelProvider) -> None:
    if row.is_default:
        await session.execute(
            update(ModelProvider)
            .where(ModelProvider.user_id == row.user_id, ModelProvider.id != row.id)
            .values(is_default=False)
        )


@router.get("")
async def list_providers(user: CurrentUser, services: Svc) -> list[ProviderOut]:
    async with services.db.read() as session:
        return [_present(row, user) for row in await session.scalars(usable_providers(user.id))]


@router.post("", status_code=201)
async def add_provider(body: ProviderIn, user: CurrentUser, services: Svc) -> ProviderOut:
    row = ModelProvider(id=new_id(), user_id=user.id)
    _apply(services, user, row, body)
    async with services.tx() as tx:
        first = await tx.session.scalar(usable_providers(user.id).limit(1)) is None
        row.is_default = row.is_default or first
        tx.session.add(row)
        await tx.session.flush()
        await _only_default(tx.session, row)
        tx.record(user.id, "provider.added", f"Added the model provider {row.name}", actor="user")
    return _present(row, user)


@router.put("/{provider_id}")
async def update_provider(
    provider_id: str, body: ProviderIn, user: CurrentUser, services: Svc
) -> ProviderOut:
    async with services.tx() as tx:
        row = await owned(tx.session, ModelProvider, provider_id, user, "This model provider")
        _apply(services, user, row, body)
        await _only_default(tx.session, row)
        tx.record(
            user.id, "provider.changed", f"Changed the model provider {row.name}", actor="user"
        )
    return _present(row, user)


@router.delete("/{provider_id}")
async def delete_provider(provider_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Remove a provider. Teammates that used it fall back to the default one."""
    async with services.tx() as tx:
        row = await owned(tx.session, ModelProvider, provider_id, user, "This model provider")
        await tx.session.delete(row)
        await tx.session.flush()
        if row.is_default:
            heir = await tx.session.scalar(
                select(ModelProvider)
                .where(ModelProvider.user_id == user.id)
                .order_by(ModelProvider.created_at)
                .limit(1)
            )
            if heir:
                heir.is_default = True
        tx.record(
            user.id, "provider.deleted", f"Removed the model provider {row.name}", actor="user"
        )
    return Ok()


@router.get("/{provider_id}/models")
async def list_models(provider_id: str, user: CurrentUser, services: Svc) -> ModelList:
    """Ask the server which models it has right now."""
    async with services.db.read() as session:
        row = await _usable(session, provider_id, user)
    try:
        models = await services.llm.get(row).client.list_models()
    except LLMError as exc:
        return ModelList(models=[], error=str(exc))
    return ModelList(
        models=[ModelOut.model_validate(m) for m in sorted(models, key=lambda m: m.name)]
    )


#: Default ports of common local model servers.
LOCAL_SERVERS: list[tuple[Kind, str, int, str]] = [
    ("ollama", "Ollama", 11434, ""),
    ("openai_compatible", "LM Studio", 1234, "/v1"),
    ("openai_compatible", "llama.cpp", 8080, "/v1"),
    ("openai_compatible", "vLLM", 8000, "/v1"),
]


@router.post("/detect")
async def detect(user: AdminUser, services: Svc) -> list[DetectedOut]:
    """Look for model servers on this machine. ``host.docker.internal`` covers Docker installs."""
    async with services.db.read() as session:
        known = {row.base_url for row in await session.scalars(usable_providers(user.id))}
    candidates: list[tuple[Kind, str, str]] = [("ollama", "Ollama", services.settings.ollama_url)]
    for host in ("localhost", "host.docker.internal"):
        for kind, name, port, path in LOCAL_SERVERS:
            url = f"http://{host}:{port}{path}"
            if url not in [c[2] for c in candidates]:
                candidates.append((kind, name, url))

    async def probe(kind: Kind, name: str, url: str) -> DetectedOut | None:
        client = (
            OllamaClient(url, 3) if kind == "ollama" else OpenAICompatibleClient(url, timeout=3)
        )
        try:
            models = await asyncio.wait_for(client.list_models(), timeout=3)
        except (LLMError, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            return None  # nothing there, or something else is listening on this port
        finally:
            await client.aclose()
        return DetectedOut(
            kind=kind,
            name=name,
            base_url=url,
            models=[m.name for m in models],
            already_added=url in known,
        )

    found = await asyncio.gather(*(probe(*c) for c in candidates))
    return [item for item in found if item]


@router.post("/{provider_id}/test")
async def test_model(
    provider_id: str, body: ModelIn, user: CurrentUser, services: Svc
) -> ModelTestOut:
    """Ask the model to use a tool, and report how it did."""
    async with services.db.read() as session:
        row = await _usable(session, provider_id, user)
    handle = services.llm.get(row)
    tool = ToolDefinition(
        name="get_time",
        description="Get the current time in a city",
        parameters={
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    )
    messages = [LLMMessage("user", "What time is it in Paris right now? Use the get_time tool.")]
    started = time.monotonic()
    try:
        async with asyncio.timeout(180):
            result = await handle.client.chat(
                body.model,
                messages,
                [tool],
                ChatOptions(temperature=0, context_tokens=2048, max_output_tokens=300),
            )
    except LLMError as exc:
        raise ApiError(502, str(exc)) from exc
    except TimeoutError as exc:
        raise ApiError(504, "The model did not answer within 3 minutes") from exc
    seconds = time.monotonic() - started
    return ModelTestOut(
        ok=True,
        reply=result.text[:1000],
        seconds=round(seconds, 1),
        tokens_per_second=round(result.tokens_out / seconds, 1) if seconds else 0,
        used_tool=any(c.name == "get_time" and not c.parse_error for c in result.tool_calls),
    )


# --- Downloads --------------------------------------------------------------------------------


@router.get("/{provider_id}/pulls")
async def list_pulls(
    provider_id: str, user: CurrentUser, services: Svc, request: Request
) -> list[PullOut]:
    """Downloads that run now or ended since the server started."""
    async with services.db.read() as session:
        await _usable(session, provider_id, user)
    pulls: dict[tuple[str, str], PullOut] = request.app.state.pulls
    return [p for (owner, _), p in pulls.items() if owner == provider_id]


@router.post("/{provider_id}/pulls", status_code=202)
async def pull_model(
    provider_id: str, body: ModelIn, user: CurrentUser, services: Svc, request: Request
) -> PullOut:
    """Download a model through Ollama in the background. Progress arrives as live updates."""
    async with services.db.read() as session:
        row = await owned(session, ModelProvider, provider_id, user, "This model provider")
    client = services.llm.get(row).client
    if not isinstance(client, OllamaClient):
        raise ApiError(
            409, "Only Ollama can download models. Load the model in that server instead."
        )
    pulls: dict[tuple[str, str], PullOut] = request.app.state.pulls
    key = (provider_id, body.model)
    current = pulls.get(key)
    if current and not current.done:
        return current
    if sum(not p.done for p in pulls.values()) >= 3:
        raise ApiError(429, "Three downloads are already running")
    pulls[key] = progress = PullOut(model=body.model, status="Starting")
    job = asyncio.create_task(_pull(services, client, row, user, progress))
    request.app.state.jobs.add(job)
    job.add_done_callback(request.app.state.jobs.discard)
    return progress


async def _pull(
    services: Services, client: OllamaClient, row: ModelProvider, user: User, progress: PullOut
) -> None:
    async def announce() -> None:
        event = {"type": "model_pull", "provider_id": row.id, **progress.model_dump()}
        await services.bus.to_user(user.id, event)

    layers: dict[str, tuple[int, int]] = {}
    last = 0.0
    try:
        async for record in client.pull(progress.model):
            _read_progress(record, progress, layers)
            if time.monotonic() - last > 0.5:
                last = time.monotonic()
                await announce()
        progress.status = "Downloaded"
    except LLMError as exc:
        progress.error = str(exc)
    except asyncio.CancelledError:
        progress.error = "Interrupted. Start the download again to continue it."
        raise
    except Exception:
        logger.exception("model download failed")
        progress.error = "The download failed. The server log has the details."
    finally:
        progress.done = True
    if not progress.error:
        async with services.db.write() as session:
            current = await session.get(ModelProvider, row.id)
            if current and not current.default_model:
                current.default_model = progress.model
    await announce()


def _read_progress(
    record: dict[str, Any], progress: PullOut, layers: dict[str, tuple[int, int]]
) -> None:
    if error := record.get("error"):
        raise LLMError(f"Download failed: {str(error)[:300]}", transient=False)
    progress.status = str(record.get("status", ""))[:100]
    if digest := record.get("digest"):
        layers[str(digest)] = (int(record.get("completed") or 0), int(record.get("total") or 0))
    progress.completed = sum(done for done, _ in layers.values())
    progress.total = sum(total for _, total in layers.values())
