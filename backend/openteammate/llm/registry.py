"""Creates and reuses model clients, and limits how many calls each provider serves at once."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Agent, ModelProvider
from ..security.net import GuardedTransport
from ..security.vault import Vault
from .base import LLMClient
from .ollama import OllamaClient
from .openai_compat import OpenAICompatibleClient


def usable_providers(user_id: str) -> Select[ModelProvider]:
    """Providers a person may use, best default first: their own, then shared ones."""
    return (
        select(ModelProvider)
        .where(or_(ModelProvider.user_id == user_id, ModelProvider.shared.is_(True)))
        .order_by(
            (ModelProvider.user_id == user_id).desc(),
            ModelProvider.is_default.desc(),
            ModelProvider.created_at,
        )
    )


async def provider_for(session: AsyncSession, agent: Agent) -> ModelProvider | None:
    """The agent's own provider, or its owner's default if it has none (or lost access to it)."""
    query = usable_providers(agent.user_id)
    if agent.provider_id:
        chosen = await session.scalar(query.where(ModelProvider.id == agent.provider_id))
        if chosen:
            return chosen
    return await session.scalar(query.limit(1))


@dataclass
class ProviderHandle:
    client: LLMClient
    slots: asyncio.Semaphore


class LLMRegistry:
    def __init__(self, vault: Vault, timeout: float) -> None:
        self._vault = vault
        self._timeout = timeout
        self._handles: dict[str, tuple[str, ProviderHandle]] = {}

    def get(self, provider: ModelProvider) -> ProviderHandle:
        fingerprint = (
            f"{provider.kind}|{provider.base_url}|{provider.secret}|{provider.max_concurrency}"
        )
        cached = self._handles.get(provider.id)
        if cached and cached[0] == fingerprint:
            return cached[1]
        handle = ProviderHandle(self.build(provider), asyncio.Semaphore(provider.max_concurrency))
        self._handles[provider.id] = (fingerprint, handle)
        return handle

    def build(self, provider: ModelProvider) -> LLMClient:
        key = ""
        if provider.secret:
            key = self._vault.decrypt(provider.secret, f"provider:{provider.id}")["api_key"]
        # Members may only use model servers on the public internet; see security/net.py.
        transport = None if provider.allow_private else GuardedTransport()
        if provider.kind == "ollama":
            return OllamaClient(provider.base_url, self._timeout, key, transport)
        return OpenAICompatibleClient(provider.base_url, key, self._timeout, transport)

    async def aclose(self) -> None:
        for _, handle in self._handles.values():
            await handle.client.aclose()
        self._handles.clear()
