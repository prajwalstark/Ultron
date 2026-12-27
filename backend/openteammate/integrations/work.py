"""Issue trackers and docs: GitLab, Jira, Linear and Notion."""

from __future__ import annotations

import base64
import re
from typing import Any, Literal
from urllib.parse import quote, urlsplit

from pydantic import Field

from ..models import Risk
from ..tools.base import ToolArgs
from .base import AuthField, AuthMethod, Client, IntegrationError, OAuth2, Provider, pick, shorten


def site_url(config: dict[str, Any], default: str = "") -> str:
    """Validate a user-supplied server address and reduce it to scheme and host."""
    parts = urlsplit(str(config.get("url") or default).strip())
    if parts.scheme != "https" and not (parts.scheme == "http" and config.get("allow_private")):
        raise IntegrationError("Enter the server address starting with https://")
    if not parts.hostname or parts.username:
        raise IntegrationError("Enter a valid server address")
    return f"{parts.scheme}://{parts.netloc}"


class NoArgs(ToolArgs):
    pass


# --- GitLab -----------------------------------------------------------------------------------

gitlab = Provider(
    "gitlab",
    "GitLab",
    category="Development",
    blurb="Issues and merge requests, on gitlab.com or your own server.",
    base_url="https://gitlab.com/api/v4",
    site=lambda config: site_url(config, "https://gitlab.com") + "/api/v4",
    auth=(
        AuthMethod(
            "token",
            "Access token",
            guide=(
                "In GitLab, open your profile's Preferences, Access tokens and add a new token.",
                "Give it the api scope (or read_api if teammates should only read).",
                "Paste the token here. Change the server address if you host GitLab yourself.",
            ),
            fields=(
                AuthField("token", "Token", secret=True, placeholder="glpat-..."),
                AuthField("url", "Server", default="https://gitlab.com"),
            ),
        ),
        AuthMethod(
            "oauth2",
            "Sign in with GitLab",
            guide=(
                "In GitLab, open Preferences, Applications and add a new application.",
                "Use the redirect address shown here and select the api scope.",
                "Copy the application ID and secret into the form.",
            ),
            oauth=OAuth2(
                authorize_url="https://gitlab.com/oauth/authorize",
                token_url="https://gitlab.com/oauth/token",  # noqa: S106
                scopes=("api",),
                console_url="https://gitlab.com/-/user_settings/applications",
            ),
        ),
    ),
)


@gitlab.identify
async def _gitlab_account(c: Client) -> str:
    return str((await c.get("/user"))["username"])


class GitLabProject(ToolArgs):
    project: str = Field(
        pattern=r"^[A-Za-z0-9_./-]{1,300}$", description="Full path, for example group/project"
    )


class GitLabList(GitLabProject):
    state: Literal["opened", "closed", "all"] = "opened"


def _gitlab_item(i: dict[str, Any]) -> dict[str, Any]:
    return pick(
        i,
        "iid",
        "title",
        "state",
        "labels",
        "author.username",
        "assignee.username",
        "source_branch",
        "target_branch",
        "updated_at",
        "web_url",
    )


@gitlab.action("list_projects", "List projects you are a member of.", Risk.READ)
async def _gitlab_projects(c: Client, a: NoArgs) -> Any:
    rows = await c.get(
        "/projects", membership="true", order_by="last_activity_at", per_page=50, simple="true"
    )
    return [pick(r, "path_with_namespace", "description", "last_activity_at") for r in rows]


@gitlab.action("list_issues", "List issues in a project.", Risk.READ)
async def _gitlab_issues(c: Client, a: GitLabList) -> Any:
    state = "" if a.state == "all" else a.state
    rows = await c.get(
        f"/projects/{quote(a.project, safe='')}/issues",
        state=state,
        per_page=30,
        order_by="updated_at",
    )
    return [_gitlab_item(i) for i in rows] or "No issues match."


@gitlab.action("list_merge_requests", "List merge requests in a project.", Risk.READ)
async def _gitlab_mrs(c: Client, a: GitLabList) -> Any:
    rows = await c.get(
        f"/projects/{quote(a.project, safe='')}/merge_requests",
        state=a.state,
        per_page=30,
        order_by="updated_at",
    )
    return [_gitlab_item(i) for i in rows] or "No merge requests match."


