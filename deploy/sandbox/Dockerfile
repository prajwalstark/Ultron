# syntax=docker/dockerfile:1
# Where the commands of teammates run. Add the tools your projects need here.
# Build it from the top folder: docker build -t openteammate-sandbox -f deploy/sandbox/Dockerfile .

FROM node:24-trixie-slim@sha256:fc3d17e5f2086c620cceb5410af6a7b1e44e6e3079865fbd991101784c896fe6
LABEL org.opencontainers.image.title="OpenTeammate sandbox" \
      org.opencontainers.image.source="https://github.com/prajwalstark/Ultron" \
      org.opencontainers.image.licenses="Apache-2.0"
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential ca-certificates curl file git jq less make patch procps \
        python3 python3-pip python3-pytest python3-venv ripgrep tini unzip zip \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 10001 -g 10001 -m 700 /run/openteammate \
    && install -d -o 10001 -g 10001 -m 711 /data/workspaces
COPY backend/openteammate/__init__.py /opt/runner/openteammate/
COPY backend/openteammate/sandbox/__init__.py backend/openteammate/sandbox/base.py \
     backend/openteammate/sandbox/runner.py /opt/runner/openteammate/sandbox/
ENV PYTHONPATH=/opt/runner PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /
# It starts as root to give every command a user of its own; compose.yaml takes away every
# privilege that this does not need. With the "docker" sandbox this process is not used.
# hadolint ignore=DL3002
USER 0
HEALTHCHECK --interval=15s --timeout=10s --start-period=30s --start-interval=1s CMD \
    ["python3", "-m", "openteammate.sandbox.runner", "check", "/run/openteammate/runner.sock"]
ENTRYPOINT ["tini", "--", "python3", "-m", "openteammate.sandbox.runner"]
CMD ["serve", "/run/openteammate/runner.sock", "/data/workspaces"]
