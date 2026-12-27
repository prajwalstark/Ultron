"""Creates and reuses model clients, and limits how many calls each provider serves at once."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from ..models import ModelProvider
from ..security.vault import Vault
from .base import LLMClient
from .ollama import OllamaClient
from .openai_compat import OpenAICompatibleClient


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
        if provider.kind == "ollama":
            return OllamaClient(provider.base_url, self._timeout, key)
        return OpenAICompatibleClient(provider.base_url, key, self._timeout)

    async def aclose(self) -> None:
        for _, handle in self._handles.values():
            await handle.client.aclose()
        self._handles.clear()