class GitLabItem(GitLabProject):
    kind: Literal["issues", "merge_requests"] = "issues"
    iid: int = Field(ge=1, description="Number shown in GitLab")


@gitlab.action("read_item", "Read an issue or merge request with its discussion.", Risk.READ)
async def _gitlab_read(c: Client, a: GitLabItem) -> Any:
    base = f"/projects/{quote(a.project, safe='')}/{a.kind}/{a.iid}"
    item = await c.get(base)
    notes = await c.get(f"{base}/notes", per_page=30, sort="asc")
    return {
        **_gitlab_item(item),
        "description": shorten(item.get("description"), 8000),
        "discussion": [
            {"by": n["author"]["username"], "text": shorten(n["body"], 1500)}
            for n in notes
            if not n["system"]
        ],
    }


class GitLabNewIssue(GitLabProject):
    title: str = Field(min_length=3, max_length=250)
    description: str = Field(default="", max_length=60_000)
    labels: str = Field(default="", max_length=300, description="Comma-separated")


@gitlab.action(
    "create_issue",
    "Open a new issue.",
    Risk.SEND,
    lambda a: f'open an issue in {a["project"]}: "{a["title"]}"',
)
async def _gitlab_create(c: Client, a: GitLabNewIssue) -> Any:
    body = a.model_dump(exclude={"project"})
    return _gitlab_item(await c.post(f"/projects/{quote(a.project, safe='')}/issues", body))


class GitLabComment(GitLabItem):
    body: str = Field(min_length=1, max_length=60_000)


@gitlab.action(
    "comment",
    "Comment on an issue or merge request.",
    Risk.SEND,
    lambda a: (
        f'comment on {a["project"]} {a.get("kind", "issues")} {a["iid"]}: "{a["body"][:200]}"'
    ),
)
async def _gitlab_comment(c: Client, a: GitLabComment) -> Any:
    await c.post(f"/projects/{quote(a.project, safe='')}/{a.kind}/{a.iid}/notes", {"body": a.body})
    return "Comment added."


class GitLabMergeRequest(GitLabProject):
    title: str = Field(min_length=3, max_length=250)
    source_branch: str = Field(max_length=250)
    target_branch: str = Field(max_length=250)
    description: str = Field(default="", max_length=60_000)


@gitlab.action(
    "create_merge_request",
    "Open a merge request for a pushed branch.",
    Risk.SEND,
    lambda a: f'open a merge request in {a["project"]}: "{a["title"]}"',
)
async def _gitlab_mr(c: Client, a: GitLabMergeRequest) -> Any:
    body = a.model_dump(exclude={"project"})
    return _gitlab_item(await c.post(f"/projects/{quote(a.project, safe='')}/merge_requests", body))


# --- Jira -------------------------------------------------------------------------------------


def _basic(user: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


jira = Provider(
    "jira",
    "Jira",
    category="Project tracking",
    blurb="Search, create, comment on and move issues in Jira Cloud.",
    base_url="",
    site=lambda config: site_url(config) + "/rest/api/3",
    headers=lambda s: {
        "Authorization": _basic(s.get("email", ""), s.get("token", "")),
        "Accept": "application/json",
    },
    auth=(
        AuthMethod(
            "token",
            "API token",
            guide=(
                "Open id.atlassian.com, Security, API tokens and create a token.",
                "Enter your site address, the email address of your Atlassian account, and the token.",
            ),
            fields=(
                AuthField("url", "Site", placeholder="https://yourteam.atlassian.net"),
                AuthField("email", "Email address", secret=True),
                AuthField("token", "API token", secret=True),
            ),
        ),
    ),
)


@jira.identify
async def _jira_account(c: Client) -> str:
    me = await c.get("/myself")
    return str(me.get("emailAddress") or me["displayName"])


def _plain(node: Any) -> str:
    """Text of an Atlassian document."""
    if isinstance(node, dict):
        inner = "".join(_plain(x) for x in node.get("content", []))
        end = "\n" if node.get("type") in ("paragraph", "heading", "listItem", "codeBlock") else ""
        return str(node.get("text", "")) + inner + end
    return ""


def _document(text: str) -> dict[str, Any]:
    blocks = [b for b in text.split("\n") if b.strip()]
    content = [{"type": "paragraph", "content": [{"type": "text", "text": b}]} for b in blocks]
    return {"type": "doc", "version": 1, "content": content}


def _jira_issue(i: dict[str, Any]) -> dict[str, Any]:
    fields = pick(
        i["fields"],
        "summary",
        "status.name",
        "issuetype.name",
        "priority.name",
        "assignee.displayName",
        "reporter.displayName",
        "created",
        "updated",
        "duedate",
        "labels",
    )
    return {"key": i["key"], **fields}


class Jql(ToolArgs):
    jql: str = Field(
        max_length=1000,
        description="For example: project = ABC AND statusCategory != Done ORDER BY updated DESC",
    )
    limit: int = Field(default=20, ge=1, le=50)


@jira.action("search_issues", "Search issues with JQL.", Risk.READ)
async def _jira_search(c: Client, a: Jql) -> Any:
    fields = "summary,status,issuetype,priority,assignee,reporter,created,updated,duedate,labels"
    found = await c.get("/search/jql", jql=a.jql, maxResults=a.limit, fields=fields)
    return [_jira_issue(i) for i in found.get("issues", [])] or "No issues match."


class JiraKey(ToolArgs):
    key: str = Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]{0,30}-\d{1,10}$", description="For example ABC-123"
    )


