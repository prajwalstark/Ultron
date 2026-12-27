"""Outbound HTTP that agents can influence.

Agents choose URLs, and a web page can talk an agent into choosing one. Without a guard that is a
way to reach the cloud metadata service, the database or a router. ``guarded_client`` resolves the
host itself, refuses private addresses, and connects to the address it checked, so a second DNS
answer cannot redirect the request (DNS rebinding). Redirects go through the same check.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from typing import Any

import httpx

USER_AGENT = "OpenTeammate/0.1 (self-hosted)"


class BlockedAddressError(httpx.ConnectError):
    """The URL points somewhere agents may not go."""


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour:
            ip = ip.sixtofour
        elif ip in ipaddress.ip_network("64:ff9b::/96"):
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


async def resolve_public(host: str, port: int) -> str:
    """Return one address for ``host``; raise if any of its addresses is private."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise BlockedAddressError(f"Could not resolve {host}") from exc
    addresses = [str(info[4][0]) for info in infos]
    for address in addresses:
        if not is_public(address):
            raise BlockedAddressError(
                f"{host} resolves to a private or reserved address, which agents may not reach"
            )
    return addresses[0]


def _has_proxy(scheme: str) -> bool:
    names = (f"{scheme}_proxy", f"{scheme.upper()}_PROXY", "all_proxy", "ALL_PROXY")
    return any(os.environ.get(name) for name in names)


async def checked_address(scheme: str, host: str, port: int) -> str | None:
    """The public address to connect to for ``host``, or None when an egress proxy connects for us.

    Raises ``BlockedAddressError`` for anything private.
    """
    if scheme not in ("http", "https"):
        raise BlockedAddressError(f"Only http and https URLs are allowed, not {scheme}")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None and not is_public(host):
        raise BlockedAddressError("Private and reserved addresses are not allowed")
    if _has_proxy(scheme):
        # An egress proxy does its own DNS, so pinning is impossible; it is also the boundary.
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise BlockedAddressError(f"{host} is a private name")
        return None
    return host if literal is not None else await resolve_public(host, port)


class GuardedTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self._direct = httpx.AsyncHTTPTransport(retries=1)
        self._clients: dict[str, httpx.AsyncClient] = {}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        port = url.port or (443 if url.scheme == "https" else 80)
        address = await checked_address(url.scheme, url.host, port)
        if address is None:
            client = self._clients.setdefault("proxy", httpx.AsyncClient(follow_redirects=False))
            return await client.send(request, stream=True)
        pinned = httpx.Request(
            request.method,
            url.copy_with(host=address),
            headers=request.headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": url.host},
        )
        return await self._direct.handle_async_request(pinned)

    async def aclose(self) -> None:
        await self._direct.aclose()
        for client in self._clients.values():
            await client.aclose()


def guarded_client(**kwargs: Any) -> httpx.AsyncClient:
    """An HTTP client that can only reach public addresses."""
    kwargs.setdefault("timeout", httpx.Timeout(30, connect=10))
    # Pass follow_redirects=False when sending credentials in custom headers: httpx strips only
    # Authorization when a redirect leaves the original host.
    kwargs.setdefault("follow_redirects", True)
    headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
    return httpx.AsyncClient(
        transport=GuardedTransport(), headers=headers, max_redirects=5, **kwargs
    )


async def read_limited(response: httpx.Response, limit: int) -> tuple[bytes, bool]:
    """Read at most ``limit`` bytes of a streamed response. Returns (body, truncated)."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        chunks.append(chunk)
        size += len(chunk)
        if size >= limit:
            return b"".join(chunks)[:limit], True
    return b"".join(chunks), False
