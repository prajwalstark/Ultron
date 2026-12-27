"""Connected apps: signing in, testing, disconnecting, and custom REST tools."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Query
from fastapi.responses import RedirectResponse
from pydantic import Field, StringConstraints
from sqlalchemy import delete, select, update

from ..integrations import oauth
from ..integrations.base import AuthMethod, Client, IntegrationError, Provider
from ..integrations.registry import PROVIDERS, http_client, open_connection, set_status
from ..integrations.rest import check_definition, rest_spec
from ..models import (
    Agent,
    Automation,
    Connection,
    OAuthApp,
    RestTool,
    Task,
    ToolCall,
    ToolGrant,
    User,
    new_id,
    utcnow,
)
from ..services import Services, Tx
from ..tools.base import ToolContext, ToolError, ToolOutput
from .deps import AdminUser, ApiError, CurrentUser, Svc, not_found, owned
from .schemas import CallStatusName, In, Ok, Out, RiskName

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["Integrations"])


class ConnectionOut(Out):
    id: str
    provider: str
    auth_method: str
    account: str
    status: str
    last_checked_at: datetime | None
    last_error: str
    created_at: datetime


class FieldOut(Out):
    key: str
    label: str
    secret: bool
    help: str
    placeholder: str
    required: bool
    default: str


class MethodOut(Out):
    kind: Literal["oauth2", "token", "password"]
    label: str
    guide: list[str]
    fields: list[FieldOut]
    #: For OAuth: whether an administrator has entered the app's client id and secret.
    ready: bool = True
    console_url: str = ""
    scopes: list[str] = []


class ActionOut(Out):
    name: str
    description: str
    risk: RiskName


class IntegrationOut(Out):
    key: str
    name: str
    category: str
    blurb: str
    methods: list[MethodOut]
    actions: list[ActionOut]
    #: "email" or "github" when this app can start automations.
    trigger: str
    connections: list[ConnectionOut]


class ConnectIn(In):
    method: Literal["token", "password"]
    fields: dict[str, Annotated[str, StringConstraints(max_length=8000)]]


class OAuthAppIn(In):
    client_id: str = Field(min_length=1, max_length=500)
    client_secret: str = Field(min_length=1, max_length=2000)


class OAuthStart(Out):
    url: str


class CallOut(Out):
    """One use of a connected app or MCP server."""

    id: str
    task_id: str
    name: str
    summary: str
    status: CallStatusName
    risk: RiskName
    created_at: datetime
    finished_at: datetime | None
    result: str


# --- Listing ----------------------------------------------------------------------------------


def _method(method: AuthMethod, ready: bool) -> MethodOut:
    oauth_part = method.oauth
    return MethodOut(
        kind=method.kind,
        label=method.label,
        guide=list(method.guide),
        fields=[FieldOut.model_validate(f) for f in method.fields],
        ready=ready if oauth_part else True,
        console_url=oauth_part.console_url if oauth_part else "",
        scopes=list(oauth_part.scopes) if oauth_part else [],
    )


@router.get("/integrations")
async def list_integrations(user: CurrentUser, services: Svc) -> list[IntegrationOut]:
    async with services.db.read() as session:
        connections: dict[str, list[ConnectionOut]] = {}
        for row in await session.scalars(
            select(Connection).where(Connection.user_id == user.id).order_by(Connection.created_at)
        ):
            connections.setdefault(row.provider, []).append(ConnectionOut.model_validate(row))
        apps = set(await session.scalars(select(OAuthApp.provider)))
    return [
        IntegrationOut(
            key=p.key,
            name=p.name,
            category=p.category,
            blurb=p.blurb,
            methods=[_method(m, p.key in apps) for m in p.auth],
            actions=[
                ActionOut(name=a.name, description=a.description, risk=a.risk)
                for a in p.actions.values()
            ],
            trigger=p.polls,
            connections=connections.get(p.key, []),
        )
        for p in PROVIDERS.values()
    ]


def _provider(key: str) -> Provider:
    if key not in PROVIDERS:
        raise not_found("This integration")
    return PROVIDERS[key]


# --- Connecting -------------------------------------------------------------------------------


async def _verify(
    provider: Provider, connection: Connection, secret: dict[str, Any], user: User
) -> str:
    """Make a real call with the new credentials. Nothing is stored unless it succeeds."""
    config = {**connection.config, "allow_private": user.role == "admin"}
    async with http_client(provider, config, secret) as http:
        return await provider.test(Client(connection, secret, http, config=config))


async def _save(
    services: Services,
    user: User,
    provider: Provider,
    connection: Connection,
    secret: dict[str, Any],
) -> Connection:
    """Store a verified connection, replacing an older one for the same account."""
    async with services.tx() as tx:
        existing = await tx.session.scalar(
            select(Connection).where(
                Connection.user_id == user.id,
                Connection.provider == provider.key,
                Connection.account == connection.account,
            )
        )
        row = existing or connection
        if existing:
            existing.auth_method = connection.auth_method
            existing.config = connection.config
            existing.expires_at = connection.expires_at
        else:
            tx.session.add(connection)
        row.secret = services.vault.encrypt(secret, f"connection:{row.id}")
        row.status, row.last_error, row.last_checked_at = "connected", "", utcnow()
        await tx.session.flush()
        tx.record(
            user.id,
            "integration.connected",
            f"Connected {provider.name} ({row.account})",
            actor="user",
            connection_id=row.id,
        )
        tx.live(user.id, "integration")
    return row


@router.post("/integrations/{key}/connect", status_code=201)
async def connect(key: str, body: ConnectIn, user: CurrentUser, services: Svc) -> ConnectionOut:
    """Connect with a token or password. The credentials are checked before they are saved."""
    provider = _provider(key)
    method = provider.auth_method(body.method)
    if method is None:
        raise ApiError(422, f"{provider.name} does not support this way to connect")
    known = {f.key: f for f in method.fields}
    if unknown := set(body.fields) - set(known):
        raise ApiError(422, f"Unknown field: {', '.join(sorted(unknown))}")
    values: dict[str, str] = {}
    errors: dict[str, str] = {}
    for name, field in known.items():
        value = body.fields.get(name, "").strip() or field.default
        if field.required and not value:
            errors[name] = f"Enter the {field.label.lower()}"
        if any(ord(c) < 32 for c in value):
            errors[name] = "Contains a line break or control character"
        if name.endswith("_port") and not (value.isdigit() and 0 < int(value) < 65536):
            errors[name] = "Enter a port number"
        values[name] = value
    if errors:
        raise ApiError(422, next(iter(errors.values())), errors=errors)
    connection = Connection(
        id=new_id(),
        user_id=user.id,
        provider=key,
        auth_method=body.method,
        secret="",
        account="",
        config={k: v for k, v in values.items() if not known[k].secret},
    )
    secret = {k: v for k, v in values.items() if known[k].secret}
    try:
        connection.account = await _verify(provider, connection, secret, user)
    except IntegrationError as exc:
        raise ApiError(422, f"{provider.name} could not be connected. {exc}") from exc
    return ConnectionOut.model_validate(await _save(services, user, provider, connection, secret))


@router.put("/integrations/{key}/oauth-app")
async def set_oauth_app(key: str, body: OAuthAppIn, admin: AdminUser, services: Svc) -> Ok:
    """Store the client id and secret of the OAuth app registered with the provider."""
    provider = _provider(key)
    if provider.auth_method("oauth2") is None:
        raise ApiError(422, f"{provider.name} does not use OAuth")
    async with services.tx() as tx:
        secret = services.vault.encrypt(body.client_secret.strip(), f"oauth_app:{key}")
        await tx.session.merge(
            OAuthApp(provider=key, client_id=body.client_id.strip(), secret=secret)
        )
        tx.record(
            admin.id, "integration.oauth_app", f"Set up the {provider.name} OAuth app", actor="user"
        )
    return Ok()


@router.delete("/integrations/{key}/oauth-app")
async def delete_oauth_app(key: str, admin: AdminUser, services: Svc) -> Ok:
    provider = _provider(key)
    async with services.tx() as tx:
        await tx.session.execute(delete(OAuthApp).where(OAuthApp.provider == key))
        tx.record(
            admin.id,
            "integration.oauth_app",
            f"Removed the {provider.name} OAuth app",
            actor="user",
        )
    return Ok()


@router.post("/integrations/{key}/oauth/start")
async def start_oauth(key: str, user: CurrentUser, services: Svc) -> OAuthStart:
    try:
        return OAuthStart(url=await oauth.begin(services, _provider(key), user.id))
    except IntegrationError as exc:
        raise ApiError(409, str(exc)) from exc


@router.get("/integrations/oauth/callback", include_in_schema=False)
async def oauth_callback(
    user: CurrentUser,
    services: Svc,
    state: Annotated[str, Query(max_length=200)] = "",
    code: Annotated[str, Query(max_length=4000)] = "",
    error: Annotated[str, Query(max_length=500)] = "",
) -> RedirectResponse:
    """The provider sends the browser back here."""

    def back(**query: str) -> RedirectResponse:
        text = "&".join(f"{k}={quote(v)}" for k, v in query.items())
        return RedirectResponse(
            f"{services.settings.public_url}/integrations?{text}", status_code=303
        )

    try:
        key, verifier = await oauth.take_state(services, state, user.id)
        provider = _provider(key)
        if error or not code:
            raise IntegrationError("The sign-in was cancelled")
        secret, expires_at = await oauth.exchange_code(services, provider, code, verifier)
        connection = Connection(
            id=new_id(),
            user_id=user.id,
            provider=key,
            auth_method="oauth2",
            config={},
            secret="",
            account="",
            expires_at=expires_at,
        )
        connection.account = await _verify(provider, connection, secret, user)
        await _save(services, user, provider, connection, secret)
    except IntegrationError as exc:
        logger.warning("oauth sign-in failed", extra={"error": str(exc)})
        return back(error=str(exc)[:300])
    return back(connected=key)


@router.post("/connections/{connection_id}/test")
async def test_connection(connection_id: str, user: CurrentUser, services: Svc) -> ConnectionOut:
    async with services.db.read() as session:
        row = await owned(session, Connection, connection_id, user, "This account")
    provider = PROVIDERS[row.provider]
    try:
        async with open_connection(services, row) as client:
            await provider.test(client)
    except IntegrationError as exc:
        await set_status(services, row.id, "error", str(exc))
    else:
        await set_status(services, row.id, "connected")
    async with services.db.read() as session:
        return ConnectionOut.model_validate(await session.get(Connection, connection_id))


async def drop_grants(tx: Tx, user: User, source: str, source_id: str) -> None:
    mine = select(Agent.id).where(Agent.user_id == user.id)
    await tx.session.execute(
        delete(ToolGrant).where(
            ToolGrant.agent_id.in_(mine),
            ToolGrant.source == source,
            ToolGrant.source_id == source_id,
        )
    )


@router.delete("/connections/{connection_id}")
async def disconnect(connection_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Delete the stored credentials and take the app away from every teammate."""
    async with services.tx() as tx:
        row = await owned(tx.session, Connection, connection_id, user, "This account")
        name = PROVIDERS[row.provider].name
        await drop_grants(tx, user, "integration", row.id)
        for automation in await tx.session.scalars(
            select(Automation).where(
                Automation.user_id == user.id, Automation.kind.in_(("email", "github"))
            )
        ):
            if automation.config.get("connection_id") == row.id:
                automation.next_run_at = None
                automation.last_error = f"The {name} account was disconnected. Choose another one."
                if automation.kind == "email":
                    automation.enabled = False
        await tx.session.delete(row)
        tx.record(
            user.id,
            "integration.disconnected",
            f"Disconnected {name} ({row.account})",
            actor="user",
        )
        tx.live(user.id, "integration")
    return Ok()


