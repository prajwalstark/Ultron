"""Inbound webhooks: checking who sent them, and turning them into trigger events."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from typing import Any, TypedDict

from ..integrations.github import ci_event, issue_event, pull_event, push_event, review_event
from ..models import Automation
from ..text import clean_json

MAX_BODY = 1_000_000
#: Senders without a delivery id get this much protection against accidental repeats.
REPEAT_WINDOW = 300


class HookEvent(TypedDict):
    key: str
    summary: str
    payload: Any


class HookError(ValueError):
    """The body cannot be used; the message goes back to the sender."""


def authentic(headers: Mapping[str, str], body: bytes, secret: str) -> bool:
    """Accept a shared token or an HMAC-SHA256 signature of the body."""
    expected = secret.encode()
    signature = headers.get("x-hub-signature-256") or headers.get("x-openteammate-signature")
    if signature:
        digest = hmac.new(expected, body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(
            signature.removeprefix("sha256=").lower().encode(), digest.encode()
        )
    scheme, _, bearer = headers.get("authorization", "").partition(" ")
    token = (
        headers.get("x-openteammate-token")
        or headers.get("x-gitlab-token")
        or (bearer if scheme.lower() == "bearer" else "")
    )
    return hmac.compare_digest(token.encode(), expected)


def parse(automation: Automation, headers: Mapping[str, str], body: bytes) -> HookEvent | None:
    """The event to act on, or None when this delivery is not one the automation listens for."""
    try:
        payload: Any = clean_json(json.loads(body)) if body.strip() else {}
    except (ValueError, RecursionError) as exc:
        if "json" in headers.get("content-type", ""):
            raise HookError("The body is not valid JSON") from exc
        payload = body.decode("utf-8", "replace")
    if automation.kind == "github":
        if not isinstance(payload, dict):
            raise HookError("GitHub webhooks must use the content type application/json")
        try:
            return _github(automation.config, headers.get("x-github-event", ""), payload)
        except (KeyError, TypeError, IndexError, AttributeError) as exc:
            raise HookError("This does not look like a GitHub event") from exc
    delivery = next(
        (
            headers[name]
            for name in (
                "idempotency-key",
                "x-github-delivery",
                "x-gitlab-event-uuid",
                "webhook-id",
            )
            if headers.get(name)
        ),
        "",
    )
    if not delivery:
        bucket = int(time.time() // REPEAT_WINDOW)
        delivery = f"{hashlib.sha256(body).hexdigest()[:40]}:{bucket}"
    return HookEvent(
        key=f"hook:{delivery}"[:300], summary=_describe(headers, payload), payload=payload
    )


def _describe(headers: Mapping[str, str], payload: Any) -> str:
    kind = headers.get("x-github-event") or headers.get("x-gitlab-event") or ""
    if not kind and isinstance(payload, dict):
        found = next(
            (payload[k] for k in ("event", "type", "action", "title") if payload.get(k)), ""
        )
        kind = found if isinstance(found, str) else ""
    return f"Webhook received: {kind[:200]}" if kind else "Webhook received"


def _github(config: dict[str, Any], event: str, body: dict[str, Any]) -> HookEvent | None:
    """Map a delivery to the same event the poller would report, so both share one key."""
    repo = str(body.get("repository", {}).get("full_name", ""))
    wanted = str(config.get("repo", ""))
    if not repo or (wanted and wanted.lower() != repo.lower()):
        return None
    kind, action = config.get("event"), body.get("action")
    found: dict[str, Any] | None = None
    if kind == "issue_opened" and event == "issues" and action == "opened":
        found = issue_event(repo, body["issue"])
    elif kind == "pull_request_opened" and event == "pull_request" and action == "opened":
        found = pull_event(repo, body["pull_request"])
    elif kind == "review_requested" and event == "pull_request" and action == "review_requested":
        reviewer = str((body.get("requested_reviewer") or {}).get("login", ""))
        only = str(config.get("reviewer", "")).lower().lstrip("@")
        if reviewer and only in ("", reviewer.lower()):
            found = review_event(repo, body["pull_request"], reviewer)
    elif kind == "ci_failed" and event == "workflow_run" and action == "completed":
        run = body["workflow_run"]
        branch = config.get("branch")
        if run.get("conclusion") == "failure" and branch in (None, "", run.get("head_branch")):
            found = ci_event(repo, run)
    elif kind == "push" and event == "push" and not body.get("deleted"):
        ref = str(body.get("ref", ""))
        branch = config.get("branch") or body["repository"].get("default_branch")
        if ref == f"refs/heads/{branch}":
            commits = [
                {
                    "sha": c["id"][:10],
                    "message": str(c["message"])[:500],
                    "author": c["author"]["name"],
                }
                for c in body.get("commits", [])
            ]
            found = push_event(repo, str(branch), str(body["after"]), commits)
    return (
        HookEvent(key=found["key"], summary=found["summary"], payload=found["payload"])
        if found
        else None
    )
