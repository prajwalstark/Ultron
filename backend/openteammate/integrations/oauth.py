"""OAuth 2.0 authorization code flow with PKCE and single-use, expiring state."""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import delete

from ..models import OAuthApp, OAuthState, utcnow
from ..security.auth import hash_token
from ..security.net import USER_AGENT
from .base import IntegrationError, OAuth2, Provider

if TYPE_CHECKING:
    from ..services import Services


def redirect_uri(services: Services) -> str:
    return f"{services.settings.public_url}/api/integrations/oauth/callback"


def _oauth(provider: Provider) -> OAuth2:
    method = provider.auth_method("oauth2")
    if method is None or method.oauth is None:
        raise IntegrationError(f"{provider.name} does not support signing in; use a token")
    return method.oauth


async def _app(services: Services, provider: Provider) -> tuple[str, str]:
    async with services.db.read() as session:
        app = await session.get(OAuthApp, provider.key)
    if app is None:
        raise IntegrationError(f"Set up the {provider.name} OAuth app first")
    return app.client_id, str(services.vault.decrypt(app.secret, f"oauth_app:{provider.key}"))


async def begin(services: Services, provider: Provider, user_id: str) -> str:
    """Return the address to send the user to."""
    oauth = _oauth(provider)
    client_id, _ = await _app(services, provider)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    async with services.db.write() as session:
        session.add(
            OAuthState(
                state_hash=hash_token(state),
                user_id=user_id,
                provider=provider.key,
                secret=services.vault.encrypt(verifier, f"oauth_state:{hash_token(state)}"),
                expires_at=utcnow() + timedelta(minutes=10),
            )
        )
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri(services),
        "response_type": "code",
        "state": state,
        **oauth.params,
    }
    if oauth.scopes:
        params["scope"] = oauth.scope_separator.join(oauth.scopes)
    if oauth.pkce:
        digest = hashlib.sha256(verifier.encode()).digest()
        params["code_challenge"] = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        params["code_challenge_method"] = "S256"
    return f"{oauth.authorize_url}?{urlencode(params)}"


async def take_state(services: Services, state: str, user_id: str) -> tuple[str, str]:
    """Consume a state value. It must belong to the signed-in user, so an attacker cannot make
    someone connect the attacker's account (login CSRF)."""
    digest = hash_token(state)
    async with services.db.write() as session:
        row = await session.get(OAuthState, digest)
        if row is not None:
            await session.execute(delete(OAuthState).where(OAuthState.state_hash == digest))
    if row is None or row.expires_at < utcnow() or row.user_id != user_id:
        raise IntegrationError("This sign-in link has expired. Start again.")
    return row.provider, str(services.vault.decrypt(row.secret, f"oauth_state:{digest}"))


async def exchange_code(
    services: Services, provider: Provider, code: str, verifier: str
) -> tuple[dict[str, Any], datetime | None]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(services),
    }
    if _oauth(provider).pkce:
        data["code_verifier"] = verifier
    return await _token_request(services, provider, data)


async def refresh_tokens(
    services: Services, provider: Provider, secret: dict[str, Any]
) -> tuple[dict[str, Any], datetime | None]:
    data = {"grant_type": "refresh_token", "refresh_token": secret["refresh_token"]}
    fresh, expires_at = await _token_request(services, provider, data)
    return {**secret, **fresh}, expires_at


async def _token_request(
    services: Services, provider: Provider, data: dict[str, Any]
) -> tuple[dict[str, Any], datetime | None]:
    oauth = _oauth(provider)
    client_id, client_secret = await _app(services, provider)
    kwargs: dict[str, Any] = {"headers": {"Accept": "application/json", "User-Agent": USER_AGENT}}
    if oauth.client_auth == "basic":
        kwargs["auth"] = (client_id, client_secret)
    else:
        data = {**data, "client_id": client_id, "client_secret": client_secret}
    kwargs["json" if oauth.body == "json" else "data"] = data
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            response = await http.post(oauth.token_url, **kwargs)
            answer = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise IntegrationError(f"{provider.name} did not answer the sign-in request") from exc
    token = answer.get("access_token") if isinstance(answer, dict) else None
    if response.is_error or not token:
        error = str(answer.get("error_description") or answer.get("error") or response.status_code)[
            :300
        ]
        refused = answer.get("error") in ("invalid_grant", "bad_refresh_token")
        raise IntegrationError(f"{provider.name} refused the sign-in: {error}", auth=refused)
    result = {"access_token": token}
    if answer.get("refresh_token"):
        result["refresh_token"] = answer["refresh_token"]
    seconds = answer.get("expires_in")
    return result, utcnow() + timedelta(seconds=int(seconds)) if seconds else None
