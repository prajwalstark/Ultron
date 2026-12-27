# Contributing

Thank you for helping. Please open an issue before a large change, so we can agree on the direction.
For a security problem, follow [SECURITY.md](SECURITY.md) instead.

## Set up

You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), Node.js 22 or newer, git, and
Docker for some of the checks.

```bash
cd backend && uv sync --all-extras
```

```bash
npm --prefix frontend ci
```

Run the server and the interface, each in its own terminal. The interface reloads when you change
it, and passes requests on to the server.

```bash
cd backend && OPENTEAMMATE_DATA_DIR=.data OPENTEAMMATE_ALLOWED_ORIGINS=http://localhost:5173 uv run openteammate serve
```

```bash
npm --prefix frontend run dev
```

## Test

| | Command |
| --- | --- |
| Backend | `cd backend && uv run pytest -n auto` |
| Backend on PostgreSQL and Redis | the same with `OPENTEAMMATE_TEST_DATABASE_URL` and `OPENTEAMMATE_TEST_REDIS_URL` |
| Interface | `npm --prefix frontend test` |
| In a real browser | `npm --prefix frontend run e2e` |
| Lint, types, security, documentation | `scripts/check.sh` |
| The whole installation | `python3 scripts/smoke.py` |

No test needs a model or an account. A small server plays the model and answers from a script, so
the real runtime runs and results are always the same.

CI runs all of this. A change needs a test that fails without it.

## Rules of the house

- **The model never decides about permission.** A new tool gets the reach that fits its worst use. If
  in doubt, take the stricter one.
- **Text from outside is fenced.** A tool that returns it sets `untrusted=True`.
- **No credential in a log, an error, a prompt or an answer to the browser.**
- **Every button does something**, and every error says what helps.
- The interface stays usable with a keyboard and a screen reader, on a phone, in both themes.
- Documentation, [CHANGELOG.md](CHANGELOG.md) and code change together. Two files are generated:
  `scripts/generate_api_types.py` writes the types of the interface, and `scripts/generate_docs.py`
  writes the page about integrations.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org).

## Where to start

[docs/architecture.md](docs/architecture.md) explains the parts. To add an app, look at
`backend/openteammate/integrations/work.py`: a provider is a description, its ways to connect, and a
function per action. `tests/test_integrations.py` checks that it is complete.
