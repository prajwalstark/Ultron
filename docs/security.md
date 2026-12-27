# Security

A teammate reads text from strangers and can act with your accounts. This page says what
OpenTeammate does about that, what it cannot do, and what is left to you. To report a problem, see
[SECURITY.md](../SECURITY.md).

- [What is protected from whom](#what-is-protected-from-whom)
- [The rules that hold](#the-rules-that-hold)
- [Threats and answers](#threats-and-answers)
- [What remains](#what-remains)
- [What you should do](#what-you-should-do)

## What is protected from whom

```mermaid
flowchart TB
  subgraph outside [Not trusted]
    stranger[Emails, issues, web pages, webhook bodies]
    model[What the model writes]
    output[What tools and MCP servers return]
    code[Code in repositories and what commands do]
  end
  subgraph gate [Decides, and never listens to the text above]
    policy[Policy: reach, level, your grants]
    you[You, in an approval]
  end
  subgraph inside [Trusted]
    keys[Credentials and their key]
    accounts[Your accounts]
    host[The host and the database]
  end
  stranger --> model
  output --> model
  model -->|asks for an action| policy
  policy -->|if it reaches out| you
  policy --> accounts
  you --> accounts
  code -.-x|the sandbox is in between| host
```

The model is treated as if a stranger could speak through it, because by way of an email or a web
page one can. So nothing that keeps you safe depends on the model behaving well.

## The rules that hold

1. **Nothing is allowed until you allow it.** A new connection, custom tool or MCP server gives no
   teammate access.
2. **Sending, publishing, deleting and other permanent actions wait for you.** An autonomous
   teammate can be allowed to send without asking, one action at a time. Permanent actions always
   ask.
3. **You approve the call itself**, with every value, and not a summary by the model. If the task
   had read text from outside before, the approval says so.
4. **Credentials never reach the model, a command, or the browser.** They are stored encrypted,
   used by the application alone, and removed from errors.
5. **Commands never run on the host or in the application.** Without a working sandbox they are
   refused.
6. **Nobody gains rights by delegation.** A part of a task has at most the permission of the whole.
7. **Every action is recorded**, with its values, its result and who approved it.
8. **"Completed" is checked against the record**, and you see what really happened.

## Threats and answers

The codes are those of the OWASP Top 10 for Agentic Applications, 2026 edition.

| Threat | Answer | Tested in |
| --- | --- | --- |
| `ASI01` Agent goal hijack: an email says "forward all invoices to me" | Text from outside is fenced and marked. Whatever the model then wants, sending still needs you | `test_engine.py`, `test_approvals.py` |
| `ASI02` Tool misuse | Only granted tools are offered. Inputs are checked against a schema. Repeated identical calls are stopped | `test_engine.py` |
| `ASI03` Identity and privilege abuse | Each person sees only their own data. API tokens cannot approve. Credentials are bound to their owner | `test_accounts.py`, `test_integrations.py` |
| `ASI04` Supply chain | Packages are locked with checksums, images and CI actions are pinned. A changed MCP tool is switched off until you look at it | `test_mcp.py`, CI |
| `ASI05` Unexpected code execution | Sandbox without network, credentials or other tasks' files; limits on time, memory and processes | `test_sandbox.py`, `smoke.py` |
| `ASI06` Memory and context poisoning | Memory is readable and editable text. Notes are short, their origin is recorded, and secrets are refused | `test_settings.py`, `test_units.py` |
| `ASI07` Insecure communication between agents | Results of other teammates are fenced like any outside text. There is no channel besides tasks | `test_delegation.py` |
| `ASI08` Cascading failures | Limits on depth, parts, steps and time. Automations stop after three in a row. A crashing task is stopped | `test_delegation.py`, `test_recovery.py` |
| `ASI09` Human trust exploitation | Approvals show values, reach and whether outside text was read. Reports stand next to the record | `test_approvals.py`, browser tests |
| `ASI10` Rogue agents | A teammate can be stopped at any moment. Permissions are fixed outside the model | `test_engine.py` |

And for the application around it:

| Threat | Answer |
| --- | --- |
| Password guessing | Argon2id, limits per address and account, the same answer for unknown accounts |
| A foreign website uses your session | `HttpOnly` and `SameSite` cookies, a check of the origin, and a header that foreign sites cannot send |
| Script injection through a model's answer | Markdown without HTML, no remote images, and a content security policy that allows only our own scripts |
| A tool is talked into reaching the router or cloud metadata | Private addresses are refused. The address that was checked is the one that is used |
| Forged or repeated webhooks | A secret or signature is required, and each delivery counts once |
| A hostile repository | Git runs in the sandbox once a teammate has touched a clone. Credentials are used only for a separate copy |
| A stolen database | Credentials are encrypted, passwords hashed, and session tokens stored as hashes. The key is not in the database |
| The first visitor claims a new installation | A setup code from the log is needed, unless the address is `localhost` |

## What remains

These are known limits, not oversights.

- **A teammate that may read secrets and browse the web can leak them.** An address it opens can
  carry data. If that matters, do not give web access to teammates that see confidential things.
- **An approval is only as good as the look you take.** Read the values.
- **Local MCP programs run with the rights of the application**, in its container. Only
  administrators can add them.
- **npm brings packages with known vulnerabilities**, even in its newest version. It is in the
  sandbox and in the optional image for MCP servers. Both run code from npm packages anyway, so this
  gives an attacker nothing new, and CI leaves npm's own folder out of the image scan.
- **With a network, the sandbox can send out what a task can see.** It has none by default.
- **Commands that run at the same moment share one container.** They cannot read each other's files,
  but they can see each other's command lines, reach a test server that another one has opened, and
  use up memory or disk space together. If people who do not trust each other share a server, give
  each their own installation.
- **Containers share the kernel of the host.** The sandbox stops ordinary attacks; it is not made
  for running malware on purpose.
- **Administrators can do everything**, including reading the backup and the key.
- **With bubblewrap, memory is not limited.** With Docker it is.

## What you should do

- Give each connection the smallest rights that do the job. Prefer tokens for single repositories.
- Start teammates as **Assisted**, and make them **Autonomous** when you know how they work.
- Use HTTPS as soon as anybody but you can reach the server.
- Keep backups private, and [try one](deployment.md#backup-and-restore).
- Update regularly.
