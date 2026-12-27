"""Ollama adapter, using its native API so the context window can be set per request.

Ollama silently drops the start of a prompt that exceeds ``num_ctx``, which would cut off the
system prompt. The runtime budgets the prompt to ``context_tokens`` and passes the same number here.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx

from . import textproto
from .base import (
    ChatOptions,
    ChatResult,
    LLMError,
    LLMMessage,
    ModelInfo,
    OnDelta,
    ToolCallRequest,
    ToolDefinition,
)

logger = logging.getLogger(__name__)


class OllamaClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 600,
        api_key: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        # The first token can take minutes on a CPU while the model loads.
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout, connect=5),
            transport=transport,
        )
        self._capabilities: dict[str, list[str]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    def _unreachable(self, exc: Exception) -> LLMError:
        return LLMError(
            f"Cannot reach Ollama at {self.base_url}. Start it with `ollama serve`, or change the "
            f"address in Settings > Models. ({type(exc).__name__})",
            transient=True,
        )

    async def capabilities(self, model: str) -> list[str]:
        if model not in self._capabilities:
            try:
                response = await self._http.post("/api/show", json={"model": model}, timeout=30)
            except httpx.HTTPError as exc:
                raise self._unreachable(exc) from exc
            if response.status_code == 404:
                raise LLMError(
                    f"The model '{model}' is not installed. Download it in Settings > Models or "
                    f"run `ollama pull {model}`.",
                    transient=False,
                )
            if response.is_error:
                raise LLMError(f"Ollama returned {response.status_code}", transient=True)
            self._capabilities[model] = list(response.json().get("capabilities") or [])
        return self._capabilities[model]

    async def chat(
        self,
        model: str,
        messages: list[LLMMessage],
        tools: list[ToolDefinition],
        options: ChatOptions,
        on_delta: OnDelta | None = None,
    ) -> ChatResult:
        capabilities = await self.capabilities(model)
        native = "tools" in capabilities
        body: dict[str, Any] = {
            "model": model,
            "stream": True,
            "messages": [
                _encode(m) for m in (messages if native else textproto.flatten(messages, tools))
            ],
            "options": {
                "temperature": options.temperature,
                "num_ctx": options.context_tokens,
                "num_predict": options.max_output_tokens,
            },
        }
        if native and tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        if "thinking" in capabilities:
            body["think"] = options.thinking
        result = ChatResult()
        async for chunk in self._stream(body, model):
            message = chunk.get("message") or {}
            for key, kind in (("thinking", "thinking"), ("content", "text")):
                if piece := message.get(key):
                    setattr(result, kind, getattr(result, kind) + piece)
                    if on_delta:
                        await on_delta(kind, piece)  # type: ignore[arg-type]
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                arguments = function.get("arguments") or {}
                parse_error = "" if isinstance(arguments, dict) else "arguments were not an object"
                result.tool_calls.append(
                    ToolCallRequest(
                        name=str(function.get("name", "")),
                        arguments=arguments if isinstance(arguments, dict) else {},
                        parse_error=parse_error,
                    )
                )
            if chunk.get("done"):
                result.tokens_in = int(chunk.get("prompt_eval_count") or 0)
                result.tokens_out = int(chunk.get("eval_count") or 0)
                result.truncated = chunk.get("done_reason") == "length"
        if tools and not result.tool_calls:
            names = {t.name for t in tools}
            result.text, result.tool_calls = textproto.extract(
                result.text, names, whole_reply_only=native
            )
        return result

    async def _stream(self, body: dict[str, Any], model: str) -> AsyncIterator[dict[str, Any]]:
        try:
            async with self._http.stream("POST", "/api/chat", json=body) as response:
                if response.is_error:
                    detail = _error_text(await response.aread())
                    if response.status_code == 404:
                        self._capabilities.pop(model, None)
                        raise LLMError(f"The model '{model}' is not installed.", transient=False)
                    raise LLMError(
                        f"Ollama returned {response.status_code}: {detail}",
                        transient=response.status_code >= 500 or response.status_code == 429,
                    )
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise LLMError(f"Ollama failed: {chunk['error']}", transient=True)
                    yield chunk
        except httpx.TimeoutException as exc:
            raise LLMError("The model took too long to answer.", transient=True) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise self._unreachable(exc) from exc

    async def list_models(self) -> list[ModelInfo]:
        try:
            response = await self._http.get("/api/tags", timeout=10)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc
        models = []
        for item in response.json().get("models", []):
            details = item.get("details") or {}
            capabilities = item.get("capabilities")
            if capabilities is not None and "completion" not in capabilities:
                continue  # embedding-only
            models.append(
                ModelInfo(
                    name=item["name"],
                    size_bytes=int(item.get("size") or 0),
                    parameters=str(details.get("parameter_size") or ""),
                    quantization=str(details.get("quantization_level") or ""),
                    context_length=int(details.get("context_length") or 0),
                    tools=None if capabilities is None else "tools" in capabilities,
                    thinking=None if capabilities is None else "thinking" in capabilities,
                )
            )
        return models

    async def pull(self, model: str) -> AsyncIterator[dict[str, Any]]:
        """Download a model, yielding Ollama's progress records."""
        try:
            async with self._http.stream(
                "POST", "/api/pull", json={"model": model}, timeout=httpx.Timeout(None, connect=5)
            ) as response:
                if response.is_error:
                    detail = _error_text(await response.aread())
                    raise LLMError(f"Download failed: {detail}", transient=False)
                async for line in response.aiter_lines():
                    if line.strip():
                        yield json.loads(line)
        except httpx.HTTPError as exc:
            raise self._unreachable(exc) from exc


def _encode(message: LLMMessage) -> dict[str, Any]:
    data: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        data["tool_calls"] = [
            {"function": {"name": c.name, "arguments": c.arguments}} for c in message.tool_calls
        ]
    if message.role == "tool":
        data["tool_name"] = message.tool_name
    return data


def _error_text(raw: bytes) -> str:
    try:
        return str(json.loads(raw).get("error", ""))[:500]
    except (ValueError, AttributeError):
        return raw[:200].decode(errors="replace")
