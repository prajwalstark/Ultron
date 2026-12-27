#!/usr/bin/env bash
# The checks of CI, for running them on your own machine: scripts/check.sh [part ...]
# Parts: backend, frontend, repo, audit. Without one, all of them run.
# Needs: uv, Node.js 22 or newer with npm, and Docker for the parts "repo" and "audit".
set -euo pipefail
cd "$(dirname "$0")/.."

# Tools that run from a container are pinned by digest, like the images we ship.
GITLEAKS=zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
HADOLINT=hadolint/hadolint:v2.17.0-alpine@sha256:4bddb3dfc0f5183dfd32ddd0d63b4371a472b1845dd967aef63bc2cd7a89a480
ACTIONLINT=rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667
SHELLCHECK=koalaman/shellcheck:v0.12.0@sha256:c9a9cafadb136460fb5a362f6d111427486be1762adb3493d80a56a53c1cc00f
MERMAID=minlag/mermaid-cli@sha256:18938e53497376d524e04b1fc0bf7b6d61a491ce9ff7032bb2855d57155acb10
ZIZMOR=1.33.1

step() { printf '\n== %s\n' "$*" >&2; }

in_backend() { (cd backend && uv run --frozen --all-extras "$@"); }

# Runs a tool from its image with the repository mounted read-only.
tool() {
  local image=$1
  shift
  docker run --rm --network none --volume "$PWD:/repo:ro" --workdir /repo "$image" "$@"
}

check_backend() {
  step 'Lint, format and types'
  in_backend ruff check . ../scripts
  in_backend ruff format --check . ../scripts
  in_backend mypy .
  step 'Security rules'
  in_backend bandit --quiet --recursive -ll openteammate
  step 'Generated files are up to date'
  in_backend python ../scripts/generate_api_types.py --check
  in_backend python ../scripts/generate_docs.py --check
}

check_frontend() {
  step 'Types, lint and format'
  npm --prefix frontend run --silent check
  step 'Unit tests'
  npm --prefix frontend run --silent test
}

check_repo() {
  step 'Shell scripts'
  tool "$SHELLCHECK" install.sh scripts/check.sh
  step 'Dockerfiles'
  tool "$HADOLINT" hadolint Dockerfile deploy/sandbox/Dockerfile
  step 'Compose file'
  OPENTEAMMATE_ENV_FILE=.env.example OPENTEAMMATE_DB_PASSWORD=check \
    docker compose --profile '*' config --quiet
  step 'Workflows'
  tool "$ACTIONLINT" -color
  uvx "zizmor@$ZIZMOR" --offline --quiet .github
  step 'Links and diagrams in the documentation'
  python3 scripts/check_docs.py
  git ls-files --cached --others --exclude-standard '*.md' | while IFS= read -r page; do
    ! grep -q '^```mermaid' "$page" ||
      docker run --rm --network none --user 0 --tmpfs /out --volume "$PWD:/repo:ro" "$MERMAID" \
        --quiet --input "/repo/$page" --output /out/page.md </dev/null
  done
  step 'Secrets in the history and in the files'
  tool "$GITLEAKS" git . --no-banner --redact
  tool "$GITLEAKS" dir . --no-banner --redact
}

check_audit() {
  local locked
  step 'Known vulnerabilities in the Python packages'
  locked=$(mktemp)
  # shellcheck disable=SC2064 # the name is known now
  trap "rm -f '$locked'" EXIT
  (cd backend && uv export --quiet --frozen --all-extras --all-groups --no-emit-project --output-file "$locked")
  in_backend pip-audit --require-hashes --disable-pip --requirement "$locked"
  step 'Known vulnerabilities and signatures of the npm packages'
  (cd frontend && npm audit && npm audit signatures)
}

[ $# -gt 0 ] || set -- backend frontend repo audit
for part in "$@"; do
  case $part in
    backend | frontend | repo | audit) "check_$part" ;;
    *)
      printf 'Unknown part: %s\n' "$part" >&2
      exit 2
      ;;
  esac
done
step 'All good'
