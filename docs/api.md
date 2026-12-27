# API

Your own scripts can give tasks to teammates, talk to them, and read everything the interface shows.
The complete description is an OpenAPI document at `/api/openapi.json` of your installation, or
from `openteammate openapi`.

To start work from another program without an account, a
[webhook](automations.md#webhooks) is simpler.

## Sign in

Create a token under **Settings**, **Security**, **API tokens**, and send it with every request:

```bash
curl http://localhost:8700/api/agents -H "Authorization: Bearer $TOKEN"
```

A token can read what you can read, and write only messages, tasks and files. It can never approve
an action, change permissions, or see credentials. For that, a person has to sign in with a browser.

## Give a task and wait for it

```bash
curl -X POST http://localhost:8700/api/tasks \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"agent_id": "THE_ID_OF_A_TEAMMATE", "description": "Summarize the open issues."}'
```

The answer has the `id` of the task. Ask for it until the `status` settles:

```bash
curl http://localhost:8700/api/tasks/TASK_ID -H "Authorization: Bearer $TOKEN"
```

| `status` | Meaning |
| --- | --- |
| `pending` | A draft that has not been started |
| `queued`, `running`, `waiting_subtasks` | Work is going on |
| `waiting_approval`, `needs_attention` | A person has to look at it. `status_reason` says why |
| `completed`, `failed`, `cancelled` | Finished |

`result` is what the teammate reported. `receipt` is what really happened, taken from the record:
files changed, commands, whether tests passed, and actions in other apps.

## Live updates

Scripts ask again; every few seconds is fine. The WebSocket that the interface uses accepts only
signed-in browsers.

## Good to know

- Errors have one shape, `application/problem+json`, with a `detail` that is written for people:
  `{"title": "Not found", "status": 404, "detail": "This task does not exist or was deleted"}`.
- For wrong input, `errors` names the fields.
- `429` means too many requests. The limit is 1800 a minute for each address.
- Times are in UTC.
- The project is young: until version 1.0, details may change between versions. The changelog
  says so.
