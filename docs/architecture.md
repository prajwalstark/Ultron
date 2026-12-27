# Architecture

OpenTeammate is one Python application with a web interface, a database, and a sandbox for
commands. There is no queue server, no vector database and no service of ours behind it.

- [The parts](#the-parts)
- [Life of a task](#life-of-a-task)
- [One step of a run](#one-step-of-a-run)
- [Approvals](#approvals)
- [Working together](#working-together)
- [Memory](#memory)
- [Data](#data)
- [Where to find things](#where-to-find-things)

## The parts

```mermaid
flowchart LR
  person([You, in a browser])
  outside([Mail, GitHub, Slack, webhooks])

  subgraph app [Application]
    api[API and live updates]
    worker[Worker]
    clock[Scheduler and pollers]
  end

  subgraph trusted [Data, reachable only by the application]
    db[(Database)]
    files[(Uploads, memory, repositories)]
  end

  subgraph sandbox [Sandbox, no network and no credentials]
    commands[Commands of teammates]
  end

  models[Model server, such as Ollama]
  tools[Integrations, MCP servers, web]

  person <-->|session cookie| api
  outside -->|secret or signature| api
  api --> db
  clock --> db
  worker <--> db
  worker --> files
  worker -->|prompt without credentials| models
  worker -->|after the policy allows it| tools
  worker -->|private socket| commands
```

The API answers browsers and never waits for a model. The worker carries out tasks. By default both
live in one process; `openteammate worker` starts more workers for the same database, and Redis then
carries live updates between them. Redis holds hints only: everything that matters is in the
database, so a lost message costs a refresh and nothing else.

## Life of a task

Everything a teammate does is a task, a chat reply included. The queue is the `tasks` table.

```mermaid
stateDiagram-v2
  [*] --> pending: draft
  [*] --> queued: created
  pending --> queued: started
  queued --> running: a worker claims it
  running --> queued: retry later, or the worker stopped
  running --> waiting_approval: an action needs you
  waiting_approval --> queued: approved, changed or rejected
  running --> waiting_subtasks: handed over to teammates
  waiting_subtasks --> queued: they are done
  running --> needs_attention: a question, or it cannot go on
  needs_attention --> queued: answered or resumed
  running --> completed
  running --> failed
  queued --> cancelled: stopped
  running --> cancelled: stopped
  completed --> [*]
  failed --> [*]
  cancelled --> [*]
```

A worker claims a task with a lease of 45 seconds and renews it while it works. If the worker
disappears, the lease ends and another worker continues. A task that takes its worker down three
times is stopped and shown to you, so one bad task cannot keep the system crashing.

## One step of a run

A run keeps nothing in memory that it needs later. The transcript and every tool call are saved
before the next step starts, so a run can stop at any point and continue on another worker.

```mermaid
sequenceDiagram
  participant W as Worker
  participant D as Database
  participant M as Model
  participant P as Policy
  participant T as Tool
  W->>D: load transcript and open calls
  W->>M: conversation and the tools this teammate may use
  M-->>W: text and tool calls
  W->>D: save both
  loop each call
    W->>P: risk of the tool, permission level, your grants
    alt allowed
      W->>D: mark as running
      W->>T: carry out
      T-->>W: result, fenced as untrusted when it comes from outside
      W->>D: save the result
    else needs you
      W->>D: save the request, release the task
    else refused
      W->>D: save the refusal, the model is told
    end
  end
```

If a worker dies between "running" and "save the result", nobody knows whether the action happened.
Reading is simply repeated. Anything that reaches outside is not: the teammate is told that the
outcome is unknown and has to check first.

A run ends when the teammate reports back with one of three outcomes: completed, blocked or failed.
"Completed" is checked against the record. Open steps in the plan, a failed last test run, or
actions that never worked send the teammate back. The task page then shows the report next to what
actually happened, which is taken from the tool calls and not from the report.

## Approvals

Each tool has a reach, and each teammate a permission level. Together they decide, and nothing that
a model writes takes part in the decision ([runtime/policy.py](../backend/openteammate/runtime/policy.py)).

| Reach | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Internal: plan, notes, report | allowed | allowed | allowed |
| Reads | allowed | allowed | allowed |
| Workspace: files and commands of the task | refused | allowed | allowed |
| Changes something in an app | refused | asks | allowed |
| Sends to other people, or publishes | refused | asks | asks, unless you allowed this action |
| Permanent: deletes, or cannot be undone | refused | asks | asks, always |

You approve the exact call with its values, not a description of it. You can change the values
first; the changed call is what runs, and the teammate is told what you changed.

## Working together

A teammate with that right can hand parts of a task to others. Each part is a task of its own, with
its own conversation, workspace and history. The first teammate waits without using a model, then
gets all results and continues. Three limits keep this from growing out of hand:

- Two levels: a part can be split once more, and no further.
- 12 parts in total under one task.
- A part never has more permission than the task it came from.

If a part fails, the others go on, and the teammate who asked decides what to do about it.

## Memory

Memory is four kinds of Markdown files that you can read and edit.

| File | Holds | Written by |
| --- | --- | --- |
| `SOUL.md` | Who a teammate is | You |
| `MEMORY.md` | What a teammate learned | The teammate, and you |
| `USER.md` | What all teammates know about you | Teammates, and you |
| `PROJECT.md` | What matters in a project | Teammates, and you |

They are part of the prompt, up to a limit. Anything that looks like a password or key is refused.
Each write takes a lock and each edit names the version it started from, so nobody overwrites
somebody else's note unseen.

## Data

```mermaid
erDiagram
  users ||--o{ agents : has
  users ||--o{ conversations : has
  users ||--o{ connections : has
  users ||--o{ automations : has
  conversations ||--o{ messages : contains
  agents ||--o{ tasks : "works on"
  projects ||--o{ tasks : "gives code to"
  tasks ||--o{ tasks : "is split into"
  tasks ||--o{ run_messages : "is recorded in"
  tasks ||--o{ tool_calls : "is recorded in"
  tool_calls ||--o| approvals : "waits for"
  agents ||--o{ tool_grants : "may use"
  automations ||--o{ trigger_events : "was started by"
  trigger_events |o--o| tasks : starts
  mcp_servers ||--o{ mcp_tools : offers
```

SQLite is the default without Docker, PostgreSQL with it. Both run the same tests. Alembic updates
the schema at the start. Credentials are encrypted with AES-256-GCM, and each one is bound to its
row, so a copied value does not work elsewhere. The key is outside the database.

## Where to find things

| Path | Content |
| --- | --- |
| `backend/openteammate/runtime/` | The run, its policy, prompt, receipt, and the worker |
| `backend/openteammate/tools/` | Built-in tools and how a teammate's tools are put together |
| `backend/openteammate/llm/` | Model servers, and the text format for models without tool calls |
| `backend/openteammate/integrations/` | One file per vendor, OAuth, and custom tools |
| `backend/openteammate/mcp_client/` | MCP servers |
| `backend/openteammate/triggers/` | Schedules, polling, webhooks, and events inside the app |
| `backend/openteammate/sandbox/` | The four ways to isolate commands |
| `backend/openteammate/security/` | Passwords, credentials, rate limits, and outgoing addresses |
| `backend/openteammate/api/` | HTTP and WebSocket |
| `frontend/src/` | The interface, in React; `api/types.ts` is generated from the API |

Decisions and their reasons are in [adr](adr/).