@jira.action("read_issue", "Read an issue with its comments.", Risk.READ)
async def _jira_read(c: Client, a: JiraKey) -> Any:
    issue = await c.get(f"/issue/{a.key}")
    comments = (issue["fields"].get("comment") or {}).get("comments", [])[-20:]
    return {
        **_jira_issue(issue),
        "description": shorten(_plain(issue["fields"].get("description")), 8000),
        "comments": [
            {"by": x["author"]["displayName"], "text": shorten(_plain(x["body"]), 1500)}
            for x in comments
        ],
    }


class JiraNew(ToolArgs):
    project: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,30}$", description="Project key")
    summary: str = Field(min_length=3, max_length=250)
    description: str = Field(default="", max_length=30_000)
    type: str = Field(default="Task", max_length=60)


@jira.action(
    "create_issue",
    "Create an issue.",
    Risk.SEND,
    lambda a: f'create an issue in {a["project"]}: "{a["summary"]}"',
)
async def _jira_create(c: Client, a: JiraNew) -> Any:
    fields: dict[str, Any] = {
        "project": {"key": a.project},
        "summary": a.summary,
        "issuetype": {"name": a.type},
    }
    if a.description:
        fields["description"] = _document(a.description)
    return pick(await c.post("/issue", {"fields": fields}), "key", "id")


class JiraComment(JiraKey):
    body: str = Field(min_length=1, max_length=30_000)


@jira.action(
    "comment",
    "Comment on an issue.",
    Risk.SEND,
    lambda a: f'comment on {a["key"]}: "{a["body"][:200]}"',
)
async def _jira_comment(c: Client, a: JiraComment) -> Any:
    await c.post(f"/issue/{a.key}/comment", {"body": _document(a.body)})
    return "Comment added."


class JiraMove(JiraKey):
    status: str = Field(max_length=100, description="Name of the status to move to")


@jira.action(
    "move_issue",
    "Move an issue to another status.",
    Risk.WRITE,
    lambda a: f"move {a['key']} to {a['status']}",
)
async def _jira_move(c: Client, a: JiraMove) -> Any:
    options = (await c.get(f"/issue/{a.key}/transitions"))["transitions"]
    match = next(
        (t for t in options if a.status.lower() in (t["name"].lower(), t["to"]["name"].lower())),
        None,
    )
    if not match:
        raise IntegrationError(
            f"It can only move to: {', '.join(t['to']['name'] for t in options)}"
        )
    await c.post(f"/issue/{a.key}/transitions", {"transition": {"id": match["id"]}})
    return f"Moved to {match['to']['name']}."


# --- Linear -----------------------------------------------------------------------------------

