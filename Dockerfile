# syntax=docker/dockerfile:1
# The application: API, worker, scheduler and web interface in one image.

FROM node:26-trixie-slim@sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e AS web
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS build
WORKDIR /src
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/openteammate
COPY deploy/uv.txt ./
RUN pip install --no-cache-dir --require-hashes -r uv.txt
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --extra postgres --extra redis
COPY backend/openteammate ./openteammate
COPY --from=web /src/backend/openteammate/static ./openteammate/static
RUN uv sync --frozen --no-dev --no-editable --extra postgres --extra redis

FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS app
LABEL org.opencontainers.image.title="OpenTeammate" \
      org.opencontainers.image.source="https://github.com/prajwalstark/Ultron" \
      org.opencontainers.image.licenses="Apache-2.0"
# git clones projects, and the PostgreSQL client writes and reads backups.
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends git postgresql-client-17 tini \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip \
    && useradd --uid 10001 --no-create-home --home-dir /data/home --shell /usr/sbin/nologin openteammate \
    && install -d -o 10001 -g 10001 -m 700 /data /data/home /run/openteammate \
    && install -d -o 10001 -g 10001 -m 711 /data/workspaces
COPY LICENSE /usr/share/doc/openteammate/LICENSE
COPY --from=build /opt/openteammate /opt/openteammate
ENV PATH=/opt/openteammate/bin:$PATH \
    HOME=/data/home \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENTEAMMATE_HOST=0.0.0.0 \
    OPENTEAMMATE_DATA_DIR=/data
USER 10001
WORKDIR /data
VOLUME /data
EXPOSE 8700
HEALTHCHECK --interval=15s --timeout=6s --start-period=60s --start-interval=1s CMD \
    ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8700/api/ready', timeout=5)"]
ENTRYPOINT ["tini", "--", "openteammate"]
CMD ["serve"]

# The same with Node.js and uv, for MCP servers that are started with npx or uvx.
FROM app AS app-mcp
USER 0
COPY --from=web /usr/local/bin/node /usr/local/bin/node
COPY --from=web /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
COPY --from=build /usr/local/bin/uv /usr/local/bin/uvx /usr/local/bin/
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
ENV UV_PYTHON_DOWNLOADS=never
USER 10001
