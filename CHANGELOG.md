# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

### Added

- Durable agent runtime: resumable runs, leases, retries, approvals, delegation and crash recovery.
- Model adapters for Ollama and any OpenAI-compatible server.
- Sandboxed command execution with bubblewrap, Docker, or a separate container without a network, in
  which every command runs as a user of its own.
- Thirteen native integrations, custom REST tools and an MCP client.
- Schedules, email and GitHub polling, and internal triggers.
- HTTP API with sessions, API tokens, rate limits, problem details and an OpenAPI document.
- Live updates over a WebSocket, with optional Redis when workers run separately.
- `openteammate` command line: serve, worker, migrate, backup, restore, key rotation, password reset.
- Browsing and downloading the files a task produced.
- Web interface for every part of the app: overview, chat with groups, mentions, files and live
  answers, teammates with seven ready-made roles, tasks, approvals, automations, integrations, custom
  tools, MCP servers, activity and settings. It has light and dark themes, works on phones, can be
  installed, and is checked against WCAG 2.2 AA. Its types are generated from the API document.
- Browser tests that run the real server with a scripted model, and unit tests for the interface.
- Memory files carry a version, so an edit cannot overwrite a note that a teammate added meanwhile.
- Test suite that drives the real runtime against scripted model servers, on SQLite and PostgreSQL.
- Installation with one command: Docker images for the application and the sandbox, a Compose file
  with Ollama, web search and more workers as options, and `install.sh`, which can be run again to
  update.
- Documentation: installation, models, integrations, MCP servers, automations, running it, security,
  the API, architecture and the decisions behind it. The page about integrations is generated.
- CI: lint, types, tests on both databases, browser tests, secret and dependency scans, checks of
  links and diagrams, and an installation from nothing that attacks the sandbox and restores a backup.
- License: Apache 2.0.

### Fixed

- A named pipe left in a workspace by a command could block the server for good when a teammate wrote
  to it, and folders that a command had made read-only were never deleted.
- The last words of a reply that was stopped could be missing until the page was loaded again, and a
  worker that had lost its task could overwrite the finished reply.
- On PostgreSQL, one binary character in the output of a command, a model's answer or a message made
  saving it fail, so the task was repeated for nothing. Such characters are now replaced.
- On PostgreSQL, a task that waits for two subtasks went on only after a pause when both ended at the
  same moment, and stopping a task that had just finished could hide its result.
- An answer that was stopped at the moment it was being saved could lose its text.
- An MCP server that lists its tools without an end, or lists one twice, could block the refresh or make
  it fail every time, and the log of a local server could grow without a limit.
- A malformed GitHub event caused a server error instead of a clear refusal.
- Two requests that saved the same name at the same moment gave one of them a server error on
  PostgreSQL.
- With reduced motion, text could keep the color of the old theme for a moment after a change.
- The server did not start wherever it found bubblewrap, and the installer reported a failure with the
  profile `workers`, because a worker had no health check. `openteammate worker --alive-file` has one.
- A task counted as completed although its only outside action had failed. The teammate now has to do
  it, say that it is blocked, or explain in its report what did not work.
- Notes that several workers saved at the same moment could overwrite each other.
- Requests for approval of custom tools showed raw data instead of a sentence.
- Tool calls from the last allowed step ran but were lost when a run reached its step limit.
- A custom tool that returned a `status` field crashed the run.
- One failed chat reply stopped a conversation from ever being summarized.
- A one-time schedule kept showing a next run after it had fired.
- Remote MCP servers added by members now connect to the address that was checked.
- Long Notion pages were cut off after 100 blocks.
- Saving a draft failed on mailboxes without a Drafts folder.
- A damaged backup file produced a stack trace instead of a clear message.
