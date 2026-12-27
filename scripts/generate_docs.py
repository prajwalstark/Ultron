#!/usr/bin/env python3
"""Write docs/integrations.md from the integrations in the code.

Run from anywhere with the backend environment:  uv run --project backend scripts/generate_docs.py
With --check it changes nothing and fails when the file is out of date.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from openteammate.integrations.base import AuthMethod, Provider
from openteammate.integrations.registry import PROVIDERS
from openteammate.models import PermissionLevel, Risk
from openteammate.runtime.policy import Decision, decide

PAGE = Path(__file__).resolve().parent.parent / "docs" / "integrations.md"
WORDS = {Decision.ALLOW: "on its own", Decision.ASK: "asks you", Decision.DENY: "never"}
LEVELS = (PermissionLevel.READ_ONLY, PermissionLevel.ASSISTED, PermissionLevel.AUTONOMOUS)
INTRO = """# Integrations

<!-- Written by scripts/generate_docs.py from the code. Do not edit it by hand. -->

OpenTeammate talks to these apps directly, with your own credentials. No broker sits in between.
Connect an app under **Integrations**, press **Test connection**, and then choose under a
teammate's **Permissions** tab which actions it may use. A new connection gives no teammate access.

Everything on this page is also shown in the app, next to the form that needs it.

## Signing in with OAuth

Some apps only let registered applications sign in. You register OpenTeammate once with your own
account at the app, which is free, and enter the client ID and secret under **Integrations**. The
redirect address to register is your address followed by `/api/integrations/oauth/callback`, for
example `http://localhost:8700/api/integrations/oauth/callback`. The page of each app shows it
ready to copy.

Set `OPENTEAMMATE_PUBLIC_URL` before you register, because the redirect address contains it. Most
apps accept plain `http` only for `localhost`.

## What teammates may do

"Asks you" means the action waits under **Needs you** until you approve, edit or reject it.

"""


def level_name(level: PermissionLevel) -> str:
    return level.value.replace("_", " ").capitalize()


def method_text(method: AuthMethod) -> list[str]:
    lines = [f"**{method.label}**", ""]
    lines += [f"{number}. {text}" for number, text in enumerate(method.guide, 1)]
    if method.oauth and method.oauth.console_url:
        lines += ["", f"Register it at <{method.oauth.console_url}>."]
    if method.oauth and method.oauth.scopes:
        scopes = ", ".join(f"`{scope}`" for scope in method.oauth.scopes)
        lines += ["", f"It asks for these permissions: {scopes}."]
    return [*lines, ""]


def provider_text(provider: Provider) -> list[str]:
    lines = [f"## {provider.name}", "", provider.blurb, ""]
    if len(provider.auth) > 1:
        lines += ["Choose one of these ways to connect.", ""]
    for method in provider.auth:
        lines += method_text(method)
    lines += [f"| Action | {' | '.join(level_name(level) for level in LEVELS)} |"]
    lines += ["| --- " * (len(LEVELS) + 1) + "|"]
    for action in provider.actions.values():
        cells = [WORDS[decide(level, action.risk)] for level in LEVELS]
        lines.append(f"| {action.name.replace('_', ' ').capitalize()} | {' | '.join(cells)} |")
    if any(action.risk is Risk.SEND for action in provider.actions.values()):
        lines += [
            "",
            "An autonomous teammate can be allowed to send without asking, per action, under "
            "**Permissions**.",
        ]
    return [*lines, ""]


def page() -> str:
    lines = [INTRO.rstrip(), ""]
    for provider in PROVIDERS.values():
        lines += provider_text(provider)
    lines += [
        "## Anything else",
        "",
        "- **Custom tools** call one HTTP address each, with your own key. Add them under "
        "**Integrations**, **Custom tool**.",
        "- **MCP servers** bring whole sets of tools. See [MCP servers](mcp.md).",
        "- **Webhooks** let any app start a task. See [Automations](automations.md).",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only check that the file is current")
    if parser.parse_args().check:
        if not PAGE.exists() or PAGE.read_text() != page():
            print(f"{PAGE} is out of date. Run scripts/generate_docs.py", file=sys.stderr)
            return 1
        return 0
    PAGE.write_text(page())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
