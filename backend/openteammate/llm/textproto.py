"""Tool calling for models without native support, and recovery of calls leaked into text.

Small local models often lack tool calling, or print the call as text instead of using the API.
Text is also where quoted web pages end up, so only a block that *ends* the reply counts, and only
when it names a tool that was offered. The normal approval policy still applies to it.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .base import LLMMessage, ToolCallRequest, ToolDefinition

_BLOCK = re.compile(
    r"(?:<tool_call>\s*(?P<a>\{.*?\})\s*(?:</tool_call>|$)"
    r"|```(?:json|tool_call|tool)?\s*(?P<b>\{.*?\})\s*```)\s*$",
    re.DOTALL,
)
_LEADING = re.compile(r"^\s*(\{.*\})\s*$", re.DOTALL)


def instructions(tools: list[ToolDefinition]) -> str:
    lines = [
        "# Tools",
        "To use a tool, end your reply with exactly one block like this and then stop:",
        "<tool_call>",
        '{"name": "tool_name", "arguments": {"key": "value"}}',
        "</tool_call>",
        "You will get the result in the next message. Available tools:",
    ]
    for tool in tools:
        schema = json.dumps(tool.parameters.get("properties", {}), separators=(",", ":"))
        required = ", ".join(tool.parameters.get("required", [])) or "none"
        lines.append(f"- {tool.name}: {tool.description} Arguments: {schema} Required: {required}")
    return "\n".join(lines)


def _as_call(raw: str, names: set[str]) -> ToolCallRequest | None:
    try:
        data: Any = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    name = data.get("name") or data.get("tool") or data.get("function")
    arguments = data.get("arguments", data.get("parameters", {}))
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return None
    if name not in names or not isinstance(arguments, dict):
        return None
    return ToolCallRequest(name=str(name), arguments=arguments)


def extract(
    text: str, names: set[str], *, whole_reply_only: bool
) -> tuple[str, list[ToolCallRequest]]:
    """Split a reply into its prose and a trailing tool call, if there is one."""
    if (bare := _LEADING.match(text)) and (call := _as_call(bare.group(1), names)):
        return "", [call]
    match = _BLOCK.search(text)
    if not match:
        return text, []
    prose = text[: match.start()].strip()
    if whole_reply_only and prose:
        return text, []
    call = _as_call(match.group("a") or match.group("b"), names)
    return (prose, [call]) if call else (text, [])


def flatten(messages: list[LLMMessage], tools: list[ToolDefinition]) -> list[LLMMessage]:
    """Rewrite a transcript so it uses only system, user and assistant text."""
    result: list[LLMMessage] = []
    for message in messages:
        if message.role == "system":
            content = f"{message.content}\n\n{instructions(tools)}" if tools else message.content
            result.append(LLMMessage("system", content))
        elif message.role == "assistant":
            calls = "".join(
                "\n<tool_call>\n"
                + json.dumps({"name": c.name, "arguments": c.arguments})
                + "\n</tool_call>"
                for c in message.tool_calls
            )
            result.append(LLMMessage("assistant", (message.content + calls).strip()))
        elif message.role == "tool":
            result.append(LLMMessage("user", f"Result of {message.tool_name}:\n{message.content}"))
        else:
            result.append(message)
    merged: list[LLMMessage] = []
    for message in result:
        if merged and merged[-1].role == message.role == "user":
            merged[-1] = LLMMessage("user", f"{merged[-1].content}\n\n{message.content}")
        else:
            merged.append(message)
    return merged
