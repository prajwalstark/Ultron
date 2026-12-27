"""Types shared by the model adapters."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

#: Called with ("text" | "thinking", chunk) while the model is writing.
OnDelta = Callable[[Literal["text", "thinking"], str], Awaitable[None]]


class LLMError(Exception):
    """A model call failed. ``transient`` errors are worth retrying; others need a person."""

    def __init__(self, message: str, *, transient: bool) -> None:
        super().__init__(message)
        self.transient = transient


@dataclass
class ToolCallRequest:
    name: str
    arguments: dict[str, Any]
    id: str = ""
    parse_error: str = ""


@dataclass
class LLMMessage:
    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tool_call_id: str = ""
    tool_name: str = ""


@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ChatOptions:
    temperature: float = 0.3
    context_tokens: int = 8192
    max_output_tokens: int = 2048
    thinking: bool = False


@dataclass
class ChatResult:
    text: str = ""
    thinking: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    truncated: bool = False


@dataclass
class ModelInfo:
    name: str
    size_bytes: int = 0
    parameters: str = ""
    quantization: str = ""
    context_length: int = 0
    #: None when the server does not say.
    tools: bool | None = None
    thinking: bool | None = None


class LLMClient(Protocol):
    async def chat(
        self,
        model: str,
        messages: list[LLMMessage],
        tools: list[ToolDefinition],
        options: ChatOptions,
        on_delta: OnDelta | None = None,
    ) -> ChatResult: ...

    async def list_models(self) -> list[ModelInfo]: ...

    async def aclose(self) -> None: ...
