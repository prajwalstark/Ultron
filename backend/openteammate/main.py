"""The web application: API, live updates and the built user interface."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .api import (
    agents,
    auth,
    automations,
    conversations,
    integrations,
    mcp,
    projects,
    providers,
    system,
    tasks,
)
from .api.deps import ApiError, CurrentUser
from .config import Settings, get_settings
from .instance import InstanceLock
from .logs import request_id_var
from .models import User
from .runtime.worker import Worker
from .security.ratelimit import RateLimiter
from .security.vault import VaultError
from .services import Services

logger = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
#: Styles may be inline because the dialog and menu library sets positions that way. Scripts may not.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'; manifest-src 'self'; worker-src 'self'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
MAX_JSON = 3_000_000


class Gate:
    """Outermost middleware: request ids, size and rate limits, security headers, access log."""

    def __init__(self, app: ASGIApp, settings: Settings, limiter: RateLimiter) -> None:
        self.app = app
        self.settings = settings
        self.limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        path = scope["path"]
        request_id = secrets.token_hex(8)
        token = request_id_var.set(request_id)
        started = time.monotonic()
        status = 500
        begun = False
        limit = MAX_JSON
        if path == "/api/attachments":
            limit = self.settings.max_upload_mb * 1_000_000 + 100_000
        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(413, "The request is too large")
            return message

        async def respond(message: Message) -> None:
            nonlocal status, begun
            if message["type"] == "http.response.start":
                begun = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                headers["X-Request-ID"] = request_id
                if self.settings.cookie_secure:
                    headers.setdefault("Strict-Transport-Security", "max-age=31536000")
                if path.startswith("/api/"):
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            ip = request.client.host if request.client else "unknown"
            length = request.headers.get("content-length", "")
            if path.startswith("/api/") and (wait := self.limiter.check(f"all:{ip}", 1800, 60)):
                reply = problem(429, f"Too many requests. Try again in {int(wait) + 1} seconds.")
                await reply(scope, receive, respond)
            elif length.isdigit() and int(length) > limit:
                await problem(413, "The request is too large")(scope, receive, respond)
            else:
                await self.app(scope, counted, respond)
        except Exception:
            logger.exception("request failed", extra={"method": request.method, "path": path})
            if not begun:
                await problem(500, f"Something went wrong on the server. Reference: {request_id}")(
                    scope, receive, respond
                )
        finally:
            if path.startswith("/api/") and path not in ("/api/health", "/api/ready"):
                logger.info(
                    "request",
                    extra={
                        "method": request.method,
                        "path": path,
                        "status": status,
                        "duration_ms": round((time.monotonic() - started) * 1000),
                    },
                )
            request_id_var.reset(token)


def problem(status: int, detail: str, errors: dict[str, str] | None = None) -> JSONResponse:
    """One error shape for the whole API, after RFC 9457."""
    titles = {400: "Bad request", 401: "Not signed in", 403: "Not allowed", 404: "Not found"}
    body: dict[str, Any] = {
        "title": titles.get(status, "Error"),
        "status": status,
        "detail": detail,
    }
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status, media_type="application/problem+json")


def _add_error_handlers(app: FastAPI) -> None:
    async def expected(_: Request, exc: Exception) -> Response:
        assert isinstance(exc, ApiError)  # noqa: S101 - narrows the type for mypy
        return problem(exc.status, exc.detail, exc.errors)

    async def http(_: Request, exc: Exception) -> Response:
        assert isinstance(exc, HTTPException)  # noqa: S101
        return problem(exc.status_code, str(exc.detail))

    async def invalid(_: Request, exc: Exception) -> Response:
        assert isinstance(exc, RequestValidationError)  # noqa: S101
        errors: dict[str, str] = {}
        for item in exc.errors():
            where = [str(p) for p in item["loc"] if p not in ("body", "query", "path")]
            message = str(item["msg"]).removeprefix("Value error, ")
            errors[".".join(where) or "body"] = message[:300]
        first, message = next(iter(errors.items()))
        return problem(422, f"{first.replace('_', ' ').capitalize()}: {message}", errors)

    async def locked(_: Request, exc: Exception) -> Response:
        return problem(409, str(exc))

    async def duplicate(_: Request, exc: Exception) -> Response:
        """Two requests passed the same check for a free name before either was saved."""
        cause = getattr(exc, "orig", None)
        if getattr(cause, "sqlstate", "") != "23505" and "UNIQUE constraint" not in str(cause):
            raise exc
        return problem(409, "This was saved twice at the same moment. Load the page and try again")

    app.add_exception_handler(ApiError, expected)
    app.add_exception_handler(HTTPException, http)
    app.add_exception_handler(RequestValidationError, invalid)
    app.add_exception_handler(VaultError, locked)
    app.add_exception_handler(IntegrityError, duplicate)


def _add_frontend(app: FastAPI, root: Path) -> None:
    root = root.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise ApiError(404, "There is nothing at this address")
        if not index.exists():
            return Response(
                "The user interface is not built. Run `npm ci && npm run build` in frontend/.",
                status_code=503,
                media_type="text/plain",
            )
        file = (root / path).resolve()
        if path and file.is_relative_to(root) and file.is_file():
            # Files in assets/ have their content hash in the name and never change.
            fresh = (
                "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            )
            return FileResponse(file, headers={"Cache-Control": fresh})
        if path.startswith("assets/"):
            raise ApiError(404, "There is no such file")
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    limiter = RateLimiter()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        lock = InstanceLock(settings.data_dir)
        lock.share()
        services = await Services.create(settings)
        app.state.services = services
        worker = None
        if settings.worker_enabled:
            worker = Worker(services)
            await worker.start()
        app.state.worker = worker
        await _announce(app, services)
        try:
            yield
        finally:
            for job in list(app.state.jobs):
                job.cancel()
            await asyncio.gather(*app.state.jobs, return_exceptions=True)
            if worker:
                await worker.stop()
            await services.close()
            lock.release()

    app = FastAPI(
        title="OpenTeammate API",
        version=__version__,
        description="Everything the web interface does goes through this API.",
        lifespan=lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
    )
    app.state.limiter = limiter
    app.state.setup_code = secrets.token_hex(4)
    app.state.pulls = {}
    app.state.jobs = set()
    _add_error_handlers(app)
    for module in (
        auth,
        agents,
        conversations,
        tasks,
        automations,
        integrations,
        mcp,
        providers,
        projects,
        system,
    ):
        app.include_router(module.router)

    @app.get("/api/openapi.json", include_in_schema=False)
    async def schema(_: CurrentUser) -> dict[str, Any]:
        return app.openapi()

    _add_frontend(app, settings.static_dir or STATIC)
    app.add_middleware(Gate, settings=settings, limiter=limiter)
    return app


async def _announce(app: FastAPI, services: Services) -> None:
    async with services.db.read() as session:
        users = await session.scalar(select(func.count()).select_from(User))
    extra: dict[str, Any] = {"url": services.settings.public_url}
    message = "OpenTeammate is ready"
    if not users:
        message = "OpenTeammate is ready. Open the address to create your account"
        if not auth.local_only(services):
            message += f". Setup code: {app.state.setup_code}"
    logger.info(message, extra=extra)
