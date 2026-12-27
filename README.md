# OpenTeammate

Last updated: 2026-12-27 04:38 PM CST

[![CI](https://github.com/prajwalstark/Ultron/actions/workflows/ci.yml/badge.svg)](https://github.com/prajwalstark/Ultron/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/prajwalstark/Ultron)](LICENSE)

**Your AI teammates. Your tools. Your infrastructure. No subscriptions required.**

OpenTeammate runs a small team of AI teammates on your own computer or server. You talk to them,
give them tasks, and connect them to your mail, calendar, code and chat. They plan, use tools, hand
work to each other, and stop to ask before anything leaves the house.

It works with local models through Ollama, so nothing has to be paid for and nothing you write has
to leave your machine.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img alt="The overview: two actions that wait for approval, a question from a teammate, and the team" src="docs/images/overview-light.png">
</picture>

## Contents

- [What it does](#what-it-does)
- [Install](#install)
- [First steps](#first-steps)
- [How it keeps you in control](#how-it-keeps-you-in-control)
- [Documentation](#documentation)
- [Everyday commands](#everyday-commands)
- [Troubleshooting](#troubleshooting)
- [Known limits](#known-limits)
- [Development](#development)
- [License](#license)

## What it does

- **Teammates** with a role, instructions, a model, permissions and a memory of their own. Seven
  roles are ready to use: software engineer, research assistant, email assistant, project manager,
  customer support agent, marketing assistant and personal assistant.
- **Chat** with one teammate or a group, with mentions, files, code and live answers. You can stop
  an answer and continue it later.
- **Tasks** that run by themselves, with a plan, retries, a timeline of every step, and a report.
  They continue after a restart.
- **Automations** that start work on a schedule, when an email arrives, when something happens on
  GitHub, or when a webhook is called.
- **Integrations** with Gmail, Outlook, any IMAP mailbox, Google Calendar, Slack, Microsoft Teams,
  Discord, Telegram, GitHub, GitLab, Jira, Linear and Notion. Other services work through custom
  HTTP tools and MCP servers.
- **Code work** in isolated copies of your repositories, with commands in a sandbox and the changes
  shown for review.
- **An approval inbox** that shows exactly what a teammate wants to do, and lets you change it first.

It runs in the browser, on phones too, in a light and a dark theme.

<sub>[↑ Back to contents](#contents)</sub>

## Install

You need [Docker](https://docs.docker.com/get-started/get-docker/) with Compose 2.24 or newer, on
Linux, macOS, or Windows with WSL. For a local model, plan for 8 GB of memory or more and about
10 GB of disk space.

```bash
git clone https://github.com/prajwalstark/Ultron.git openteammate && cd openteammate && ./install.sh --model qwen3:8b
```

This builds the application, starts it with a database, a sandbox and Ollama, and downloads the
model. The first time takes several minutes. When it is done, it prints the address, normally
<http://localhost:8700>.

| If you | Use |
| --- | --- |
| have less than 8 GB of memory for the model | `./install.sh --model qwen3:4b` |
| already run Ollama | `./install.sh --no-ollama`, see [Models](docs/models.md#an-ollama-that-you-already-run) |
| want teammates to search the web | `./install.sh --search` |
| want MCP servers that start with `npx` or `uvx` | `./install.sh --mcp` |
| want to run it without Docker | see [Running it](docs/deployment.md#without-docker) |

You can run the installer again at any time. It keeps your data and settings.

<sub>[↑ Back to contents](#contents)</sub>

## First steps

1. Open the address and create your account. It stays on your server.
2. Under **Settings**, **Models**, choose the model and press **Test this model**. The test tells you
   whether it can use tools.
3. Under **Teammates**, add one from a role.
4. Say hello in **Chat**, or press **New task** and describe a result you want.
5. Connect an app under **Integrations**. Then open the teammate's **Permissions** and choose what
   they may do with it.

<sub>[↑ Back to contents](#contents)</sub>

## How it keeps you in control

| | Read only | Assisted | Autonomous |
| --- | --- | --- | --- |
| Look things up | yes | yes | yes |
| Work in an isolated workspace | no | yes | yes |
| Change something in an app | no | asks you | yes |
| Send or publish | no | asks you | asks you, unless you allowed that action |
| Delete, or anything that cannot be undone | no | asks you | always asks you |

- New connections give nobody access until you choose.
- Credentials are encrypted, and neither the model nor the browser ever sees them.
- What arrives from outside, such as an email, is treated as information and never as an order.
- A task counts as completed only if the record agrees. You see the report next to what really
  happened.

[Security](docs/security.md) explains how, and what remains your job.

<sub>[↑ Back to contents](#contents)</sub>

## Documentation

| | |
| --- | --- |
| [Models](docs/models.md) | Ollama, llama.cpp and others, which size to choose, graphics cards |
| [Integrations](docs/integrations.md) | How to connect each app, step by step |
| [MCP servers](docs/mcp.md) | Examples, and how their tools are kept in check |
| [Automations](docs/automations.md) | Schedules, email, GitHub and webhooks |
| [Running it](docs/deployment.md) | HTTPS, updates, backups, more workers, without Docker |
| [Security](docs/security.md) | Threats, answers, and what remains |
| [API](docs/api.md) | Using OpenTeammate from your own programs |
| [Architecture](docs/architecture.md) | How it works inside, and [why](docs/adr/README.md) |

All settings are explained in [.env.example](.env.example).

<sub>[↑ Back to contents](#contents)</sub>

## Everyday commands

Run these in the folder of the installation.

| To | Command |
| --- | --- |
| See what it does | `docker compose logs -f app` |
| Stop it | `docker compose down` |
| Start it again | `docker compose up -d --wait` |
| Update it | `git pull && ./install.sh` |
| Make a backup | `docker compose exec app openteammate backup /data/openteammate.tar.gz`, see [Backup](docs/deployment.md#backup-and-restore) |
| Reset a password | `docker compose exec app openteammate reset-password you@example.com` |

`docker compose down --volumes` deletes **all data**, including the key to your credentials.

<sub>[↑ Back to contents](#contents)</sub>

## Troubleshooting

| What you see | What helps |
| --- | --- |
| "Docker is not running, or you may not use it" | Start Docker. On Linux, add yourself to the group `docker` and sign in again |
| "Not everything started" | `docker compose logs` names the reason, near the end |
| The port is taken | `./install.sh --port 8800` |
| A setup code is asked for | It is in the log: `docker compose logs app` and look for "Setup code" |
| No model is found | Download one under **Settings**, **Models**. For an Ollama outside Docker, see [Models](docs/models.md#an-ollama-that-you-already-run) |
| Answers are very slow | The model does not fit into the graphics memory. Take a smaller one, or a smaller **Context size** for the teammate |
| A teammate talks but does not act | Its model cannot use tools well. **Test this model** says so. Choose another one |
| A task needs you, without a request | Open it. It has a question, or it says what stopped it |
| Signing in to Google or another app fails | The redirect address there has to match exactly. The page of the app shows it. It follows from `OPENTEAMMATE_PUBLIC_URL` |
| Commands are switched off | **Settings**, **System** says why. With Docker Compose, look at `docker compose logs sandbox` |
| `npm install` fails in a task | The sandbox has no network. See [The sandbox](docs/deployment.md#the-sandbox) |

<sub>[↑ Back to contents](#contents)</sub>

## Known limits

- A teammate is as good as its model. Small local models lose track in long tasks, and make mistakes
  in short ones. OpenTeammate checks that the work in a report was really done, and not that it is
  right: in one of our tries, a small model wrote a program for the first ten prime numbers, ran it,
  and called it correct, but it printed only four. Look at results that matter.
- Images can be attached, but teammates cannot look at them yet.
- When a coding task is split, each part works on its own copy. Changes are not merged for you.
- Notifications reach a phone while the app is open or in the background, and not after the system
  has closed it.
- The requests to the 13 apps are tested against their documented interfaces. They have not been
  tried with real accounts by us, apart from a mailbox on a test server.
- It is made for one person or a small team that trusts each other's administrators. It is not a
  service for strangers.

<sub>[↑ Back to contents](#contents)</sub>

## Development

The backend is Python with FastAPI, the interface is React with TypeScript.
[CONTRIBUTING.md](CONTRIBUTING.md) says how to run and test it. Changes are listed in the
[changelog](CHANGELOG.md).

<sub>[↑ Back to contents](#contents)</sub>

## License

[Apache 2.0](LICENSE). You can use, change and share it, also at work.

OpenTeammate is an independent project. The names of other products belong to their owners, and none
of them endorses it.
