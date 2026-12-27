"""First-run setup, signing in, sessions, API tokens and user accounts."""

from __future__ import annotations

import asyncio
import hmac
import logging
from datetime import datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zoneinfo import available_timezones

from fastapi import APIRouter, Request, Response
from pydantic import AfterValidator, Field, StringConstraints
from sqlalchemy import delete, func, select

from .. import __version__
from ..models import AuthSession, ModelProvider, User, new_id, utcnow
from ..security.auth import hash_password, hash_token, new_token, verify_password
from ..services import Services
from .deps import (
    COOKIE,
    SESSION_DAYS,
    AdminUser,
    ApiError,
    CurrentActor,
    CurrentUser,
    Svc,
    authenticate,
    check_origin,
    not_found,
)
from .schemas import In, Name, Ok, Out

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["Account"])


def _zone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError("is not a known time zone")
    return value


Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.?[^@\s]*$"
    ),
]
Password = Annotated[str, StringConstraints(min_length=10, max_length=200)]
Timezone = Annotated[str, AfterValidator(_zone)]


class UserOut(Out):
    id: str
    email: str
    name: str
    role: str
    timezone: str
    is_active: bool
    created_at: datetime


class AuthState(Out):
    setup_required: bool
    #: The server is reachable by others, so first-run setup needs the code from the server log.
    setup_code_required: bool
    user: UserOut | None
    version: str


class SetupIn(In):
    name: Name
    email: Email
    password: Password
    timezone: Timezone = "UTC"
    setup_code: str = Field(default="", max_length=100)


class LoginIn(In):
    email: Email
    password: str = Field(max_length=200)


class ProfileIn(In):
    name: Name | None = None
    timezone: Timezone | None = None


class PasswordIn(In):
    current_password: str = Field(max_length=200)
    new_password: Password


class SessionOut(Out):
    id: str
    kind: str
    label: str
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    current: bool = False


class TokenIn(In):
    label: Name
    days: int = Field(default=90, ge=1, le=365)


class TokenOut(Out):
    id: str
    token: str


class UserIn(In):
    name: Name
    email: Email
    password: Password
    role: Literal["admin", "member"] = "member"


class UserPatch(In):
    role: Literal["admin", "member"] | None = None
    is_active: bool | None = None
    password: Password | None = None


def local_only(services: Services) -> bool:
    return urlsplit(services.settings.public_url).hostname in ("localhost", "127.0.0.1", "::1")


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


async def _start_session(
    services: Services, request: Request, response: Response, user: User
) -> None:
    token = new_token()
    async with services.db.write() as session:
        session.add(
            AuthSession(
                token_hash=hash_token(token),
                user_id=user.id,
                label=request.headers.get("user-agent", "")[:200],
                expires_at=utcnow() + timedelta(days=SESSION_DAYS),
            )
        )
    # Lax, not Strict: the browser must send the cookie when an OAuth provider redirects back.
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=services.settings.cookie_secure,
        path="/",
    )


@router.get("/state")
async def state(request: Request, services: Svc) -> AuthState:
    """What the sign-in page needs to know. Works without signing in."""
    actor = await authenticate(request, services)
    async with services.db.read() as session:
        users = await session.scalar(select(func.count()).select_from(User))
    return AuthState(
        setup_required=users == 0,
        setup_code_required=users == 0 and not local_only(services),
        user=UserOut.model_validate(actor.user) if actor else None,
        version=__version__,
    )


