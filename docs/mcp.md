# MCP servers

The [Model Context Protocol](https://modelcontextprotocol.io) lets other programs offer tools.
OpenTeammate connects to them as a client. Add servers under **MCP servers**.

## Add a server

**At a web address** is for servers that run somewhere else.

| Field | Example |
| --- | --- |
| Address | `https://mcp.example.com/mcp` |
| Headers | `Authorization` with the value `Bearer YOUR_KEY` |

**On this computer** starts a program next to OpenTeammate. Only administrators can add one, because
the program runs with the rights of the app and not in the sandbox. Use programs you trust.

| Server | Command | Arguments, one per line |
| --- | --- | --- |
| Time zones | `uvx` | `mcp-server-time` |
| Web pages | `uvx` | `mcp-server-fetch` |
| A folder of yours | `npx` | `-y`, `@modelcontextprotocol/server-filesystem`, `/data/shared` |
| Every kind of tool, for trying out | `npx` | `-y`, `@modelcontextprotocol/server-everything` |

The normal Docker image has neither `npx` nor `uvx`. Add them with `./install.sh --mcp`. Paths are
paths inside the container. To share a folder of your computer, mount it with a
`compose.override.yaml`:

```yaml
services:
  app:
    volumes:
      - /home/me/shared:/data/shared
```

Pin a version, for example `mcp-server-time==1.2.3` or `package@1.2.3`, so that an update cannot
change what the program does without you noticing.

## Give the tools to a teammate

1. Open the server. **Test connection** lists its tools with their descriptions.
2. Check the **Reach** of each tool. It decides whether a teammate has to ask you first. OpenTeammate
   does not rely on what a server says about its own tools, so every new tool starts as **Sends**,
   which needs your approval. If you know that a tool only looks at data, set it to **Reads**. If it
   deletes something, set it to **Permanent**.
3. Allow the tools for a teammate, here or under the teammate's **Permissions**.

If a server later changes the description or the input of a tool, the tool is switched off until you
have looked at it again.

## When something goes wrong

Each server has a log with its calls and, for local programs, what they printed. The usual causes:

| Message | Cause |
| --- | --- |
| The program was not found | `npx` or `uvx` is missing. Run `./install.sh --mcp`. |
| Connection closed at once | The program stopped. Its last output is in the log, often a missing key. |
| 401 or 403 | The header with the key is missing or wrong. |
| Private and reserved addresses | Only administrators can add servers on the local network. |
