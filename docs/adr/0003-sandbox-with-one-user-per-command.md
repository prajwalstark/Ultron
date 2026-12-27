# 3. A sandbox container that gives each command its own user

Date: 2026-12-26. Status: accepted.

## Context

Teammates run commands that a model wrote, in repositories that may be hostile. In Docker Compose the
application is itself in a container, and it holds credentials.

## Decision

A second container runs the commands. It has no network, no credentials, a read-only system and only
the workspaces mounted. The application talks to it through a Unix socket in a shared volume.

Each command runs as a user ID of its own from a range of 64. The runner hands the workspace of the
task over to that user, follows no links while doing so, takes it back afterwards, ends every process
of the user, and removes what it left in shared folders. At its start the runner tests that this
isolation works, and refuses to serve if it does not.

Without Docker Compose, OpenTeammate uses bubblewrap or one Docker container per command. If nothing
works, commands are refused.

## Consequences

- One task cannot read or disturb another one, although they share a container.
- The runner needs root inside its container, with only the capabilities to change owners and users
  and to end processes. It is one file, uses only the standard library, and parses one line of JSON.
- `npm install` and similar do not work by default. The network can be switched on.
- Containers share the kernel with the host.

## Rejected

- **The Docker socket inside the application**: whoever controls the application then controls the
  host.
- **bubblewrap inside the container**: it needs user namespaces, which Docker's default profile and
  Ubuntu 24.04 block. Loosening both would weaken more than it adds.
- **A runner on a TCP port with a token**: needs a network between the two, and a secret to lose.
- **gVisor or Firecracker**: stronger, and not something most people can install at home. Whoever has
  gVisor could try it as the runtime of the `sandbox` service; we have not tested that.