@router.post("/setup", status_code=201)
async def setup(body: SetupIn, request: Request, response: Response, services: Svc) -> UserOut:
    """Create the first account. Possible exactly once."""
    check_origin(request, services)
    if wait := request.app.state.limiter.check(f"setup:{client_ip(request)}", 10, 300):
        raise ApiError(429, f"Too many attempts. Try again in {int(wait)} seconds.")
    if not local_only(services):
        code = request.app.state.setup_code
        if not hmac.compare_digest(body.setup_code.strip().encode(), code.encode()):
            raise ApiError(
                403,
                "Enter the setup code from the server log",
                errors={"setup_code": "Not correct"},
            )
    hashed = await asyncio.to_thread(hash_password, body.password)
    async with services.tx() as tx:
        if await tx.session.scalar(select(func.count()).select_from(User)):
            raise ApiError(409, "OpenTeammate is already set up. Sign in instead.")
        user = User(
            email=body.email,
            name=body.name,
            password_hash=hashed,
            role="admin",
            timezone=body.timezone,
        )
        tx.session.add(user)
        await tx.session.flush()
        tx.record(user.id, "account.created", "Set up OpenTeammate", actor="user")
    await _add_local_ollama(services, user)
    await _start_session(services, request, response, user)
    return UserOut.model_validate(user)


async def _add_local_ollama(services: Services, user: User) -> None:
    """Connect Ollama straight away when it is running, so a new install works without settings."""
    provider = ModelProvider(
        id=new_id(),
        user_id=user.id,
        name="Ollama",
        kind="ollama",
        base_url=services.settings.ollama_url,
        is_default=True,
        shared=True,
        allow_private=True,
        max_concurrency=2,
    )
    client = services.llm.build(provider)
    try:
        models = await asyncio.wait_for(client.list_models(), timeout=5)
    except Exception:
        logger.info("no Ollama found during setup", extra={"url": services.settings.ollama_url})
        return
    finally:
        await client.aclose()
    provider.default_model = next(
        (m.name for m in models if m.tools), models[0].name if models else ""
    )
    async with services.db.write() as session:
        session.add(provider)


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, services: Svc) -> UserOut:
    check_origin(request, services)
    limiter = request.app.state.limiter
    ip = client_ip(request)
    # Per address and account, so nobody can lock another person out from elsewhere.
    keys = [(f"login:{ip}:{body.email}", 8), (f"login:{ip}", 40)]
    for key, limit in keys:
        if wait := limiter.check(key, limit, 300):
            raise ApiError(429, f"Too many attempts. Try again in {int(wait) + 1} seconds.")
    async with services.db.read() as session:
        user = await session.scalar(select(User).where(User.email == body.email))
    valid = await asyncio.to_thread(
        verify_password, body.password, user.password_hash if user else None
    )
    if user is None or not valid or not user.is_active:
        logger.warning("sign-in refused", extra={"ip": ip, "known": user is not None})
        raise ApiError(401, "The email address or password is not correct")
    limiter.reset(keys[0][0])
    await _start_session(services, request, response, user)
    async with services.tx() as tx:
        tx.record(user.id, "account.login", "Signed in", actor="user", ip=ip)
    return UserOut.model_validate(user)


@router.post("/logout")
async def logout(actor: CurrentActor, response: Response, services: Svc) -> Ok:
    async with services.db.write() as session:
        await session.execute(delete(AuthSession).where(AuthSession.id == actor.session_id))
    response.delete_cookie(COOKIE, path="/")
    return Ok()


@router.patch("/me")
async def update_profile(body: ProfileIn, user: CurrentUser, services: Svc) -> UserOut:
    async with services.db.write() as session:
        row = await session.get_one(User, user.id)
        if body.name is not None:
            row.name = body.name
        if body.timezone is not None:
            row.timezone = body.timezone
    return UserOut.model_validate(row)


@router.post("/password")
async def change_password(
    body: PasswordIn, actor: CurrentActor, request: Request, services: Svc
) -> Ok:
    """Change the password and sign out everywhere else."""
    if wait := request.app.state.limiter.check(f"password:{actor.user.id}", 8, 300):
        raise ApiError(429, f"Too many attempts. Try again in {int(wait) + 1} seconds.")
    if not await asyncio.to_thread(
        verify_password, body.current_password, actor.user.password_hash
    ):
        raise ApiError(
            400, "The current password is not correct", errors={"current_password": "Not correct"}
        )
    hashed = await asyncio.to_thread(hash_password, body.new_password)
    async with services.tx() as tx:
        row = await tx.session.get_one(User, actor.user.id)
        row.password_hash = hashed
        await tx.session.execute(
            delete(AuthSession).where(
                AuthSession.user_id == row.id,
                AuthSession.kind == "browser",
                AuthSession.id != actor.session_id,
            )
        )
        tx.record(row.id, "account.password", "Changed the password", actor="user")
    return Ok()