linear = Provider(
    "linear",
    "Linear",
    category="Project tracking",
    blurb="Search, create, comment on and update Linear issues.",
    base_url="https://api.linear.app",
    # Personal keys go in the header as they are; OAuth tokens need the Bearer prefix.
    headers=lambda s: {
        "Authorization": f"Bearer {s['access_token']}"
        if "access_token" in s
        else str(s.get("token", ""))
    },
    auth=(
        AuthMethod(
            "token",
            "API key",
            guide=(
                "In Linear, open Settings, Security & access, and create a personal API key.",
                "Limit it to the teams and permissions your teammates need, then paste it here.",
            ),
            fields=(AuthField("token", "API key", secret=True, placeholder="lin_api_..."),),
        ),
        AuthMethod(
            "oauth2",
            "Sign in with Linear",
            guide=(
                "In Linear, open Settings, API and create a new OAuth application.",
                "Use the redirect address shown here, then copy the client ID and secret into the form.",
            ),
            oauth=OAuth2(
                authorize_url="https://linear.app/oauth/authorize",
                token_url="https://api.linear.app/oauth/token",  # noqa: S106
                scopes=("read", "write"),
                scope_separator=",",
                console_url="https://linear.app/settings/api",
            ),
        ),
    ),
)


async def _graphql(c: Client, query: str, **variables: Any) -> dict[str, Any]:
    answer = await c.post("/graphql", {"query": query, "variables": variables})
    if answer.get("errors"):
        raise IntegrationError(
            str(answer["errors"][0].get("message", "Linear refused the request"))[:300]
        )
    return dict(answer["data"])


@linear.identify
async def _linear_account(c: Client) -> str:
    viewer = (await _graphql(c, "{ viewer { email name } }"))["viewer"]
    return str(viewer.get("email") or viewer["name"])


_LINEAR_FIELDS = "id identifier title priorityLabel url updatedAt dueDate state { name } assignee { name } team { key } labels { nodes { name } }"


def _linear_issue(i: dict[str, Any]) -> dict[str, Any]:
    result = pick(
        i,
        "id",
        "identifier",
        "title",
        "priorityLabel",
        "state.name",
        "assignee.name",
        "team.key",
        "dueDate",
        "updatedAt",
        "url",
    )
    result["labels"] = [x["name"] for x in i["labels"]["nodes"]]
    return result


class LinearSearch(ToolArgs):
    team: str = Field(default="", max_length=20, description="Team key, for example ENG")
    text: str = Field(default="", max_length=200, description="Words in the title")
    include_done: bool = False


@linear.action("list_issues", "List issues, most recently updated first.", Risk.READ)
async def _linear_list(c: Client, a: LinearSearch) -> Any:
    where: dict[str, Any] = {}
    if a.team:
        where["team"] = {"key": {"eq": a.team.upper()}}
    if a.text:
        where["title"] = {"containsIgnoreCase": a.text}
    if not a.include_done:
        where["state"] = {"type": {"nin": ["completed", "canceled"]}}
    query = f"query($f: IssueFilter) {{ issues(filter: $f, first: 30, orderBy: updatedAt) {{ nodes {{ {_LINEAR_FIELDS} }} }} }}"
    return [
        _linear_issue(i) for i in (await _graphql(c, query, f=where))["issues"]["nodes"]
    ] or "No issues match."


class LinearId(ToolArgs):
    id: str = Field(pattern=r"^[A-Za-z0-9-]{1,60}$", description="Identifier such as ENG-123")


@linear.action("read_issue", "Read an issue with its comments.", Risk.READ)
async def _linear_read(c: Client, a: LinearId) -> Any:
    query = f"query($id: String!) {{ issue(id: $id) {{ {_LINEAR_FIELDS} description comments(first: 30) {{ nodes {{ body user {{ name }} }} }} }} }}"
    issue = (await _graphql(c, query, id=a.id))["issue"]
    comments = [
        {"by": (x.get("user") or {}).get("name"), "text": shorten(x["body"], 1500)}
        for x in issue["comments"]["nodes"]
    ]
    return {
        **_linear_issue(issue),
        "description": shorten(issue.get("description"), 8000),
        "comments": comments,
    }


class LinearNew(ToolArgs):
    team: str = Field(max_length=20, description="Team key, for example ENG")
    title: str = Field(min_length=3, max_length=250)
    description: str = Field(default="", max_length=60_000)


