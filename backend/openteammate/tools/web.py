"""Reading public web pages and searching."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

import httpx
from pydantic import Field

from ..models import Risk
from ..security.net import BlockedAddressError, guarded_client, read_limited
from .base import ToolArgs, ToolContext, ToolError, ToolOutput, clip, tool

MAX_PAGE = 3_000_000
_SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "nav", "footer", "form"}
_BLOCK = {
    "p",
    "div",
    "section",
    "article",
    "li",
    "tr",
    "br",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "pre",
    "table",
}


class _Text(HTMLParser):
    """Reduces a page to readable text, dropping scripts, styles and navigation."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCK:
            self.parts.append(
                "\n# " if tag in ("h1", "h2", "h3") else "\n- " if tag == "li" else "\n"
            )

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(source: str) -> tuple[str, str]:
    parser = _Text()
    parser.feed(source)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts))
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n(?:- |# )?(?=\n)", "\n", text)
    return " ".join(parser.title.split()), re.sub(r"\n{3,}", "\n\n", text).strip()


class WebFetch(ToolArgs):
    url: str = Field(max_length=2000, description="Full http(s) URL of a public page")


@tool(
    "web_fetch",
    "Read a public web page as text.",
    risk=Risk.READ,
    toolset="web",
    untrusted=True,
    describe=lambda a: f"Read {a['url']}",
)
async def web_fetch(ctx: ToolContext, args: WebFetch) -> ToolOutput:
    try:
        async with guarded_client() as client, client.stream("GET", args.url) as response:
            body, truncated = await read_limited(response, MAX_PAGE)
            status = response.status_code
            kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
            encoding = response.encoding or "utf-8"
            final_url = str(response.url)
    except BlockedAddressError as exc:
        raise ToolError(str(exc)) from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ToolError(f"Could not read that page ({type(exc).__name__})") from exc
    if status >= 400:
        raise ToolError(f"The page answered with an error ({status})")
    if kind and not (kind.startswith("text/") or "json" in kind or "xml" in kind):
        raise ToolError(f"That is a {kind} file, not a readable page")
    try:
        text = body.decode(encoding, errors="replace")
    except LookupError:
        text = body.decode("utf-8", errors="replace")
    title = ""
    if "html" in kind or text.lstrip()[:15].lower().startswith(("<!doctype html", "<html")):
        title, text = html_to_text(text)
    note = "\n(the page was longer than the size limit)" if truncated else ""
    return ToolOutput(
        clip(f"{title}\n\n{text}{note}".strip()), {"url": final_url, "title": title[:200]}
    )


class Search(ToolArgs):
    query: str = Field(min_length=2, max_length=300)


@tool(
    "web_search",
    "Search the web. Returns titles, addresses and snippets; use web_fetch to read a result.",
    risk=Risk.READ,
    toolset="web",
    untrusted=True,
    describe=lambda a: f"Search the web for {a['query']}",
)
async def web_search(ctx: ToolContext, args: Search) -> ToolOutput:
    base = ctx.services.settings.searxng_url
    if not base:
        raise ToolError("Web search is not set up (OPENTEAMMATE_SEARXNG_URL)")
    try:
        # The address comes from the operator, so a private one is expected here.
        async with httpx.AsyncClient(timeout=20, trust_env=False) as client:
            response = await client.get(
                f"{base}/search", params={"q": args.query, "format": "json"}
            )
            response.raise_for_status()
            results = response.json().get("results", [])[:8]
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolError(f"The search service failed ({type(exc).__name__})") from exc
    if not results:
        return ToolOutput("No results.")
    lines = [
        f"{i}. {r.get('title', '')}\n   {r.get('url', '')}\n   {' '.join(str(r.get('content', '')).split())[:400]}"
        for i, r in enumerate(results, 1)
    ]
    return ToolOutput("\n".join(lines), {"count": len(results)})


@tool(
    "wikipedia_search",
    "Look up background facts on Wikipedia. Returns the introductions of matching articles.",
    risk=Risk.READ,
    toolset="web",
    untrusted=True,
    describe=lambda a: f"Look up {a['query']} on Wikipedia",
)
async def wikipedia_search(ctx: ToolContext, args: Search) -> ToolOutput:
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": args.query,
        "gsrlimit": "4",
        "prop": "extracts|info",
        "exintro": "1",
        "explaintext": "1",
        "inprop": "url",
    }
    try:
        async with guarded_client() as client:
            response = await client.get("https://en.wikipedia.org/w/api.php", params=params)
            response.raise_for_status()
            pages = (response.json().get("query") or {}).get("pages", {})
    except (httpx.HTTPError, BlockedAddressError, ValueError) as exc:
        raise ToolError(f"Wikipedia did not answer ({type(exc).__name__})") from exc
    ordered = sorted(pages.values(), key=lambda p: p.get("index", 0))
    if not ordered:
        return ToolOutput("No articles found.")
    text = "\n\n".join(
        f"{p['title']} ({p.get('fullurl', '')})\n{html.unescape(p.get('extract', ''))[:2500]}"
        for p in ordered
    )
    return ToolOutput(clip(text), {"count": len(ordered)})