async def recent_calls(
    services: Services, user: User, source: str, source_id: str
) -> list[CallOut]:
    async with services.db.read() as session:
        rows = await session.scalars(
            select(ToolCall)
            .join(Task, Task.id == ToolCall.task_id)
            .where(
                Task.user_id == user.id, ToolCall.source == source, ToolCall.source_id == source_id
            )
            .order_by(ToolCall.created_at.desc())
            .limit(50)
        )
        calls = [CallOut.model_validate(row) for row in rows]
    for call in calls:
        call.result = call.result[:4000]
    return calls


@router.get("/connections/{connection_id}/calls")
async def connection_calls(connection_id: str, user: CurrentUser, services: Svc) -> list[CallOut]:
    """What teammates did with this account."""
    async with services.db.read() as session:
        await owned(session, Connection, connection_id, user, "This account")
    return await recent_calls(services, user, "integration", connection_id)


# --- Custom REST tools ------------------------------------------------------------------------


class Parameter(In):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    type: Literal["string", "integer", "number", "boolean"] = "string"
    description: str = Field(default="", max_length=300)
    required: bool = True


HEADER = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,100}$")


class RestToolIn(In):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,39}$")
    description: str = Field(min_length=5, max_length=1000)
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = Field(max_length=2000)
    parameters: list[Parameter] = Field(default_factory=list, max_length=20)
    #: Header values, for example an API key. ``null`` keeps the stored value.
    headers: dict[str, str | None] = Field(default_factory=dict, max_length=20)
    risk: RiskName = "send"


