"""Framework for native integrations.

An integration is a ``Provider``: how to authenticate, and a set of actions with an argument model
and a risk level. Agents reach an action only through a grant, and the policy decides whether it
runs. Credentials stay in ``Client``; neither the model nor the browser ever sees them.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from ..models import Connection, Risk
from ..tools.base import ToolArgs, ToolContext, ToolError, ToolOutput, ToolSpec, schema_of


class IntegrationError(Exception):
    """A connected app refused or failed. The message is safe to show."""

    def __init__(self, message: str, *, auth: bool = False) -> None:
        super().__init__(message)
        self.auth = auth


@dataclass(frozen=True)
class AuthField:
    key: str
    label: str
    secret: bool = False
    help: str = ""
    placeholder: str = ""
    required: bool = True
    default: str = ""


@dataclass(frozen=True)
class OAuth2:
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...]
    params: dict[str, str] = field(default_factory=dict)
    pkce: bool = True
    #: How client credentials are sent when exchanging the code.
    client_auth: Literal["body", "basic"] = "body"
    body: Literal["form", "json"] = "form"
    scope_separator: str = " "
    #: Where the operator registers the OAuth app.
    console_url: str = ""


@dataclass(frozen=True)
class AuthMethod:
    kind: Literal["oauth2", "token", "password"]
    label: str
    guide: tuple[str, ...]
    fields: tuple[AuthField, ...] = ()
    oauth: OAuth2 | None = None


ActionHandler = Callable[["Client", Any], Awaitable[Any]]


@dataclass(frozen=True)
class Action:
    name: str
    description: str
    risk: Risk
    handler: ActionHandler
    args: type[ToolArgs]
    describe: Callable[[dict[str, Any]], str] | None


class Client:
    """An authenticated session with one connected account."""

    def __init__(
        self,
        connection: Connection,
        secret: dict[str, Any],
        http: httpx.AsyncClient,
        refresh: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.connection = connection
        self.config: dict[str, Any] = config or connection.config
        self.secret = secret
        self.http = http
        self._refresh = refresh

    async def request(self, method: str, url: str, *, raw: bool = False, **kwargs: Any) -> Any:
        """Call the API. Refreshes an expired token once and waits out one short rate limit."""
        for attempt in range(3):
            try:
                response = await self.http.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                raise IntegrationError(
                    f"Could not reach the service ({type(exc).__name__})"
                ) from exc
            if response.status_code == 401 and self._refresh and attempt == 0:
                self.http.headers.update(await self._refresh())
                continue
            if response.status_code == 429 and attempt < 2:
                wait = response.headers.get("retry-after", "2")
                seconds = float(wait) if wait.replace(".", "", 1).isdigit() else 2.0
                if seconds <= 10:
                    await asyncio.sleep(seconds)
                    continue
            break
        if response.status_code == 401:
            raise IntegrationError(
                "The service rejected the credentials. Connect the account again.", auth=True
            )
        if response.is_error:
            detail = " ".join(response.text.split())[:400]
            raise IntegrationError(f"The service answered {response.status_code}: {detail}")
        if raw:
            return response
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise IntegrationError("The service sent an unexpected answer") from exc

    async def get(self, url: str, **params: Any) -> Any:
        return await self.request(
            "GET", url, params={k: v for k, v in params.items() if v not in (None, "")}
        )

    async def post(self, url: str, body: Any = None) -> Any:
        return await self.request("POST", url, json=body)

    async def patch(self, url: str, body: Any) -> Any:
        return await self.request("PATCH", url, json=body)

    async def put(self, url: str, body: Any) -> Any:
        return await self.request("PUT", url, json=body)

    async def delete(self, url: str) -> Any:
        return await self.request("DELETE", url)


PollResult = tuple[list[dict[str, Any]], dict[str, Any]]


class Provider:
    """One supported app."""

    def __init__(
        self,
        key: str,
        name: str,
        *,
        category: str,
        blurb: str,
        base_url: str,
        auth: tuple[AuthMethod, ...],
        headers: Callable[[dict[str, Any]], dict[str, str]] | None = None,
        site: Callable[[dict[str, Any]], str] | None = None,
    ) -> None:
        self.key = key
        self.name = name
        self.category = category
        self.blurb = blurb
        self.auth = auth
        self.actions: dict[str, Action] = {}
        self._base_url = base_url
        self._headers = headers or (
            lambda s: {"Authorization": f"Bearer {s.get('access_token') or s.get('token', '')}"}
        )
        self._site = site
        self._identify: Callable[[Client], Awaitable[str]] | None = None
        self._poll: (
            Callable[[Client, dict[str, Any], dict[str, Any]], Awaitable[PollResult]] | None
        ) = None
        #: Event kinds this provider can poll for, e.g. ("email",).
        self.polls: str = ""

    def action(
        self,
        name: str,
        description: str,
        risk: Risk,
        describe: Callable[[dict[str, Any]], str] | None = None,
    ) -> Callable[[ActionHandler], ActionHandler]:
        def register(handler: ActionHandler) -> ActionHandler:
            args = list(inspect.signature(handler, eval_str=True).parameters.values())[1].annotation
            self.actions[name] = Action(name, description, risk, handler, args, describe)
            return handler

        return register

    def identify(
        self, handler: Callable[[Client], Awaitable[str]]
    ) -> Callable[[Client], Awaitable[str]]:
        """Register the call that proves a credential works and names the account."""
        self._identify = handler
        return handler

    def poller(self, kind: str) -> Callable[[Any], Any]:
        def register(handler: Any) -> Any:
            self._poll = handler
            self.polls = kind
            return handler

        return register

    def auth_method(self, kind: str) -> AuthMethod | None:
        return next((m for m in self.auth if m.kind == kind), None)

    def base_url(self, config: dict[str, Any]) -> str:
        return self._site(config) if self._site else self._base_url

    def headers(self, secret: dict[str, Any]) -> dict[str, str]:
        return self._headers(secret)

    async def test(self, client: Client) -> str:
        """Return the account name, or raise ``IntegrationError``."""
        if self._identify is None:
            raise IntegrationError(f"{self.name} cannot be tested")
        try:
            return (await self._identify(client))[:300]
        except (KeyError, IndexError, TypeError) as exc:
            raise IntegrationError("The service sent an unexpected answer") from exc

    async def poll(
        self, client: Client, config: dict[str, Any], state: dict[str, Any]
    ) -> PollResult:
        if self._poll is None:
            raise IntegrationError(f"{self.name} cannot start automations")
        return await self._poll(client, config, state)

    def tool_specs(self, connection: Connection) -> list[ToolSpec]:
        return [self._spec(connection, action) for action in self.actions.values()]

    def _describer(self, action: Action) -> Callable[[dict[str, Any]], str] | None:
        if (describe := action.describe) is None:
            return None
        return lambda arguments: f"{self.name}: {describe(arguments)}"

    def _spec(self, connection: Connection, action: Action) -> ToolSpec:
        async def handler(ctx: ToolContext, args: ToolArgs) -> ToolOutput:
            from .registry import open_connection

            try:
                async with open_connection(ctx.services, connection) as client:
                    result = await action.handler(client, args)
            except IntegrationError as exc:
                raise ToolError(str(exc)) from exc
            except (KeyError, IndexError, TypeError) as exc:
                raise ToolError(f"{self.name} sent an unexpected answer") from exc
            text = (
                result
                if isinstance(result, str)
                else json.dumps(result, ensure_ascii=False, indent=1)
            )
            return ToolOutput(text or "Done.")

        account = f" Account: {connection.account}." if connection.account else ""
        return ToolSpec(
            name=f"{self.key}_{action.name}",
            label=action.name,
            description=f"{action.description}{account}",
            parameters=schema_of(action.args),
            args_model=action.args,
            risk=action.risk,
            handler=handler,
            source="integration",
            source_id=connection.id,
            untrusted=True,
            repeatable=action.risk is Risk.READ,
            describe=self._describer(action),
        )


def pick(source: Any, *keys: str) -> dict[str, Any]:
    """Keep only useful fields: API responses are far larger than a local model's context."""
    result = {}
    for key in keys:
        value: Any = source
        for part in key.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        if value not in (None, "", [], {}):
            result[key.replace(".", "_")] = value
    return result


def shorten(text: str | None, limit: int = 4000) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + " [...]"
