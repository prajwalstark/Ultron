# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

### Added

- Durable agent runtime: resumable runs, leases, retries, approvals, delegation and crash recovery.
- Model adapters for Ollama and any OpenAI-compatible server.
- Sandboxed command execution with bubblewrap, Docker or a separate runner.
- Thirteen native integrations, custom REST tools and an MCP client.
- Schedules, email and GitHub polling, and internal triggers.
- HTTP API with sessions, API tokens, rate limits, problem details and an OpenAPI document.
- Live updates over a WebSocket, with optional Redis when workers run separately.
- `openteammate` command line: serve, worker, migrate, backup, restore, key rotation, password reset.
- Browsing and downloading the files a task produced.
- Web interface, in progress: sign-in and setup, overview, tasks, approvals and activity, with live
  updates, light and dark themes and phone layouts. Its types are generated from the API document.
- Test suite that drives the real runtime against scripted model servers, on SQLite and PostgreSQL.

### Fixed

- Tool calls from the last allowed step ran but were lost when a run reached its step limit.
- A custom tool that returned a `status` field crashed the run.
- One failed chat reply stopped a conversation from ever being summarized.
- A one-time schedule kept showing a next run after it had fired.
- Remote MCP servers added by members now connect to the address that was checked.
- Long Notion pages were cut off after 100 blocks.
- Saving a draft failed on mailboxes without a Drafts folder.
- A damaged backup file produced a stack trace instead of a clear message.