class RestToolOut(Out):
    id: str
    name: str
    description: str
    method: str
    url: str
    parameters: list[Parameter]
    header_names: list[str]
    risk: RiskName
    created_at: datetime


class RestTestIn(In):
    arguments: dict[str, Any] = Field(default_factory=dict)


class RestTestOut(Out):
    ok: bool
    output: str


def check_headers(headers: dict[str, str | None]) -> None:
    for name, value in headers.items():
        if not HEADER.match(name) or (value is not None and any(ord(c) < 32 for c in value)):
            raise ApiError(
                422, f"The header {name[:60]} is not valid", errors={"headers": "Not valid"}
            )


def _apply(services: Services, row: RestTool, body: RestToolIn) -> None:
    parameters = [p.model_dump() for p in body.parameters]
    try:
        check_definition(body.method, body.url, parameters)
    except ValueError as exc:
        raise ApiError(422, str(exc)) from exc
    if body.risk in ("internal", "workspace"):
        raise ApiError(422, "Choose read, write, send or destructive")
    check_headers(body.headers)
    stored: dict[str, str] = (
        services.vault.decrypt(row.secret, f"rest_tool:{row.id}") if row.secret else {}
    )
    headers = {k: stored.get(k, "") if v is None else v for k, v in body.headers.items()}
    row.name, row.description, row.method = body.name, body.description, body.method
    row.url, row.parameters, row.risk = body.url, parameters, body.risk
    row.header_names = sorted(headers)
    row.secret = services.vault.encrypt(headers, f"rest_tool:{row.id}") if headers else None


