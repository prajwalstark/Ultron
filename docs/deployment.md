# Running it

- [What runs](#what-runs)
- [Updates](#updates)
- [Backup and restore](#backup-and-restore)
- [Your own address, with HTTPS](#your-own-address-with-https)
- [The sandbox](#the-sandbox)
- [More workers](#more-workers)
- [Without Docker](#without-docker)
- [Looking after it](#looking-after-it)

## What runs

`./install.sh` builds two images, writes `.env`, and starts these containers.

| Service | What it does | Profile |
| --- | --- | --- |
| `app` | API, web interface, scheduler and worker | always |
| `sandbox` | Commands of teammates, without a network | always |
| `db` | PostgreSQL | always |
| `ollama` | Local models | `ollama` |
| `search` | Web search with SearXNG | `search` |
| `worker`, `redis` | More workers | `workers` |

Profiles are switched on in `.env` under `COMPOSE_PROFILES`. All settings are explained in
[.env.example](../.env.example).

A machine with 2 CPU cores and 4 GB of memory is enough without local models. For those, see
[Models](models.md#which-size).

## Updates

```bash
git pull
```

```bash
./install.sh
```

The database is updated at the start. Make a [backup](#backup-and-restore) first, because an older
version cannot read a newer database.

## Backup and restore

A backup is one file with the database, uploads, memory and the key to stored credentials. **Whoever
has the file can use your connected accounts**, so keep it somewhere private. It can be made while
everything runs.

```bash
docker compose exec app openteammate backup /data/openteammate.tar.gz
```

```bash
docker compose cp app:/data/openteammate.tar.gz . && docker compose exec app rm /data/openteammate.tar.gz
```

To restore it, here or on another machine:

```bash
docker compose cp openteammate.tar.gz app:/data/openteammate.tar.gz
```

```bash
docker compose stop app
```

```bash
docker compose run --rm --no-deps app restore /data/openteammate.tar.gz
```

```bash
docker compose up -d --wait
```

With the profile `workers`, stop `worker` as well. The files that were there before are kept in the
data folder under `before-restore-…`; the previous database is not, so make a backup of it if you
may need it. Not in a backup: working folders of tasks, downloaded models, and `.env`.

If you set `OPENTEAMMATE_SECRET_KEY` yourself, the key is not in the file, and you have to keep it
separately.

A backup that was never restored is only a hope. CI restores one on every change
([scripts/smoke.py](../scripts/smoke.py)); try yours once too.

## Your own address, with HTTPS

Out of the box only this computer can open the app. To use it from a phone or with others, put a
web server with a certificate in front. This is a complete configuration for
[Caddy](https://caddyserver.com), which gets the certificate by itself:

```
team.example.com {
    reverse_proxy 127.0.0.1:8700
}
```

Tell OpenTeammate its address and which proxy to believe:

```bash
./install.sh --url https://team.example.com
```

```
# .env
OPENTEAMMATE_TRUSTED_PROXIES=172.16.0.0/12
```

That range is Docker's own network, where requests from the machine appear to come from. Then run
`./install.sh` again. Before the first account exists, an installation with a public address asks
for a setup code, which the installer prints and the log shows.

Leave `OPENTEAMMATE_BIND` at `127.0.0.1` when the web server runs on the same machine. Opening the
port to a network without HTTPS would send passwords in the clear.

An alternative without an open port is a private network such as WireGuard or Tailscale.

### On a phone

Open the address in the browser and choose **Add to home screen**. Installing and notifications need
HTTPS. Notifications arrive while the app is open or in the background; when the system closes it,
they stop.

## The sandbox

Commands that teammates run never touch the app or the host. With Docker Compose they run in the
`sandbox` container, which has no network, no credentials and a read-only system. Every command
gets a user of its own, so it cannot read the files of another task.

| To | Do |
| --- | --- |
| Install more tools | Add them to [deploy/sandbox/Dockerfile](../deploy/sandbox/Dockerfile) and run `./install.sh` |
| Give it more memory | Set `OPENTEAMMATE_SANDBOX_MEMORY=4g` |
| Let commands use the network | Set `OPENTEAMMATE_SANDBOX_NETWORK_MODE=bridge` |

With a network, `npm install` and `pip install` work. The price is that a command can then send the
files of its task anywhere, so decide it with the projects in mind that your teammates work on.

## More workers

One process runs 4 tasks at a time, which is more than most local models can serve. For more, add
the profile and Redis, which carries live updates between processes:

```
# .env
COMPOSE_PROFILES=ollama,workers
OPENTEAMMATE_REDIS_URL=redis://redis:6379/0
```

```bash
docker compose up -d --wait --scale worker=3
```

Workers claim tasks from the database. If one disappears, another one continues its tasks after 45
seconds, from the last saved step.

## Without Docker

You need Python 3.12 or newer with [uv](https://docs.astral.sh/uv/), Node.js 22 or newer, and git.
Linux, macOS and WSL work; Windows itself does not.

```bash
npm --prefix frontend ci && npm --prefix frontend run build
```

```bash
cd backend && uv sync --frozen --no-dev && uv run --no-sync openteammate serve
```

Open <http://localhost:8700>. The data goes to `~/.openteammate`, with SQLite as the database.
Settings are read from `.env` in the current or the top folder.

For PostgreSQL in place of SQLite, set `OPENTEAMMATE_DATABASE_URL` and add `--extra postgres` to
`uv sync`. Backups then need `pg_dump` in the version of the server or newer.

For commands, OpenTeammate takes the first of these that works, and otherwise switches commands off:

1. **bubblewrap** on Linux: `sudo apt install bubblewrap`. Ubuntu 24.04 and newer block it at first;
   Settings, System shows the reason.
2. **Docker**: `docker build -t openteammate-sandbox -f deploy/sandbox/Dockerfile .`

## Looking after it

| Question | Answer |
| --- | --- |
| Is it alive? | `GET /api/health`; with the database: `GET /api/ready` |
| What is it doing? | `docker compose logs -f app`. One JSON object per line, without message contents or keys |
| Someone forgot their password | `docker compose exec app openteammate reset-password name@example.com` |
| A key may have leaked | Stop the app, then `docker compose run --rm --no-deps app rotate-key`. Also renew the keys at the apps themselves |
| How full is the disk? | `docker system df -v`. Working folders of finished tasks go after 14 days |