@linear.action(
    "create_issue",
    "Create an issue.",
    Risk.SEND,
    lambda a: f'create an issue in {a["team"]}: "{a["title"]}"',
)
async def _linear_create(c: Client, a: LinearNew) -> Any:
    teams = (
        await _graphql(
            c,
            "query($k: String!) { teams(filter: { key: { eq: $k } }) { nodes { id } } }",
            k=a.team.upper(),
        )
    )["teams"]["nodes"]
    if not teams:
        raise IntegrationError(f"There is no team {a.team}")
    query = f"mutation($i: IssueCreateInput!) {{ issueCreate(input: $i) {{ issue {{ {_LINEAR_FIELDS} }} }} }}"
    data = await _graphql(
        c, query, i={"teamId": teams[0]["id"], "title": a.title, "description": a.description}
    )
    return _linear_issue(data["issueCreate"]["issue"])


class LinearComment(LinearId):
    body: str = Field(min_length=1, max_length=60_000)


@linear.action(
    "comment",
    "Comment on an issue.",
    Risk.SEND,
    lambda a: f'comment on {a["id"]}: "{a["body"][:200]}"',
)
async def _linear_comment(c: Client, a: LinearComment) -> Any:
    issue = (await _graphql(c, "query($id: String!) { issue(id: $id) { id } }", id=a.id))["issue"]
    await _graphql(
        c,
        "mutation($i: CommentCreateInput!) { commentCreate(input: $i) { success } }",
        i={"issueId": issue["id"], "body": a.body},
    )
    return "Comment added."


class LinearMove(LinearId):
    status: str = Field(max_length=100, description="Name of the status to move to")


@linear.action(
    "move_issue",
    "Move an issue to another status.",
    Risk.WRITE,
    lambda a: f"move {a['id']} to {a['status']}",
)
async def _linear_move(c: Client, a: LinearMove) -> Any:
    query = "query($id: String!) { issue(id: $id) { id team { states { nodes { id name } } } } }"
    issue = (await _graphql(c, query, id=a.id))["issue"]
    states = issue["team"]["states"]["nodes"]
    match = next((s for s in states if s["name"].lower() == a.status.lower()), None)
    if not match:
        raise IntegrationError(f"Possible statuses: {', '.join(s['name'] for s in states)}")
    await _graphql(
        c,
        "mutation($id: String!, $i: IssueUpdateInput!) { issueUpdate(id: $id, input: $i) { success } }",
        id=issue["id"],
        i={"stateId": match["id"]},
    )
    return f"Moved to {match['name']}."


# --- Notion -----------------------------------------------------------------------------------

#: Notion accepts at most this many blocks in one request.
NOTION_BATCH = 100

notion = Provider(
    "notion",
    "Notion",
    category="Documents",
    blurb="Search, read and write pages that you share with the integration.",
    base_url="https://api.notion.com/v1",
    headers=lambda s: {
        "Authorization": f"Bearer {s.get('access_token') or s.get('token', '')}",
        "Notion-Version": "2022-06-28",
    },
    auth=(
        AuthMethod(
            "token",
            "Internal integration",
            guide=(
                "Open notion.so/profile/integrations and create an internal integration.",
                "Copy its secret here.",
                "In Notion, open each page your teammates should reach and add the integration under Connections.",
            ),
            fields=(AuthField("token", "Integration secret", secret=True, placeholder="ntn_..."),),
        ),
        AuthMethod(
            "oauth2",
            "Sign in with Notion",
            guide=(
                "Open notion.so/profile/integrations and create a public integration.",
                "Use the redirect address shown here, then copy the client ID and secret into the form.",
            ),
            oauth=OAuth2(
                authorize_url="https://api.notion.com/v1/oauth/authorize",
                token_url="https://api.notion.com/v1/oauth/token",  # noqa: S106
                scopes=(),
                params={"owner": "user"},
                pkce=False,
                client_auth="basic",
                body="json",
                console_url="https://www.notion.so/profile/integrations",
            ),
        ),
    ),
)


@notion.identify
async def _notion_account(c: Client) -> str:
    me = await c.get("/users/me")
    return str((me.get("bot") or {}).get("workspace_name") or me.get("name") or me["id"])


def _notion_title(page: dict[str, Any]) -> str:
    if page.get("object") == "database":
        return "".join(t["plain_text"] for t in page.get("title", []))
    for prop in (page.get("properties") or {}).values():
        if prop.get("type") == "title":
            return "".join(t["plain_text"] for t in prop["title"])
    return "Untitled"


