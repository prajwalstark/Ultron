"""A real MCP server for the tests. Run as a script it speaks stdio."""

import os
import sys

from mcp.server import MCPServer

server = MCPServer("notes")


@server.tool()
def add_note(text: str) -> str:
    """Save a note."""
    return f"saved: {text}"


@server.tool()
def show_env(name: str) -> str:
    """Show one environment variable."""
    return os.environ.get(name, "(not set)")


@server.tool()
def fail() -> str:
    """Always fails."""
    raise ValueError("the disk is full")


if __name__ == "__main__":
    print("notes server ready", file=sys.stderr, flush=True)
    server.run()