async def _check_name(tx: Tx, user: User, name: str, own_id: str = "") -> None:
    if await tx.session.scalar(
        select(RestTool.id).where(
            RestTool.user_id == user.id, RestTool.name == name, RestTool.id != own_id
        )
    ):
        raise ApiError(409, "You already have a tool with this name", errors={"name": "Taken"})


@router.get("/rest-tools")
async def list_rest_tools(user: CurrentUser, services: Svc) -> list[RestToolOut]:
    async with services.db.read() as session:
        rows = await session.scalars(
            select(RestTool).where(RestTool.user_id == user.id).order_by(RestTool.name)
        )
        return [RestToolOut.model_validate(row, from_attributes=True) for row in rows]


@router.post("/rest-tools", status_code=201)
async def create_rest_tool(body: RestToolIn, user: CurrentUser, services: Svc) -> RestToolOut:
    async with services.tx() as tx:
        await _check_name(tx, user, body.name)
        row = RestTool(id=new_id(), user_id=user.id)
        _apply(services, row, body)
        tx.session.add(row)
        await tx.session.flush()
        tx.record(user.id, "integration.rest_tool", f"Added the API tool {row.name}", actor="user")
    return RestToolOut.model_validate(row)


@router.put("/rest-tools/{tool_id}")
async def update_rest_tool(
    tool_id: str, body: RestToolIn, user: CurrentUser, services: Svc
) -> RestToolOut:
    async with services.tx() as tx:
        row = await owned(tx.session, RestTool, tool_id, user, "This tool")
        await _check_name(tx, user, body.name, row.id)
        old = row.name
        _apply(services, row, body)
        if old != row.name:  # permissions follow the tool to its new name
            await tx.session.execute(
                update(ToolGrant)
                .where(ToolGrant.source == "rest", ToolGrant.source_id == row.id)
                .values(tool=row.name)
            )
        tx.record(
            user.id, "integration.rest_tool", f"Changed the API tool {row.name}", actor="user"
        )
    return RestToolOut.model_validate(row)


@router.delete("/rest-tools/{tool_id}")
async def delete_rest_tool(tool_id: str, user: CurrentUser, services: Svc) -> Ok:
    async with services.tx() as tx:
        row = await owned(tx.session, RestTool, tool_id, user, "This tool")
        await drop_grants(tx, user, "rest", row.id)
        await tx.session.delete(row)
        tx.record(
            user.id, "integration.rest_tool", f"Deleted the API tool {row.name}", actor="user"
        )
    return Ok()


@router.post("/rest-tools/{tool_id}/test")
async def test_rest_tool(
    tool_id: str, body: RestTestIn, user: CurrentUser, services: Svc
) -> RestTestOut:
    """Send the request for real and show the answer."""
    async with services.db.read() as session:
        row = await owned(session, RestTool, tool_id, user, "This tool")
    spec = rest_spec(row)
    context = ToolContext(services, user, Agent(user_id=user.id), Task(user_id=user.id))
    try:
        result = await spec.handler(context, spec.validate(body.arguments))
    except ToolError as exc:
        return RestTestOut(ok=False, output=str(exc))
    output = result if isinstance(result, ToolOutput) else ToolOutput(result)
    return RestTestOut(ok=not output.is_error, output=output.text[:20_000])
