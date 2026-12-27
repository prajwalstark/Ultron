# 5. Integrations talk to each app directly

Date: 2026-12-26. Status: accepted.

## Context

Brokers such as Composio offer hundreds of integrations at once. They also hold the credentials of
their users, cost money beyond a free allowance, and stop working when their service does.

## Decision

The 13 most needed apps are integrated natively, each with few and well described actions. Everything
else is reached through custom HTTP tools and MCP servers, which also covers anybody who wants to use
a broker. OAuth uses an application that the user registers, with steps shown next to the form.

## Consequences

- Credentials stay on the user's machine, and nothing here needs a subscription.
- Setting up Google or Microsoft takes some minutes, once. That is the honest price of no broker.
- We have to follow changes in 13 interfaces. Each action has a test of the request it sends, but
  only accounts of real users show when a vendor changes something.

## Rejected

- **A broker by default**: against the purpose of this project.
- **Our own registered OAuth applications**: their secret would have to be published with the code,
  and one abuse would block everybody.
