# 1. The queue is a table in the database

Date: 2026-12-26. Status: accepted.

## Context

A task can run for an hour, wait for a day until somebody approves an action, and has to survive a
restart. It must also run on a laptop without extra services.

## Decision

Tasks are rows. A worker claims one with a lease, renews the lease, and saves the transcript and
every tool call before the next step. Nothing that a run needs is only in memory. PostgreSQL uses an
advisory lock while claiming, SQLite its own write lock.

Redis is optional and carries hints between processes, such as "there is new work" and live text for
the browser. Losing a hint costs a short delay.

## Consequences

- A crash loses at most the step in progress. Another worker continues after 45 seconds.
- Creating a task and what caused it is one transaction, so neither exists without the other.
- Claiming is serialized. That is far from being the limit, because models are much slower.
- Every step is a write to the database.

## Rejected

- **Celery, RQ or Arq with Redis**: a second place for the truth, and a required service. Their unit
  is one function call, while a task here pauses, waits for people and continues.
- **Temporal**: solves exactly this, and needs a cluster of its own.