@router.get("/sessions")
async def list_sessions(actor: CurrentActor, services: Svc) -> list[SessionOut]:
    async with services.db.read() as session:
        rows = await session.scalars(
            select(AuthSession)
            .where(AuthSession.user_id == actor.user.id, AuthSession.expires_at > utcnow())
            .order_by(AuthSession.last_seen_at.desc())
        )
        found = [SessionOut.model_validate(row) for row in rows]
    for item in found:
        item.current = item.id == actor.session_id
    return found


@router.delete("/sessions/{session_id}")
async def end_session(session_id: str, user: CurrentUser, services: Svc) -> Ok:
    """Sign out another browser, or revoke an API token."""
    async with services.tx() as tx:
        row = await tx.session.get(AuthSession, session_id)
        if row is None or row.user_id != user.id:
            raise not_found("This session")
        await tx.session.delete(row)
        tx.record(
            user.id, "account.session_ended", f"Ended a session: {row.label[:100]}", actor="user"
        )
    return Ok()


@router.post("/tokens", status_code=201)
async def create_token(body: TokenIn, user: CurrentUser, services: Svc) -> TokenOut:
    """Create a personal API token. It is shown only once."""
    token = new_token("otp")
    async with services.tx() as tx:
        row = AuthSession(
            token_hash=hash_token(token),
            user_id=user.id,
            kind="api",
            label=body.label,
            expires_at=utcnow() + timedelta(days=body.days),
        )
        tx.session.add(row)
        await tx.session.flush()
        tx.record(
            user.id, "account.token_created", f"Created the API token {body.label}", actor="user"
        )
    return TokenOut(id=row.id, token=token)


# --- People on this server --------------------------------------------------------------------


@router.get("/users")
async def list_users(_: AdminUser, services: Svc) -> list[UserOut]:
    async with services.db.read() as session:
        rows = await session.scalars(select(User).order_by(User.created_at))
        return [UserOut.model_validate(row) for row in rows]


@router.post("/users", status_code=201)
async def create_user(body: UserIn, admin: AdminUser, services: Svc) -> UserOut:
    hashed = await asyncio.to_thread(hash_password, body.password)
    async with services.tx() as tx:
        if await tx.session.scalar(select(User.id).where(User.email == body.email)):
            raise ApiError(
                409, "Someone already uses this email address", errors={"email": "Taken"}
            )
        user = User(
            email=body.email,
            name=body.name,
            password_hash=hashed,
            role=body.role,
            timezone=admin.timezone,
        )
        tx.session.add(user)
        await tx.session.flush()
        tx.record(admin.id, "account.user_added", f"Added {body.name} as {body.role}", actor="user")
    return UserOut.model_validate(user)


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: UserPatch, admin: AdminUser, services: Svc) -> UserOut:
    if user_id == admin.id and (body.role == "member" or body.is_active is False):
        raise ApiError(409, "You cannot remove your own administrator access")
    hashed = await asyncio.to_thread(hash_password, body.password) if body.password else None
    async with services.tx() as tx:
        row = await tx.session.get(User, user_id)
        if row is None:
            raise not_found("This person")
        if body.role:
            row.role = body.role
            if body.role == "member":
                # Rights that only an administrator can hand out do not outlive the role.
                for provider in await tx.session.scalars(
                    select(ModelProvider).where(ModelProvider.user_id == row.id)
                ):
                    provider.allow_private = provider.shared = False
        if body.is_active is not None:
            row.is_active = body.is_active
        if hashed:
            row.password_hash = hashed
        if hashed or body.is_active is False:
            await tx.session.execute(delete(AuthSession).where(AuthSession.user_id == row.id))
        tx.record(
            admin.id, "account.user_changed", f"Changed the account of {row.name}", actor="user"
        )
    return UserOut.model_validate(row)
