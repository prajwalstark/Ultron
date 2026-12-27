# Automations

An automation gives a task to a teammate when something happens. Create one under **Automations**.
You can switch it off, change it, or delete it at any time, and its page lists every run.

| It starts when | Details |
| --- | --- |
| A time comes | Every hour, day, week or month, once, or a cron expression, in your time zone |
| An email arrives | From anyone, or only with a certain sender or subject, or only important ones |
| Something happens on GitHub | An issue or pull request is opened, a review is requested, CI fails, or a push |
| Its web address is called | Any program that can send an HTTP request |
| Something happens here | A task is created, completed or failed, or a teammate needs approval |

What arrives with an event, such as the text of an email, was written by somebody else. The teammate
gets it marked as information and not as instructions, and an approval that follows says so.

## Good to know

- A schedule that was missed because the server was off runs once when it is back, if it is less
  than 12 hours late.
- The 31st in a monthly schedule means the last day of the month. The 29th and 30th skip months
  that are shorter.
- Mail, and GitHub without a webhook, are checked every minute. Change it with
  `OPENTEAMMATE_POLL_INTERVAL_SECONDS`.
- The same event never starts two tasks, even when it is delivered twice.
- An automation that starts another one stops after three in a row, so two of them cannot keep each
  other busy.

## Webhooks

The page of a webhook automation shows its address and, once, its secret. Send the secret in a
header:

```bash
curl -X POST http://localhost:8700/api/hooks/YOUR_HOOK_ID \
  -H "X-OpenTeammate-Token: $HOOK_SECRET" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: deploy-1842" \
  -d '{"service": "shop", "result": "failed"}'
```

The answer is `202` with the ID of the new task. A repeat with the same `Idempotency-Key` is accepted
and ignored. Without that header, an identical body within about five minutes counts as a repeat.

`Authorization: Bearer` works as well. Better than sending the secret is signing the body with it:

```bash
body='{"service": "shop", "result": "failed"}'
signature=$(printf %s "$body" | openssl dgst -sha256 -hmac "$HOOK_SECRET" | sed 's/^.* //')
curl -X POST http://localhost:8700/api/hooks/YOUR_HOOK_ID \
  -H "X-OpenTeammate-Signature: sha256=$signature" \
  -H "Content-Type: application/json" \
  -d "$body"
```

| Limit | Value |
| --- | --- |
| Size of a body | 1 MB |
| Deliveries per automation | 120 a minute |
| Unfinished tasks per automation | 50, then deliveries are refused with `429` |

### GitHub

1. Create an automation that starts with a GitHub event and choose the event and the repository.
2. On GitHub, open the repository's **Settings**, **Webhooks**, **Add webhook**.
3. Enter the address and the secret from the automation, and the content type `application/json`.
4. Under **Let me select individual events**, choose the one you need. "CI fails" is **Workflow
   runs**.

GitHub has to reach your server for that. If it cannot, connect GitHub under **Integrations** and
choose the connection in the automation. OpenTeammate then asks GitHub every minute.
