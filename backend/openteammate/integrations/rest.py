"""User-defined REST tools: one HTTP request with typed parameters."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from ..models import RestTool, Risk
from ..security.net import BlockedAddressError, guarded_client, read_limited
from ..tools.base import ToolContext, ToolError, ToolOutput, ToolSpec

PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
TYPES = ("string", "integer", "number", "boolean")


def check_definition(method: str, url: str, parameters: list[dict[str, Any]]) -> None:
    """Raise ``ValueError`` with a message for the user if the definition cannot work."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter a full address starting with https://")
    if "{" in parts.netloc or "{" in parts.scheme:
        raise ValueError("Parameters cannot be part of the host name")
    names = [p["name"] for p in parameters]
    if len(set(names)) != len(names):
        raise ValueError("Two parameters have the same name")
    missing = set(PLACEHOLDER.findall(url)) - set(names)
    if missing:
        raise ValueError(f"The address uses {', '.join(sorted(missing))}, which is not a parameter")


def rest_spec(row: RestTool) -> ToolSpec:
    properties = {
        p["name"]: {"type": p.get("type", "string"), "description": p.get("description", "")}
        for p in row.parameters
    }
    schema = {
        "type": "object",
        "properties": properties,
        "required": [p["name"] for p in row.parameters if p.get("required", True)],
        "additionalProperties": False,
    }

    host = urlsplit(row.url).netloc

    async def handler(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        in_path = set(PLACEHOLDER.findall(row.url))
        # Quoting every reserved character keeps a value from adding path segments or a query.
        url = PLACEHOLDER.sub(lambda m: quote(str(args.get(m.group(1), "")), safe=""), row.url)
        rest = {k: v for k, v in args.items() if k not in in_path}
        headers = {}
        if row.secret:
            headers = ctx.services.vault.decrypt(row.secret, f"rest_tool:{row.id}")
        kwargs: dict[str, Any] = {"headers": headers}
        if row.method in ("GET", "DELETE"):
            kwargs["params"] = rest
        else:
            kwargs["json"] = rest
        private = ctx.user.role == "admin"
        client = (
            httpx.AsyncClient(timeout=30) if private else guarded_client(follow_redirects=False)
        )
        try:
            async with client, client.stream(row.method, url, **kwargs) as response:
                body, truncated = await read_limited(response, 1_000_000)
                status = response.status_code
        except BlockedAddressError as exc:
            raise ToolError(str(exc)) from exc
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ToolError(f"The request failed ({type(exc).__name__})") from exc
        text = body.decode("utf-8", "replace")
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=1)
        except ValueError:
            pass
        for value in headers.values():  # an API that echoes headers must not leak them
            if len(str(value)) >= 8:
                text = text.replace(str(value), "[redacted]")
        note = "\n(shortened)" if truncated else ""
        return ToolOutput(
            f"Status {status}\n{text}{note}", {"status": status}, is_error=status >= 400
        )

    return ToolSpec(
        name=f"api_{row.name}",
        label=row.name,
        description=row.description,
        parameters=schema,
        risk=Risk(row.risk),
        handler=handler,
        source="rest",
        source_id=row.id,
        untrusted=True,
        repeatable=row.risk == Risk.READ,
        describe=lambda _: f"Use {row.name.replace('_', ' ')} on {host}",
    )
