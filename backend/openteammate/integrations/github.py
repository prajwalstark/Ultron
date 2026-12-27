"""GitHub: issues, pull requests, code and CI, plus events for automations."""

from __future__ import annotations

import base64
from typing import Any, Literal
from urllib.parse import quote

from pydantic import Field

from ..models import Risk
from ..tools.base import ToolArgs
from .base import (
    AuthField,
    AuthMethod,
    Client,
    IntegrationError,
    OAuth2,
    PollResult,
    Provider,
    pick,
    shorten,
)

REPO = r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"

github = Provider(
    "github",
    "GitHub",
    category="Development",
    blurb="Issues, pull requests, code and CI results.",
    base_url="https://api.github.com",
    headers=lambda s: {
        "Authorization": f"Bearer {s.get('access_token') or s.get('token', '')}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    },
    auth=(
        AuthMethod(
            "token",
            "Personal access token",
            guide=(
                "On GitHub, open Settings, Developer settings, Personal access tokens, Fine-grained tokens.",
                "Choose only the repositories your teammates should reach.",
                "Allow Contents, Issues and Pull requests (read and write) and Actions and Metadata (read).",
                "Create the token and paste it here.",
            ),
            fields=(AuthField("token", "Token", secret=True, placeholder="github_pat_..."),),
        ),
        AuthMethod(
            "oauth2",
            "Sign in with GitHub",
            guide=(
                "On GitHub, open Settings, Developer settings, OAuth Apps and create a new app.",
                "Use the redirect address shown here as the authorization callback URL.",
                "Copy the client ID and a new client secret into the form.",
            ),
            oauth=OAuth2(
                authorize_url="https://github.com/login/oauth/authorize",
                token_url="https://github.com/login/oauth/access_token",  # noqa: S106
                scopes=("repo", "read:user"),
                console_url="https://github.com/settings/developers",
            ),
        ),
    ),
)


@github.identify
async def _account(c: Client) -> str:
    return str((await c.get("/user"))["login"])


class Repo(ToolArgs):
    repo: str = Field(pattern=REPO, description="owner/name")


class NoArgs(ToolArgs):
    pass


@github.action(
    "list_repositories", "List repositories you can reach, most recently updated first.", Risk.READ
)
async def _repos(c: Client, a: NoArgs) -> Any:
    rows = await c.get("/user/repos", sort="pushed", per_page=50)
    return [
        pick(r, "full_name", "description", "private", "language", "open_issues_count", "pushed_at")
        for r in rows
    ]


class ListIssues(Repo):
    state: Literal["open", "closed", "all"] = "open"
    labels: str = Field(default="", max_length=200, description="Comma-separated label names")
    limit: int = Field(default=20, ge=1, le=50)


def _issue(i: dict[str, Any]) -> dict[str, Any]:
    result = pick(
        i,
        "number",
        "title",
        "state",
        "user.login",
        "created_at",
        "updated_at",
        "comments",
        "html_url",
    )
    result["labels"] = [label["name"] for label in i.get("labels", [])]
    result["assignees"] = [u["login"] for u in i.get("assignees") or []]
    return result


@github.action("list_issues", "List issues in a repository (without pull requests).", Risk.READ)
async def _issues(c: Client, a: ListIssues) -> Any:
    rows = await c.get(
        f"/repos/{a.repo}/issues", state=a.state, labels=a.labels, per_page=100, sort="updated"
    )
    return [_issue(i) for i in rows if "pull_request" not in i][: a.limit] or "No issues match."


class Numbered(Repo):
    number: int = Field(ge=1)


@github.action("read_issue", "Read an issue or pull request with its discussion.", Risk.READ)
async def _read_issue(c: Client, a: Numbered) -> Any:
    issue = await c.get(f"/repos/{a.repo}/issues/{a.number}")
    comments = await c.get(f"/repos/{a.repo}/issues/{a.number}/comments", per_page=30)
    return {
        **_issue(issue),
        "body": shorten(issue.get("body"), 8000),
        "discussion": [
            {"by": x["user"]["login"], "at": x["created_at"], "text": shorten(x["body"], 1500)}
            for x in comments
        ],
    }


class ListPulls(Repo):
    state: Literal["open", "closed", "all"] = "open"
    limit: int = Field(default=20, ge=1, le=50)


def _pull(p: dict[str, Any]) -> dict[str, Any]:
    result = pick(
        p,
        "number",
        "title",
        "state",
        "draft",
        "user.login",
        "head.ref",
        "base.ref",
        "created_at",
        "updated_at",
        "merged_at",
        "html_url",
    )
    result["review_requested_from"] = [u["login"] for u in p.get("requested_reviewers") or []]
    return result


@github.action("list_pull_requests", "List pull requests in a repository.", Risk.READ)
async def _pulls(c: Client, a: ListPulls) -> Any:
    rows = await c.get(
        f"/repos/{a.repo}/pulls", state=a.state, per_page=a.limit, sort="updated", direction="desc"
    )
    return [_pull(p) for p in rows] or "No pull requests match."


@github.action(
    "read_pull_request", "Read a pull request, its changed files and its CI status.", Risk.READ
)
async def _read_pull(c: Client, a: Numbered) -> Any:
    pull = await c.get(f"/repos/{a.repo}/pulls/{a.number}")
    files = await c.get(f"/repos/{a.repo}/pulls/{a.number}/files", per_page=50)
    checks = await c.get(f"/repos/{a.repo}/commits/{pull['head']['sha']}/check-runs", per_page=50)
    room = 14_000
    changes = []
    for item in files:
        patch = shorten(item.get("patch"), min(room, 4000)) if room > 0 else ""
        room -= len(patch)
        changes.append(
            {**pick(item, "filename", "status", "additions", "deletions"), "patch": patch}
        )
    return {
        **_pull(pull),
        "body": shorten(pull.get("body"), 4000),
        "files": changes,
        "checks": [
            f"{x['name']}: {x.get('conclusion') or x['status']}"
            for x in checks.get("check_runs", [])
        ],
    }


class ReadPath(Repo):
    path: str = Field(
        default="", max_length=500, description="File or folder; empty for the top folder"
    )
    ref: str = Field(
        default="",
        max_length=200,
        description="Branch, tag or commit; empty for the default branch",
    )


@github.action("read_path", "Read a file, or list a folder, in a repository.", Risk.READ)
async def _read_path(c: Client, a: ReadPath) -> Any:
    found = await c.get(f"/repos/{a.repo}/contents/{quote(a.path.strip('/'))}", ref=a.ref)
    if isinstance(found, list):
        return [f"{x['path']}{'/' if x['type'] == 'dir' else ''}" for x in found]
    if found.get("encoding") != "base64":
        raise IntegrationError("That file is too large to read through the API")
    return shorten(base64.b64decode(found["content"]).decode("utf-8", "replace"), 16_000)


class CiRuns(Repo):
    branch: str = Field(default="", max_length=200)
    status: Literal["", "failure", "success", "in_progress"] = ""


@github.action("list_ci_runs", "List recent GitHub Actions runs.", Risk.READ)
async def _ci(c: Client, a: CiRuns) -> Any:
    found = await c.get(
        f"/repos/{a.repo}/actions/runs", branch=a.branch, status=a.status, per_page=15
    )
    return [
        pick(
            r,
            "id",
            "name",
            "display_title",
            "head_branch",
            "event",
            "status",
            "conclusion",
            "created_at",
            "html_url",
        )
        for r in found["workflow_runs"]
    ] or "No runs match."


class NewIssue(Repo):
    title: str = Field(min_length=3, max_length=250)
    body: str = Field(default="", max_length=60_000)
    labels: list[str] = Field(default=[], max_length=10)


@github.action(
    "create_issue",
    "Open a new issue.",
    Risk.SEND,
    lambda a: f'open an issue in {a["repo"]}: "{a["title"]}"',
)
async def _create_issue(c: Client, a: NewIssue) -> Any:
    return _issue(
        await c.post(
            f"/repos/{a.repo}/issues", {"title": a.title, "body": a.body, "labels": a.labels}
        )
    )


class Comment(Numbered):
    body: str = Field(min_length=1, max_length=60_000)


@github.action(
    "comment",
    "Comment on an issue or pull request.",
    Risk.SEND,
    lambda a: f'comment on {a["repo"]}#{a["number"]}: "{a["body"][:200]}"',
)
async def _comment(c: Client, a: Comment) -> Any:
    return pick(
        await c.post(f"/repos/{a.repo}/issues/{a.number}/comments", {"body": a.body}),
        "id",
        "html_url",
    )


class UpdateIssue(Numbered):
    state: Literal["", "open", "closed"] = ""
    labels: list[str] | None = Field(default=None, max_length=20, description="Replaces all labels")
    assignees: list[str] | None = Field(
        default=None, max_length=10, description="Replaces all assignees"
    )


@github.action(
    "update_issue",
    "Change an issue's state, labels or assignees.",
    Risk.WRITE,
    lambda a: (
        f"update {a['repo']}#{a['number']} ("
        + ", ".join(f"{k}: {a[k]}" for k in ("state", "labels", "assignees") if a.get(k))
        + ")"
    ),
)
async def _update_issue(c: Client, a: UpdateIssue) -> Any:
    body = {
        k: v
        for k, v in a.model_dump(include={"state", "labels", "assignees"}).items()
        if v not in ("", None)
    }
    if not body:
        raise IntegrationError("Nothing to change")
    return _issue(await c.patch(f"/repos/{a.repo}/issues/{a.number}", body))


class NewPull(Repo):
    title: str = Field(min_length=3, max_length=250)
    head: str = Field(max_length=250, description="Branch with the changes; push it first")
    base: str = Field(max_length=250, description="Branch to merge into")
    body: str = Field(default="", max_length=60_000)
    draft: bool = True


@github.action(
    "create_pull_request",
    "Open a pull request for a pushed branch.",
    Risk.SEND,
    lambda a: f'open a pull request in {a["repo"]} from {a["head"]} to {a["base"]}: "{a["title"]}"',
)
async def _create_pull(c: Client, a: NewPull) -> Any:
    return _pull(await c.post(f"/repos/{a.repo}/pulls", a.model_dump(exclude={"repo"})))


class Merge(Numbered):
    method: Literal["merge", "squash", "rebase"] = "squash"


@github.action(
    "merge_pull_request",
    "Merge a pull request.",
    Risk.DESTRUCTIVE,
    lambda a: f"merge {a['repo']}#{a['number']}",
)
async def _merge(c: Client, a: Merge) -> Any:
    return await c.put(f"/repos/{a.repo}/pulls/{a.number}/merge", {"merge_method": a.method})


# --- Events -----------------------------------------------------------------------------------
# Webhooks (triggers/webhooks.py) build the same keys, so using both never fires twice.

GITHUB_EVENTS = {
    "issue_opened": "New issue",
    "pull_request_opened": "Pull request opened",
    "review_requested": "Review requested",
    "ci_failed": "CI failed",
    "push": "New commits",
}


def issue_event(repo: str, issue: dict[str, Any]) -> dict[str, Any]:
    payload = {"repo": repo, **_issue(issue), "body": shorten(issue.get("body"), 6000)}
    return {
        "key": f"issue_opened:{repo.lower()}#{issue['number']}",
        "summary": f"New issue {repo}#{issue['number']}: {issue['title']}",
        "payload": payload,
    }


def pull_event(repo: str, pull: dict[str, Any]) -> dict[str, Any]:
    payload = {"repo": repo, **_pull(pull), "body": shorten(pull.get("body"), 6000)}
    return {
        "key": f"pull_request_opened:{repo.lower()}#{pull['number']}",
        "summary": f"Pull request {repo}#{pull['number']}: {pull['title']}",
        "payload": payload,
    }


def review_event(repo: str, pull: dict[str, Any], reviewer: str) -> dict[str, Any]:
    return {
        "key": f"review_requested:{repo.lower()}#{pull['number']}:{reviewer.lower()}:{pull['head']['sha'][:12]}",
        "summary": f"Review requested from {reviewer} on {repo}#{pull['number']}: {pull['title']}",
        "payload": {
            "repo": repo,
            "reviewer": reviewer,
            **_pull(pull),
            "body": shorten(pull.get("body"), 4000),
        },
    }


def ci_event(repo: str, run: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": f"ci_failed:{repo.lower()}:{run['id']}:{run.get('run_attempt', 1)}",
        "summary": f"CI failed in {repo}: {run.get('name')} on {run.get('head_branch')}",
        "payload": {
            "repo": repo,
            **pick(
                run,
                "id",
                "name",
                "display_title",
                "head_branch",
                "head_sha",
                "event",
                "conclusion",
                "html_url",
            ),
        },
    }


def push_event(repo: str, branch: str, sha: str, commits: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "key": f"push:{repo.lower()}:{sha}",
        "summary": f"{len(commits)} new commit(s) on {repo}@{branch}",
        "payload": {"repo": repo, "branch": branch, "commits": commits[:20]},
    }


@github.poller("github")
async def _poll(c: Client, config: dict[str, Any], state: dict[str, Any]) -> PollResult:
    repo, event = str(config.get("repo", "")), config.get("event")
    first = "last" not in state
    if event == "issue_opened":
        rows = await c.get(
            f"/repos/{repo}/issues", state="all", sort="created", direction="desc", per_page=50
        )
        last = max([state.get("last", 0), *(r["number"] for r in rows)])
        fresh = [r for r in rows if "pull_request" not in r and r["number"] > state.get("last", 0)]
        return [] if first else [issue_event(repo, r) for r in reversed(fresh)], {"last": last}
    if event == "pull_request_opened":
        rows = await c.get(
            f"/repos/{repo}/pulls", state="all", sort="created", direction="desc", per_page=30
        )
        last = max([state.get("last", 0), *(r["number"] for r in rows)])
        fresh = [r for r in rows if r["number"] > state.get("last", 0)]
        return [] if first else [pull_event(repo, r) for r in reversed(fresh)], {"last": last}
    if event == "review_requested":
        rows = await c.get(f"/repos/{repo}/pulls", state="open", per_page=100)
        wanted = str(config.get("reviewer", "")).lower().lstrip("@")
        asked = {
            f"{p['number']}:{u['login'].lower()}": (p, u["login"])
            for p in rows
            for u in p.get("requested_reviewers") or []
        }
        known = set(state.get("last", []))
        fresh_pairs = [
            v for k, v in asked.items() if k not in known and wanted in ("", v[1].lower())
        ]
        return [] if first else [review_event(repo, p, who) for p, who in fresh_pairs], {
            "last": sorted(asked)
        }
    if event == "ci_failed":
        found = await c.get(
            f"/repos/{repo}/actions/runs",
            status="failure",
            branch=config.get("branch", ""),
            per_page=20,
        )
        runs = found["workflow_runs"]
        known = set(state.get("last", []))
        keys = [f"{r['id']}:{r.get('run_attempt', 1)}" for r in runs]
        fresh = [r for r, k in zip(runs, keys, strict=True) if k not in known]
        return [] if first else [ci_event(repo, r) for r in reversed(fresh)], {
            "last": [*keys, *state.get("last", [])][:100]
        }
    if event == "push":
        branch = str(config.get("branch", ""))
        rows = await c.get(f"/repos/{repo}/commits", sha=branch, per_page=30)
        if not rows:
            return [], state or {"last": ""}
        head = rows[0]["sha"]
        fresh = []
        for row in rows:
            if row["sha"] == state.get("last"):
                break
            fresh.append(
                {
                    "sha": row["sha"][:10],
                    "message": shorten(row["commit"]["message"], 500),
                    "author": row["commit"]["author"]["name"],
                }
            )
        if first or head == state["last"]:
            return [], {"last": head}
        return [push_event(repo, branch or "default branch", head, fresh)], {"last": head}
    raise IntegrationError("Choose which GitHub event should start this automation")
