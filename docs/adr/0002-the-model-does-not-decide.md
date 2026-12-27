# 2. Permission is decided without the model

Date: 2026-12-26. Status: accepted.

## Context

Teammates read text that strangers wrote. No prompt reliably stops a model from following
instructions hidden in such text.

## Decision

Each tool has a fixed reach: internal, read, workspace, write, send or destructive. Each teammate has
a level: read only, assisted or autonomous. A small function maps the two, and what the user granted,
to allow, ask or deny ([policy.py](../../backend/openteammate/runtime/policy.py)). Nothing that a
model writes is an input to it.

Approval is for the resolved call with its values. It is stored, checked again right before the call
runs, and used once. Destructive calls always ask, whatever the level. API tokens cannot approve,
because an approval should mean that a person looked.

## Consequences

- An injected instruction can make a model ask for something harmful. It cannot make it happen.
- Autonomy has a price: even an autonomous teammate waits before deleting something.
- A wrong reach is a security problem. Reaches of our own tools are reviewed like code, and tools of
  MCP servers start as "send", whatever the server says about them.

## Rejected

- **Asking a second model whether a call is safe**: it reads the same hostile text.
- **Rules in the prompt only**: useful as help, worthless as a limit.
- **Remembering "always allow" from an approval**: too easy to give away in passing. It is a separate
  setting, per action, and not available for destructive ones.
