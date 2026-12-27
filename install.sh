#!/usr/bin/env bash
# Installs or updates OpenTeammate with Docker Compose. Run it again after "git pull".
# Needs: Docker with Compose 2.24 or newer. Works with the bash 3.2 of macOS.
set -euo pipefail

usage() {
  cat <<'TEXT'
Usage: ./install.sh [options]

  --no-ollama      do not run Ollama in Docker; use one you have, or another provider
  --model NAME     also download this model into Ollama, for example qwen3:8b
  --search         also run SearXNG, so teammates can search the web
  --mcp            add Node.js and uv for MCP servers started with npx or uvx
  --url URL        the address people will use, for example https://team.example.com
  --port PORT      the port on this machine (8700)
  -h, --help       show this text

Your choices are kept in .env. Nothing outside this folder and Docker is changed.
TEXT
}

fail() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

say() { printf '%s\n' "$*"; }

random_hex() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }

# The value of a setting in .env, or nothing.
setting() { sed -n "s/^$1=//p" .env | tail -n 1; }

# Writes a setting to .env, in place of the line that is there, commented out or not.
save() {
  local name=$1 value=$2 next
  next=$(mktemp .env.XXXXXX)
  NAME=$name VALUE=$value awk '
    BEGIN { name = ENVIRON["NAME"]; line = name "=" ENVIRON["VALUE"] }
    !done && (index($0, name "=") == 1 || index($0, "#" name "=") == 1) { print line; done = 1; next }
    { print }
    END { if (!done) print line }
  ' .env >"$next"
  chmod 600 "$next"
  mv "$next" .env
}

add_profile() {
  local have
  have=$(setting COMPOSE_PROFILES)
  case ",$have," in
    *",$1,"*) ;;
    *) save COMPOSE_PROFILES "${have:+$have,}$1" ;;
  esac
}

main() {
  local first=false ollama=true model='' search=false mcp=false url='' port=''
  while [ $# -gt 0 ]; do
    case $1 in
      --no-ollama) ollama=false ;;
      --search) search=true ;;
      --mcp) mcp=true ;;
      --model | --url | --port)
        [ $# -ge 2 ] || fail "$1 needs a value"
        case $1 in
          --model) model=$2 ;;
          --url) url=$2 ;;
          --port) port=$2 ;;
        esac
        shift
        ;;
      -h | --help)
        usage
        exit 0
        ;;
      *) fail "unknown option $1. Try ./install.sh --help" ;;
    esac
    shift
  done
  case $url in '' | http://* | https://*) ;; *) fail '--url has to start with http:// or https://' ;; esac
  case $port in *[!0-9]*) fail '--port has to be a number' ;; esac
  case $model in -* | *[!A-Za-z0-9._:/-]*) fail '--model is not a model name' ;; esac

  cd "$(dirname "$0")"
  command -v docker >/dev/null || fail 'Docker is not installed. See https://docs.docker.com/get-started/get-docker/'
  docker info >/dev/null 2>&1 || fail 'Docker is not running, or you may not use it.'
  docker compose version >/dev/null 2>&1 || fail 'Docker Compose is missing. See https://docs.docker.com/compose/install/'

  if [ ! -f .env ]; then
    first=true
    (umask 077 && cp .env.example .env)
  fi
  [ -n "$(setting OPENTEAMMATE_DB_PASSWORD)" ] || save OPENTEAMMATE_DB_PASSWORD "$(random_hex)"
  [ -n "$(setting SEARXNG_SECRET)" ] || save SEARXNG_SECRET "$(random_hex)"
  if $first && $ollama; then add_profile ollama; fi
  if $first && ! $ollama; then save OPENTEAMMATE_OLLAMA_URL http://host.docker.internal:11434; fi
  if $search; then
    add_profile search
    save OPENTEAMMATE_SEARXNG_URL http://search:8080
  fi
  if $mcp; then save OPENTEAMMATE_IMAGE app-mcp; fi
  if [ -n "$url" ]; then save OPENTEAMMATE_PUBLIC_URL "${url%/}"; fi
  if [ -n "$port" ]; then save OPENTEAMMATE_PORT "$port"; fi

  say 'Building and starting OpenTeammate. The first time takes a few minutes.'
  docker compose build
  docker compose up --detach --wait --remove-orphans || {
    docker compose ps --all
    fail 'Not everything started. "docker compose logs" says why.'
  }
  if [ -n "$model" ]; then
    docker compose exec ollama ollama pull "$model"
  fi

  port=$(setting OPENTEAMMATE_PORT)
  url=$(setting OPENTEAMMATE_PUBLIC_URL)
  say ''
  say "OpenTeammate is ready: ${url:-http://localhost:${port:-8700}}"
  docker compose logs app --no-log-prefix 2>/dev/null | sed -n 's/.*\(Setup code: [A-Za-z0-9-]*\).*/\1/p' | tail -n 1
  if $first; then
    say 'Open it to create your account. Then choose a model under Settings, Models.'
  fi
}

main "$@"
