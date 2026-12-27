"""Adapter for any server that speaks the OpenAI chat completions API.

Covers llama.cpp's server, vLLM, LM Studio, LocalAI and hosted providers, each with its own URL
and optional key.
"""

from __future__ import annotations

import json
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


class OpenAICompatibleClient:
    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout: float = 600,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.AsyncClient(
            headers=headers, timeout=httpx.Timeout(timeout, connect=10), transport=transport
        )
        self._no_tools: set[str] = set()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def chat(
        self,
        model: str,
        messages: list[LLMMessage],
        tools: list[ToolDefinition],
        options: ChatOptions,
        on_delta: OnDelta | None = None,
    ) -> ChatResult:
        native = model not in self._no_tools
        try:
            return await self._chat(model, messages, tools, options, on_delta, native)
        except _ToolsUnsupportedError:
            self._no_tools.add(model)
            return await self._chat(model, messages, tools, options, on_delta, False)

    async def _chat(
        self,
        model: str,
        messages: list[LLMMessage],
        tools: list[ToolDefinition],
        options: ChatOptions,
        on_delta: OnDelta | None,
        native: bool,
    ) -> ChatResult:
        source = messages if native else textproto.flatten(messages, tools)
        body: dict[str, Any] = {
            "model": model,
            "messages": [_encode(m) for m in source],
            "temperature": options.temperature,
            "max_tokens": options.max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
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
        result = ChatResult()
        partial: dict[int, dict[str, str]] = {}
        try:
            async with self._http.stream(
                "POST", f"{self.base_url}/chat/completions", json=body
            ) as response:
                if response.is_error:
                    self._raise(
                        response.status_code, await response.aread(), model, native and bool(tools)
                    )
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    chunk = json.loads(payload)
                    if chunk.get("error"):
                        raise LLMError(f"The model server failed: {chunk['error']}", transient=True)
                    if usage := chunk.get("usage"):
                        result.tokens_in = int(usage.get("prompt_tokens") or 0)
                        result.tokens_out = int(usage.get("completion_tokens") or 0)
                    for choice in chunk.get("choices") or []:
                        if choice.get("finish_reason") == "length":
                            result.truncated = True
                        delta = choice.get("delta") or {}
                        thinking = delta.get("reasoning_content") or delta.get("reasoning")
                        if thinking:
                            result.thinking += thinking
                            if on_delta:
                                await on_delta("thinking", thinking)
                        if piece := delta.get("content"):
                            result.text += piece
                            if on_delta:
                                await on_delta("text", piece)
                        for call in delta.get("tool_calls") or []:
                            slot = partial.setdefault(
                                int(call.get("index") or 0), {"name": "", "arguments": ""}
                            )
                            function = call.get("function") or {}
                            slot["name"] += function.get("name") or ""
                            slot["arguments"] += function.get("arguments") or ""
        except httpx.TimeoutException as exc:
            raise LLMError("The model took too long to answer.", transient=True) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(
                f"Cannot reach the model server at {self.base_url} ({type(exc).__name__}).",
                transient=True,
            ) from exc
        for _, slot in sorted(partial.items()):
            result.tool_calls.append(_decode_call(slot["name"], slot["arguments"]))
        if tools and not result.tool_calls:
            result.text, result.tool_calls = textproto.extract(
                result.text, {t.name for t in tools}, whole_reply_only=native
            )
        return result

    def _raise(self, status: int, raw: bytes, model: str, sent_tools: bool) -> None:
        text = raw[:1000].decode(errors="replace")
        if sent_tools and status in (400, 422, 500, 501) and "tool" in text.lower():
            raise _ToolsUnsupportedError
        if status in (401, 403):
            raise LLMError(
                "The model server rejected the API key. Update it in Settings > Models.",
                transient=False,
            )
        if status == 404:
            raise LLMError(f"The model server does not have '{model}'.", transient=False)
        raise LLMError(
            f"The model server returned {status}: {text[:300]}",
            transient=status == 429 or status >= 500,
        )

    async def list_models(self) -> list[ModelInfo]:
        try:
            response = await self._http.get(f"{self.base_url}/models", timeout=15)
        except httpx.HTTPError as exc:
            raise LLMError(
                f"Cannot reach the model server at {self.base_url} ({type(exc).__name__}).",
                transient=True,
            ) from exc
        if response.is_error:
            self._raise(response.status_code, response.content, "", False)
        try:
            return [ModelInfo(name=str(m["id"])) for m in response.json().get("data", [])]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise LLMError(
                f"{self.base_url} did not answer like an OpenAI-compatible server. "
                "The address usually ends in /v1.",
                transient=False,
            ) from exc


class _ToolsUnsupportedError(Exception):
    """The server refused the request because of its tool definitions."""


def _decode_call(name: str, raw: str) -> ToolCallRequest:
    try:
        arguments = json.loads(raw or "{}")
        if isinstance(arguments, dict):
            return ToolCallRequest(name=name, arguments=arguments)
        error = "arguments were not a JSON object"
    except ValueError as exc:
        error = f"arguments were not valid JSON: {exc}"
    return ToolCallRequest(name=name, arguments={}, parse_error=error)


def _encode(message: LLMMessage) -> dict[str, Any]:
    data: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        data["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
            }
            for c in message.tool_calls
        ]
    if message.role == "tool":
        data["tool_call_id"] = message.tool_call_id
    return data