class NotionSearch(ToolArgs):
    query: str = Field(default="", max_length=200)


@notion.action("search", "Find pages and databases by title.", Risk.READ)
async def _notion_search(c: Client, a: NotionSearch) -> Any:
    found = await c.post("/search", {"query": a.query, "page_size": 20})
    return [
        {
            "id": p["id"],
            "type": p["object"],
            "title": _notion_title(p),
            "url": p.get("url"),
            "edited": p.get("last_edited_time"),
        }
        for p in found["results"]
    ] or "Nothing found. Only pages shared with the integration are visible."


class NotionPage(ToolArgs):
    page_id: str = Field(pattern=r"^[0-9a-fA-F-]{32,36}$")


async def _notion_text(c: Client, block_id: str, depth: int = 0) -> list[str]:
    lines = []
    for block in (await c.get(f"/blocks/{block_id}/children", page_size=100))["results"]:
        content = block.get(block["type"]) or {}
        text = "".join(t["plain_text"] for t in content.get("rich_text", []))
        mark = {
            "heading_1": "# ",
            "heading_2": "## ",
            "heading_3": "### ",
            "bulleted_list_item": "- ",
            "numbered_list_item": "1. ",
            "quote": "> ",
        }.get(block["type"], "")
        if block["type"] == "to_do":
            mark = "- [x] " if content.get("checked") else "- [ ] "
        if text:
            lines.append("  " * depth + mark + text)
        if block.get("has_children") and depth < 2 and block["type"] != "child_page":
            lines += await _notion_text(c, block["id"], depth + 1)
    return lines


@notion.action("read_page", "Read the text of a page.", Risk.READ)
async def _notion_read(c: Client, a: NotionPage) -> Any:
    page = await c.get(f"/pages/{a.page_id}")
    return f"# {_notion_title(page)}\n\n" + shorten(
        "\n".join(await _notion_text(c, a.page_id)), 16_000
    )


def _notion_blocks(text: str) -> list[dict[str, Any]]:
    kinds = (
        ("### ", "heading_3"),
        ("## ", "heading_2"),
        ("# ", "heading_1"),
        ("- ", "bulleted_list_item"),
    )
    blocks = []
    for line in text.splitlines():
        if not line.strip():
            continue
        kind = "paragraph"
        for prefix, name in kinds:
            if line.startswith(prefix):
                kind, line = name, line[len(prefix) :]
                break
        pieces = re.findall(r".{1,1900}", line)
        blocks.append(
            {
                "type": kind,
                kind: {"rich_text": [{"type": "text", "text": {"content": p}} for p in pieces]},
            }
        )
    return blocks


async def _notion_append_blocks(c: Client, page_id: str, blocks: list[dict[str, Any]]) -> None:
    for start in range(0, len(blocks), NOTION_BATCH):
        await c.patch(
            f"/blocks/{page_id}/children", {"children": blocks[start : start + NOTION_BATCH]}
        )


class NotionNew(ToolArgs):
    parent_page_id: str = Field(pattern=r"^[0-9a-fA-F-]{32,36}$")
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(
        default="", max_length=60_000, description="Markdown with headings, lists and paragraphs"
    )


@notion.action(
    "create_page",
    "Create a page under an existing page.",
    Risk.WRITE,
    lambda a: f'create the page "{a["title"]}"',
)
async def _notion_create(c: Client, a: NotionNew) -> Any:
    blocks = _notion_blocks(a.content)
    body = {
        "parent": {"page_id": a.parent_page_id},
        "properties": {"title": {"title": [{"text": {"content": a.title}}]}},
        "children": blocks[:NOTION_BATCH],
    }
    page = await c.post("/pages", body)
    await _notion_append_blocks(c, page["id"], blocks[NOTION_BATCH:])
    return pick(page, "id", "url")


class NotionAppend(NotionPage):
    content: str = Field(min_length=1, max_length=60_000)


@notion.action(
    "append_to_page",
    "Add text to the end of a page.",
    Risk.WRITE,
    lambda a: f'add to a page: "{a["content"][:150]}"',
)
async def _notion_append(c: Client, a: NotionAppend) -> Any:
    await _notion_append_blocks(c, a.page_id, _notion_blocks(a.content))
    return "Added."
