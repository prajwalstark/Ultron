#!/usr/bin/env python3
"""Check the documentation: every link to a file or heading leads somewhere, settings that are
described exist, and every setting that exists is described."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FENCE = re.compile(r"^(```|~~~).*?^\1\s*$", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*$", re.MULTILINE)
SETTING = re.compile(r"\bOPENTEAMMATE_[A-Z][A-Z_]*[A-Z]\b")


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    text = re.sub(r"[`*]|<[^>]+>", "", text).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def anchors(path: Path) -> set[str]:
    found: dict[str, int] = {}
    result = set()
    for heading in HEADING.findall(FENCE.sub("", path.read_text())):
        name = slug(heading)
        seen = found.get(name, 0)
        found[name] = seen + 1
        result.add(f"{name}-{seen}" if seen else name)
    return result


def broken_links(path: Path) -> list[str]:
    problems = []
    for target in LINK.findall(FENCE.sub("", path.read_text())):
        if re.match(r"[a-z]+:", target):
            continue
        name, _, anchor = target.partition("#")
        file = (path.parent / name).resolve() if name else path
        if not file.exists():
            problems.append(f"{path.relative_to(ROOT)}: {target} does not exist")
        elif anchor and file.suffix == ".md" and anchor not in anchors(file):
            problems.append(f"{path.relative_to(ROOT)}: no heading for {target}")
    return problems


def settings_out_of_step() -> list[str]:
    fields = re.findall(
        r"^    ([a-z_]+): .*=", (ROOT / "backend/openteammate/config.py").read_text(), re.MULTILINE
    )
    real = {f"OPENTEAMMATE_{name.upper()}" for name in fields}
    compose = set(SETTING.findall((ROOT / "compose.yaml").read_text()))
    described = set(SETTING.findall((ROOT / ".env.example").read_text()))
    problems = [
        f".env.example: {name} is not a setting" for name in sorted(described - real - compose)
    ]
    # Fixed by the images; changing them by hand has no use.
    internal = {f"OPENTEAMMATE_{n}" for n in ("HOST", "STATIC_DIR", "SANDBOX_RUNNER_SOCKET")}
    internal |= {f"OPENTEAMMATE_{n}" for n in ("LEASE_SECONDS", "SCHEDULER_INTERVAL_SECONDS")}
    problems += [f".env.example: {name} is missing" for name in sorted(real - described - internal)]
    for path in tracked("*.md"):
        unknown = set(SETTING.findall(path.read_text())) - real - compose
        problems += [
            f"{path.relative_to(ROOT)}: {name} is not a setting"
            for name in sorted(unknown)
            if not name.startswith("OPENTEAMMATE_TEST_") and path.name != "CHANGELOG.md"
        ]
    return problems


def tracked(pattern: str) -> list[Path]:
    names = subprocess.run(  # noqa: S603 - fixed commands
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", pattern],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [ROOT / name for name in names]


def main() -> int:
    problems = settings_out_of_step()
    for path in tracked("*.md"):
        problems += broken_links(path)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
